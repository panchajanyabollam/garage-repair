"""Developer CLI.

    python -m app.cli chat --tenant acme              # talk to the agent in the terminal
    python -m app.cli chat --tenant solo --channel sms --phone +15550001111
    python -m app.cli chat --tenant acme --fake       # offline scripted model, no API key

The agent reaches the core API at CORE_API_URL (start it with `make up`). Model and keys come from
settings (.env): LLM_PROVIDER=anthropic + ANTHROPIC_API_KEY for the real model.
"""

from __future__ import annotations

import argparse
import asyncio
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("chat", help="chat with the receptionist agent")
    p.add_argument("--tenant", default="acme")
    p.add_argument("--channel", default="chat", choices=["voice", "chat", "sms", "lead"])
    p.add_argument("--phone", default="+15550001234", help="caller id")
    p.add_argument("--fake", action="store_true", help="use the offline scripted model")
    args = parser.parse_args(argv)
    if args.command == "chat":
        asyncio.run(chat(args))


if __name__ == "__main__":
    main(sys.argv[1:])
