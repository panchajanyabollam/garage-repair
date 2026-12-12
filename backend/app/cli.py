"""Developer CLI.

    python -m app.cli chat --tenant acme              # talk to the agent in the terminal
    python -m app.cli chat --tenant solo --channel sms --phone +15550001111
    python -m app.cli chat --tenant acme --fake       # offline scripted model, no API key
    python -m app.cli retell-provision --tenant acme --area-code 312 [--area-code 773]
    python -m app.cli retell-reconcile --minutes 120  # store calls Retell took while we were down

The agent reaches the core API at CORE_API_URL (start it with `make up`). Model and keys come from
settings (.env): LLM_PROVIDER=anthropic + ANTHROPIC_API_KEY for the real model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

from app.agent.core_client import CoreClient
from app.agent.factory import build_router
from app.agent.runtime import AgentEnd, AgentRuntime, AgentText, AgentTransfer
from app.core.seed import DEMO_TENANTS, demo_tenant_id
from app.settings import get_settings

ALIASES = {"acme": "acme-garage-doors", "solo": "solo-sams-doors"}


def resolve_tenant(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        slug = ALIASES.get(value, value)
        if slug not in {t["slug"] for t in DEMO_TENANTS}:
            raise SystemExit(
                f"unknown tenant {value!r}; use acme, solo, a demo slug or a tenant uuid"
            ) from None
        return demo_tenant_id(slug)


async def chat(args: argparse.Namespace) -> None:
    settings = get_settings()
    if args.fake:
        settings = settings.model_copy(update={"LLM_PROVIDER": "fake"})
    tenant_id = resolve_tenant(args.tenant)
    runtime = AgentRuntime(settings, build_router(settings), lambda tid: CoreClient(settings, tid))
    try:
        session, greeting = await runtime.start(tenant_id, args.channel, args.phone)
        print(f"[conversation {session.conversation_id} · {args.channel} · type 'quit' to exit]")
        if greeting:
            print(f"agent> {greeting}")
        while not session.ended:
            try:
                text = (await asyncio.to_thread(input, "you> ")).strip()
            except EOFError:
                break
            if text in ("quit", "exit"):
                break
            if not text:
                continue
            async for ev in runtime.turn(session.conversation_id, text):
                if isinstance(ev, AgentText):
                    print(f"agent> {ev.text}")
                elif isinstance(ev, AgentTransfer):
                    print(f"[transfer to {', '.join(ev.numbers)}: {ev.reason}]")
                elif isinstance(ev, AgentEnd):
                    print(f"[conversation ended: {ev.summary}]")
            session = await runtime.store.load(session.conversation_id) or session
        print(f"[triage={session.triage_level} language={session.lang} outcome={session.outcome}]")
    finally:
        await runtime.aclose()


async def retell_provision(args: argparse.Namespace) -> None:
    from app.channels.voice.retell.agent_provisioner import provision_tenant
    from app.channels.voice.retell.router import build_voice_deps

    settings = get_settings()
    buy = not args.no_number
    if buy and not (settings.USE_FAKES or settings.RETELL_BUY_NUMBERS):
        raise SystemExit("buying a real number costs money: set RETELL_BUY_NUMBERS=true or pass --no-number")
    deps = build_voice_deps(settings)
    res = await provision_tenant(
        deps, resolve_tenant(args.tenant), area_codes=args.area_code or [], buy_number=buy
    )
    print(f"voice agent {res.voice_agent_id} · fallback agent {res.fallback_agent_id}")
    print(f"numbers: {', '.join(res.numbers) or '(none)'} · {', '.join(res.actions) or 'no changes'}")


async def retell_unassign_number(args: argparse.Namespace) -> None:
    from app.channels.voice.retell.agent_provisioner import unassign_number
    from app.channels.voice.retell.router import build_voice_deps
    from app.core.services.contacts import normalize_phone

    deps = build_voice_deps(get_settings())
    e164 = normalize_phone(args.number)
    tid = await unassign_number(deps, e164)
    print(
        f"{e164}: unassigned from company {tid or '(none)'}; kept on the Retell account for the next signup"
    )


async def retell_reconcile(args: argparse.Namespace) -> None:
    import time

    from app.channels.voice.retell.reconcile import reconcile
    from app.channels.voice.retell.router import build_voice_deps

    now_ms = int(time.time() * 1000)
    res = await reconcile(build_voice_deps(get_settings()), now_ms - args.minutes * 60_000, now_ms)
    print(
        f"seen {res.seen} calls · reconciled {len(res.reconciled)} · unknown number {len(res.unknown_number)}"
    )


async def retell_check(args: argparse.Namespace) -> None:
    from app.channels.voice.retell.contract_check import run_check
    from app.channels.voice.retell.router import build_voice_deps

    settings = get_settings()
    if settings.USE_FAKES:
        raise SystemExit("set USE_FAKES=false and RETELL_API_KEY to check against the real Retell API")
    res = await run_check(build_voice_deps(settings), resolve_tenant(args.tenant), args.delete_llm or [])
    for name, passed, detail in res.steps:
        print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}")
    print("\nvoices (first 40):\n  " + "\n  ".join(res.voices))
    deps = build_voice_deps(settings)
    print(f"\nphone numbers on the Retell account: {await deps.retell.count_phone_numbers()}")
    await deps.retell.aclose()
    sys.exit(0 if res.ok else 1)


async def send_reminders(args: argparse.Namespace) -> None:
    from app.workers.postcall import deps, send_due_reminders

    print(f"sent {await send_due_reminders(deps(), limit=args.limit)} due reminders")


async def demo_data(args: argparse.Namespace) -> None:
    """A finished demo call (summary, transcript, recording) and today's booked job, for dashboards and
    the browser tests. Prints the ids as JSON."""
    import io
    import wave
    from datetime import UTC, datetime, timedelta

    from app.core.db.session import tenant_session
    from app.core.models import Call, Contact, Job, Tenant
    from app.core.services.dashboard import day_bounds
    from app.integrations.storage.blobs import build_blob_store

    settings = get_settings()
    tid = resolve_tenant(args.tenant)
    tag = uuid.uuid4().hex[:6]
    name = f"Pat Demo-{tag}"
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:  # one second of silence: a real, playable WAV
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000)
    now = datetime.now(UTC)
    async with tenant_session(tid) as db:
        tenant = await db.get(Tenant, tid)
        if tenant is None:
            raise SystemExit("tenant not seeded; run `make seed`")
        start = max(now + timedelta(hours=1), day_bounds(now, tenant.timezone)[0])
        end_of_day = day_bounds(now, tenant.timezone)[1]
        if start + timedelta(hours=2) > end_of_day:
            start = end_of_day - timedelta(hours=2)
        contact = Contact(tenant_id=tid, name=name, phones=["+15550009999"], language="en")
        db.add(contact)
        await db.flush()
        call = Call(
            tenant_id=tid,
            provider_call_id=f"demo_{tag}",
            direction="inbound",
            from_e164="+15550009999",
            to_e164="+13125550000",
            started_at=now - timedelta(minutes=5),
            ended_at=now - timedelta(minutes=3),
            duration_s=120,
            language="en",
            triage_level="routine",
            outcome="booked",
            contact_id=contact.id,
            summary=f"Booked: {name}. Opener repair today. Caller mentioned a side gate code.",
            transcript=[
                {"role": "agent", "content": f"Thanks for calling {tenant.name}, how can I help?"},
                {"role": "user", "content": "My garage door opener stopped working."},
                {"role": "agent", "content": "I can get a technician out today. You're all set."},
            ],
        )
        db.add(call)
        job = Job(
            tenant_id=tid,
            contact_id=contact.id,
            job_type="opener_repair",
            urgency="routine",
            status="scheduled",
            address={"line1": "12 Oak St", "city": "Springfield", "state": "IL", "zip": "62701"},
            window_start=start,
            window_end=start + timedelta(hours=2),
            source="call",
            estimated_value_cents=25_000,
        )
        db.add(job)
        await db.flush()
        key = call.recording_s3_key = f"tenants/{tid}/recordings/{call.id}.wav"
        ids = {"call_id": str(call.id), "job_id": str(job.id), "customer": name, "tenant_id": str(tid)}
    await build_blob_store(settings).put(key, buf.getvalue(), "audio/wav")
    print(json.dumps(ids))


async def db_bootstrap(args: argparse.Namespace) -> None:
    from app.core.db.bootstrap import bootstrap

    print(", ".join(await bootstrap(get_settings())))


async def clerk_check(args: argparse.Namespace) -> None:
    from app.core.auth.clerk_check import check

    problems = await check(get_settings())
    for p in problems:
        print(f"PROBLEM: {p}")
    if problems:
        raise SystemExit(1)
    print("Clerk keys OK")


async def billing_sweep(args: argparse.Namespace) -> None:
    from app.workers.billing import dunning_sweep

    paused = await dunning_sweep()
    print(json.dumps({"paused": [str(t) for t in paused]}))


async def report_usage(args: argparse.Namespace) -> None:
    from datetime import date

    from app.integrations.billing.stripe_api import build_billing_api
    from app.workers.billing import report_usage_all

    settings = get_settings()
    day = date.fromisoformat(args.day) if args.day else None
    sent = await report_usage_all(build_billing_api(settings), settings, day)
    print(json.dumps({str(k): v for k, v in sent.items()}))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("chat", help="chat with the receptionist agent")
    p.add_argument("--tenant", default="acme")
    p.add_argument("--channel", default="chat", choices=["voice", "chat", "sms", "lead"])
    p.add_argument("--phone", default="+15550001234", help="caller id")
    p.add_argument("--fake", action="store_true", help="use the offline scripted model")
    p = sub.add_parser("retell-provision", help="create/update a tenant's Retell agents and number")
    p.add_argument("--tenant", default="acme")
    p.add_argument("--area-code", type=int, action="append", help="preferred area codes, in order")
    p.add_argument("--no-number", action="store_true", help="agents only, don't buy a number")
    p = sub.add_parser("retell-unassign-number", help="take a number from its company, keep it in Retell")
    p.add_argument("--number", required=True)
    p = sub.add_parser("retell-reconcile", help="store Retell calls we have no record of")
    p.add_argument("--minutes", type=int, default=120)
    p = sub.add_parser("retell-check", help="validate our Retell API calls against the real API (no number)")
    p.add_argument("--tenant", default="acme")
    p.add_argument("--delete-llm", action="append", help="Retell LLM id left behind by an earlier run")
    p = sub.add_parser("demo-data", help="add a finished demo call and today's job (dashboards, e2e)")
    p.add_argument("--tenant", default="acme")
    p = sub.add_parser("send-reminders", help="send appointment reminders that are due now")
    p.add_argument("--limit", type=int, default=200)
    sub.add_parser("db-bootstrap", help="create/update the DB roles on RDS (master user), before migrations")
    sub.add_parser("clerk-check", help="read-only check of the Clerk keys (signing keys, organizations)")
    sub.add_parser("billing-sweep", help="pause companies whose payment grace period ran out")
    p = sub.add_parser("report-usage", help="send a day's call minutes to Stripe (default: yesterday, UTC)")
    p.add_argument("--day", help="YYYY-MM-DD")
    args = parser.parse_args(argv)
    if args.command == "chat":
        asyncio.run(chat(args))
    elif args.command == "retell-provision":
        asyncio.run(retell_provision(args))
    elif args.command == "retell-unassign-number":
        asyncio.run(retell_unassign_number(args))
    elif args.command == "retell-reconcile":
        asyncio.run(retell_reconcile(args))
    elif args.command == "retell-check":
        asyncio.run(retell_check(args))
    elif args.command == "demo-data":
        asyncio.run(demo_data(args))
    elif args.command == "send-reminders":
        asyncio.run(send_reminders(args))
    elif args.command == "db-bootstrap":
        asyncio.run(db_bootstrap(args))
    elif args.command == "clerk-check":
        asyncio.run(clerk_check(args))
    elif args.command == "billing-sweep":
        asyncio.run(billing_sweep(args))
    elif args.command == "report-usage":
        asyncio.run(report_usage(args))


if __name__ == "__main__":
    main(sys.argv[1:])
