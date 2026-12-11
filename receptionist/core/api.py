"""Core REST API (FastAPI).

The agent never touches the database. It calls these endpoints through
receptionist.agent.core_client, the same way a dashboard or CRM sync would.
Every route is scoped by tenant_id in the path, and every query filters on it.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..packs import load_pack
from .db import init_db
from .models import Booking, Call, Callback, Technician, Tenant

Urgency = Literal["safety", "urgent", "routine"]
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LEAD_TIME = timedelta(hours=1)  # never offer a window starting within the hour


# ---------------------------------------------------------------- helpers

def _utc(dt: datetime) -> datetime:
    """SQLite drops tzinfo; everything we store is UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _label(start: datetime, end: datetime) -> str:
    def t(d: datetime) -> str:
        return d.strftime("%I:%M %p").lstrip("0").replace(":00", "")
    return f"{start.strftime('%A %B')} {start.day}, {t(start)} to {t(end)}"


def is_open(tenant: Tenant, now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(tenant.timezone))
    hours = tenant.business_hours.get(DAYS[local.weekday()])
    return bool(hours) and _hm(hours[0]) <= local.time() < _hm(hours[1])


def windows_for_day(tenant: Tenant, day: date) -> list[tuple[datetime, datetime]]:
    if not tenant.business_hours.get(DAYS[day.weekday()]):
        return []
    tz = ZoneInfo(tenant.timezone)
    return [
        (datetime.combine(day, _hm(a), tz), datetime.combine(day, _hm(b), tz))
        for a, b in tenant.slot_windows
    ]


def booked_count(db: Session, tenant_id: str, start: datetime) -> int:
    return db.scalar(
        select(func.count()).select_from(Booking).where(
            Booking.tenant_id == tenant_id,
            Booking.status == "booked",
            Booking.window_start == start.astimezone(timezone.utc),
        )
    ) or 0


def _record(db: Session, tenant_id: str, call_id: str | None, outcome: str, event: dict):
    if not call_id:
        return
    call = db.get(Call, call_id)
    if call and call.tenant_id == tenant_id:
        # Strongest outcome wins: transferred > booked > callback.
        rank = {"": 0, "info": 1, "callback": 2, "booked": 3, "transferred": 4}
        if rank.get(outcome, 0) >= rank.get(call.outcome, 0):
            call.outcome = outcome
        call.events = [*call.events, event]


# ---------------------------------------------------------------- schemas

class TenantIn(BaseModel):
    id: str
    name: str
    phone_number: str
    timezone: str = "America/Chicago"
    vertical_pack: str = "garage_doors"
    service_area: str = ""
    business_hours: dict[str, list[str]] = {}
    slot_windows: list[list[str]] = [["08:00", "10:00"], ["10:00", "12:00"], ["13:00", "15:00"], ["15:00", "17:00"]]
    crews: int = 2
    settings: dict = {}


class TechnicianIn(BaseModel):
    name: str
    phone: str
    on_call: bool = False


class BookingIn(BaseModel):
    customer_name: str
    phone: str
    address: str
    job_type: str
    problem_description: str
    urgency: Urgency = "routine"
    window_start: datetime = Field(description="Exact window_start value from check_availability")
    call_id: str | None = None


class CallbackIn(BaseModel):
    customer_name: str
    phone: str
    reason: str
    urgency: Urgency = "routine"
    preferred_time: str = ""
    call_id: str | None = None


class TransferIn(BaseModel):
    reason: str
    customer_name: str = ""
    phone: str = ""
    call_id: str | None = None


class CallIn(BaseModel):
    channel: Literal["voice", "text", "retell"]
    caller_number: str = ""
    provider_call_id: str = ""


class CallUpdate(BaseModel):
    ended: bool = False
    triage_level: str | None = None
    outcome: str | None = None
    summary: str | None = None
    transcript: list[dict] | None = None


# ---------------------------------------------------------------- app

