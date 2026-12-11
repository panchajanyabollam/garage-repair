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

    deps = build_voice_deps(get_settings())
    res = await provision_tenant(
        deps, resolve_tenant(args.tenant), area_codes=args.area_code or [], buy_number=not args.no_number
    )
    print(f"voice agent {res.voice_agent_id} · fallback agent {res.fallback_agent_id}")
    print(f"numbers: {', '.join(res.numbers) or '(none)'} · {', '.join(res.actions) or 'no changes'}")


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
    sys.exit(0 if res.ok else 1)


async def send_reminders(args: argparse.Namespace) -> None:
    from app.workers.postcall import deps, send_due_reminders

    print(f"sent {await send_due_reminders(deps(), limit=args.limit)} due reminders")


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
    p = sub.add_parser("retell-reconcile", help="store Retell calls we have no record of")
    p.add_argument("--minutes", type=int, default=120)
    p = sub.add_parser("retell-check", help="validate our Retell API calls against the real API (no number)")
    p.add_argument("--tenant", default="acme")
    p.add_argument("--delete-llm", action="append", help="Retell LLM id left behind by an earlier run")
    p = sub.add_parser("send-reminders", help="send appointment reminders that are due now")
    p.add_argument("--limit", type=int, default=200)
    args = parser.parse_args(argv)
    if args.command == "chat":
        asyncio.run(chat(args))
    elif args.command == "retell-provision":
        asyncio.run(retell_provision(args))
    elif args.command == "retell-reconcile":
        asyncio.run(retell_reconcile(args))
    elif args.command == "retell-check":
        asyncio.run(retell_check(args))
    elif args.command == "send-reminders":
        asyncio.run(send_reminders(args))


if __name__ == "__main__":
    main(sys.argv[1:])
