"""/v1/contacts, /v1/conversations (+ interactions), /v1/calls, /v1/callbacks."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import any_, select

from app.core.api.deps import Db, Limit, TenantId, idempotent, list_page
from app.core.auth.principal import Staff
from app.core.models import Call, Callback, Contact, Conversation, Interaction
from app.core.schemas.common import (
    CallbackIn,
    CallbackOut,
    CallbackPatch,
    CallIn,
    CallOut,
    CallPatch,
    ContactIn,
    ContactOut,
    ContactPatch,
    ConversationIn,
    ConversationOut,
    InteractionIn,
    InteractionOut,
    Page,
)
from app.core.services import contacts as contact_svc
from app.core.services import people, work

router = APIRouter(prefix="/v1", tags=["crm"], dependencies=[Staff])


# --- contacts ---
@router.get("/contacts", response_model=Page[ContactOut])
async def list_contacts(
    db: Db, limit: Limit = 50, cursor: UUID | None = None, phone: str | None = None
) -> dict[str, Any]:
    stmt = select(Contact).where(Contact.deleted_at.is_(None))
    if phone:
        stmt = stmt.where(any_(Contact.phones) == contact_svc.normalize_phone(phone))
    return await list_page(db, stmt, Contact, limit, cursor)


@router.post("/contacts", response_model=ContactOut, status_code=201)
async def create_contact(request: Request, body: ContactIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        return ContactOut.model_validate(await contact_svc.upsert_contact(db, tenant_id, **body.model_dump()))

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.get("/contacts/{contact_id}", response_model=ContactOut)
async def get_contact(contact_id: UUID, db: Db) -> Contact:
    return await contact_svc.get_contact(db, contact_id)


@router.patch("/contacts/{contact_id}", response_model=ContactOut)
async def patch_contact(
    request: Request, contact_id: UUID, body: ContactPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        contact = await contact_svc.get_contact(db, contact_id)
        people.apply_patch(contact, body.model_dump(exclude_unset=True))
        await db.flush()
        return ContactOut.model_validate(contact)

    return await idempotent(request, db, tenant_id, body, run)


# --- conversations ---
@router.get("/conversations", response_model=Page[ConversationOut])
async def list_conversations(
    db: Db, limit: Limit = 50, cursor: UUID | None = None, contact_id: UUID | None = None
) -> dict[str, Any]:
    stmt = select(Conversation)
    if contact_id:
        stmt = stmt.where(Conversation.contact_id == contact_id)
    return await list_page(db, stmt, Conversation, limit, cursor)


@router.post("/conversations", response_model=ConversationOut, status_code=201)
async def create_conversation(
    request: Request, body: ConversationIn, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        conv = await work.start_conversation(db, tenant_id, body.channel, body.contact_id)
        return ConversationOut.model_validate(conv)

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(conversation_id: UUID, db: Db) -> Conversation:
    return await people.get_or_404(db, Conversation, conversation_id, "conversation")


@router.get("/conversations/{conversation_id}/interactions", response_model=list[InteractionOut])
async def list_interactions(conversation_id: UUID, db: Db) -> list[Interaction]:
    await people.get_or_404(db, Conversation, conversation_id, "conversation")
    stmt = (
        select(Interaction)
        .where(Interaction.conversation_id == conversation_id)
        .order_by(Interaction.occurred_at)
    )
    return list((await db.scalars(stmt)).all())


@router.post("/conversations/{conversation_id}/interactions", response_model=InteractionOut, status_code=201)
async def add_interaction(
    request: Request, conversation_id: UUID, body: InteractionIn, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        item = await work.add_interaction(db, tenant_id, conversation_id, **body.model_dump())
        return InteractionOut.model_validate(item)

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


# --- calls ---
@router.get("/calls", response_model=Page[CallOut])
async def list_calls(
    db: Db, limit: Limit = 50, cursor: UUID | None = None, outcome: str | None = None
) -> dict[str, Any]:
    stmt = select(Call)
    if outcome:
        stmt = stmt.where(Call.outcome == outcome)
    return await list_page(db, stmt, Call, limit, cursor)


@router.post("/calls", response_model=CallOut, status_code=201)
async def create_call(request: Request, body: CallIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        call, _ = await work.upsert_call(db, tenant_id, body.model_dump())
        return CallOut.model_validate(call)

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.get("/calls/{call_id}", response_model=CallOut)
async def get_call(call_id: UUID, db: Db) -> Call:
    return await people.get_or_404(db, Call, call_id, "call")


@router.patch("/calls/{call_id}", response_model=CallOut)
async def patch_call(
    request: Request, call_id: UUID, body: CallPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        call = await work.update_call(db, tenant_id, call_id, body.model_dump(exclude_unset=True))
        return CallOut.model_validate(call)

    return await idempotent(request, db, tenant_id, body, run)


# --- callbacks ---
@router.get("/callbacks", response_model=Page[CallbackOut])
async def list_callbacks(
    db: Db, limit: Limit = 50, cursor: UUID | None = None, status: str | None = None
) -> dict[str, Any]:
    stmt = select(Callback)
    if status:
        stmt = stmt.where(Callback.status == status)
    return await list_page(db, stmt, Callback, limit, cursor)


@router.post("/callbacks", response_model=CallbackOut, status_code=201)
async def create_callback(request: Request, body: CallbackIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        return CallbackOut.model_validate(await work.create_callback(db, tenant_id, **body.model_dump()))

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.patch("/callbacks/{callback_id}", response_model=CallbackOut)
async def patch_callback(
    request: Request, callback_id: UUID, body: CallbackPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        cb = await work.update_callback(db, callback_id, body.model_dump(exclude_unset=True))
        return CallbackOut.model_validate(cb)

    return await idempotent(request, db, tenant_id, body, run)