def create_app(database_url: str | None = None) -> FastAPI:
    SessionLocal = init_db(database_url)
    app = FastAPI(title="Receptionist core API", version="0.1")

    def db():
        with SessionLocal() as s:
            yield s

    def tenant_scope(tenant_id: str, s: Session = Depends(db)) -> Tenant:
        t = s.get(Tenant, tenant_id)
        if not t:
            raise HTTPException(404, f"unknown tenant {tenant_id}")
        return t

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    # ---- tenants -----------------------------------------------------------
    @app.post("/v1/tenants", status_code=201)
    def create_tenant(body: TenantIn, s: Session = Depends(db)):
        load_pack(body.vertical_pack)  # 500s early if the pack doesn't exist
        if s.get(Tenant, body.id):
            raise HTTPException(409, "tenant exists")
        s.add(Tenant(**body.model_dump()))
        s.commit()
        return {"id": body.id}

    @app.get("/v1/tenants/by-number/{phone}")
    def tenant_by_number(phone: str, s: Session = Depends(db)):
        t = s.scalar(select(Tenant).where(Tenant.phone_number == phone))
        if not t:
            raise HTTPException(404, "no tenant for that number")
        return {"id": t.id}

    @app.get("/v1/tenants/{tenant_id}/context")
    def tenant_context(t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        """Everything the agent needs to start a conversation for this tenant."""
        now = datetime.now(timezone.utc)
        on_call = s.scalar(select(Technician).where(Technician.tenant_id == t.id, Technician.on_call))
        return {
            "id": t.id,
            "name": t.name,
            "timezone": t.timezone,
            "vertical_pack": t.vertical_pack,
            "service_area": t.service_area,
            "business_hours": t.business_hours,
            "open_now": is_open(t, now),
            "local_time": now.astimezone(ZoneInfo(t.timezone)).strftime("%A %B %d %Y, %I:%M %p"),
            "on_call_available": on_call is not None,
            "settings": t.settings,
        }

    @app.post("/v1/tenants/{tenant_id}/technicians", status_code=201)
    def add_tech(body: TechnicianIn, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        tech = Technician(tenant_id=t.id, **body.model_dump())
        s.add(tech)
        s.commit()
        return {"id": tech.id}

    # ---- calendar ----------------------------------------------------------
    @app.get("/v1/tenants/{tenant_id}/availability")
    def availability(
        urgency: Urgency = "routine",
        preferred_date: date | None = None,
        limit: int = 4,
        t: Tenant = Depends(tenant_scope),
        s: Session = Depends(db),
    ):
        now = datetime.now(timezone.utc)
        today = now.astimezone(ZoneInfo(t.timezone)).date()
        start_day = max(preferred_date or today, today)
        horizon = 2 if urgency != "routine" else 14
        out = []
        for i in range(horizon):
            for ws, we in windows_for_day(t, start_day + timedelta(days=i)):
                if ws < now + LEAD_TIME:
                    continue
                free = t.crews - booked_count(s, t.id, ws)
                if free > 0:
                    out.append({"window_start": ws.isoformat(), "window_end": we.isoformat(),
                                "label": _label(ws, we)})
                if len(out) >= limit:
                    return {"windows": out}
        return {"windows": out, "note": "no open windows in range" if not out else ""}

    # ---- bookings ----------------------------------------------------------
    @app.post("/v1/tenants/{tenant_id}/bookings", status_code=201)
    def create_booking(body: BookingIn, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        pack = load_pack(t.vertical_pack)
        job_type = body.job_type if body.job_type in pack.job_codes else "other"
        ws = body.window_start
        if ws.tzinfo is None:
            ws = ws.replace(tzinfo=ZoneInfo(t.timezone))
        match = [w for w in windows_for_day(t, ws.astimezone(ZoneInfo(t.timezone)).date()) if w[0] == ws]
        if not match:
            raise HTTPException(422, "window_start is not one of the offered windows; call check_availability again")
        if booked_count(s, t.id, ws) >= t.crews:
            raise HTTPException(409, "that window was just taken; offer another one")
        b = Booking(
            tenant_id=t.id, call_id=body.call_id, customer_name=body.customer_name, phone=body.phone,
            address=body.address, job_type=job_type, problem_description=body.problem_description,
            urgency=body.urgency, window_start=ws.astimezone(timezone.utc),
            window_end=match[0][1].astimezone(timezone.utc),
        )
        s.add(b)
        _record(s, t.id, body.call_id, "booked", {"type": "booking", "id": b.id})
        s.commit()
        return {"booking_id": b.id, "window": _label(*match[0]), "job_type": job_type}

    @app.get("/v1/tenants/{tenant_id}/bookings")
    def list_bookings(t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        rows = s.scalars(select(Booking).where(Booking.tenant_id == t.id).order_by(Booking.window_start))
        tz = ZoneInfo(t.timezone)
        return [{
            "id": b.id, "customer_name": b.customer_name, "phone": b.phone, "address": b.address,
            "job_type": b.job_type, "urgency": b.urgency, "problem": b.problem_description,
            "window": _label(_utc(b.window_start).astimezone(tz), _utc(b.window_end).astimezone(tz)),
            "status": b.status, "call_id": b.call_id,
        } for b in rows]

    # ---- callbacks ---------------------------------------------------------
    @app.post("/v1/tenants/{tenant_id}/callbacks", status_code=201)
    def create_callback(body: CallbackIn, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        c = Callback(tenant_id=t.id, **body.model_dump())
        s.add(c)
        _record(s, t.id, body.call_id, "callback", {"type": "callback", "id": c.id})
        s.commit()
        return {"callback_id": c.id}

    @app.get("/v1/tenants/{tenant_id}/callbacks")
    def list_callbacks(t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        rows = s.scalars(select(Callback).where(Callback.tenant_id == t.id).order_by(Callback.created_at))
        return [{"id": c.id, "customer_name": c.customer_name, "phone": c.phone, "reason": c.reason,
                 "urgency": c.urgency, "preferred_time": c.preferred_time, "status": c.status} for c in rows]

    # ---- live transfer -----------------------------------------------------
    @app.post("/v1/tenants/{tenant_id}/transfers")
    def transfer(body: TransferIn, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        """Decide WHERE to transfer. The voice layer does the actual phone transfer."""
        tech = s.scalar(select(Technician).where(Technician.tenant_id == t.id, Technician.on_call))
        if not tech:
            raise HTTPException(409, "no technician is on call; schedule an urgent callback instead")
        _record(s, t.id, body.call_id, "transferred",
                {"type": "transfer", "to": tech.name, "reason": body.reason})
        s.commit()
        return {"transfer_to": tech.phone, "technician_name": tech.name}

    # ---- call log ----------------------------------------------------------
    @app.post("/v1/tenants/{tenant_id}/calls", status_code=201)
    def start_call(body: CallIn, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        c = Call(tenant_id=t.id, **body.model_dump())
        s.add(c)
        s.commit()
        return {"call_id": c.id}

    @app.patch("/v1/tenants/{tenant_id}/calls/{call_id}")
    def update_call(call_id: str, body: CallUpdate, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        c = s.get(Call, call_id)
        if not c or c.tenant_id != t.id:
            raise HTTPException(404, "unknown call")
        for k, v in body.model_dump(exclude={"ended"}, exclude_none=True).items():
            setattr(c, k, v)
        if body.ended:
            c.ended_at = datetime.now(timezone.utc)
            c.outcome = c.outcome or "info"
        s.commit()
        return {"ok": True}

    @app.get("/v1/tenants/{tenant_id}/calls")
    def list_calls(t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        rows = s.scalars(select(Call).where(Call.tenant_id == t.id).order_by(Call.started_at.desc()))
        return [{"id": c.id, "channel": c.channel, "caller_number": c.caller_number,
                 "started_at": _utc(c.started_at).isoformat(), "triage_level": c.triage_level,
                 "outcome": c.outcome, "summary": c.summary, "turns": len(c.transcript)} for c in rows]

    @app.get("/v1/tenants/{tenant_id}/calls/{call_id}")
    def get_call(call_id: str, t: Tenant = Depends(tenant_scope), s: Session = Depends(db)):
        c = s.get(Call, call_id)
        if not c or c.tenant_id != t.id:
            raise HTTPException(404, "unknown call")
        return {"id": c.id, "outcome": c.outcome, "summary": c.summary, "triage_level": c.triage_level,
                "transcript": c.transcript, "events": c.events}

    return app
