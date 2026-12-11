"""Command line.

  receptionist seed                 create the demo tenant
  receptionist chat                 talk to the agent by typing (no audio)
  receptionist eval                 run the pack's scripted calls, report pass/fail + latency
  receptionist mic                  talk through laptop mic/speakers (voice extras)
  receptionist serve                phone server for Twilio (voice extras)
  receptionist serve-retell         Retell Custom LLM WebSocket server (port 8080)
  receptionist calls                list logged calls, bookings and callbacks

Pick the runtime with PROFILE=laptop|gpu (see profiles/).
"""

from __future__ import annotations

import argparse
import asyncio
import json

from .agent.core_client import make_http
from .config import get_settings
from .core.seed import seed


async def _seed() -> str:
    async with make_http() as http:
        return await seed(http)


async def _chat(caller: str):
    from .agent.session import TextConversation

    tenant = await _seed()
    conv = await TextConversation.start(tenant, caller)
    s = get_settings()
    print(f"[profile={s.profile} model={s.llm_model} @ {s.llm_base_url}]  type 'quit' to hang up\n")
    print(f"AGENT: {conv.call.greeting}")
    try:
        while not conv.ended:
            try:
                line = input("YOU:   ").strip()
            except EOFError:
                break
            if line.lower() in ("quit", "exit", "bye!"):
                break
            if not line:
                continue
            reply = await conv.say(line)
            print(f"AGENT: {reply}   ({conv.latencies_ms[-1]} ms)")
        st = conv.call.state
        if st.transfer_to:
            print(f"\n[call would now be transferred to {st.transfer_to}]")
    finally:
        await conv.close()
        print(f"[call {conv.call.state.call_id} logged; run `receptionist calls` to see it]")


async def _calls():
    tenant = await _seed()
    async with make_http() as http:
        for what in ("calls", "bookings", "callbacks"):
            r = await http.get(f"/v1/tenants/{tenant}/{what}")
            print(f"\n## {what}\n" + json.dumps(r.json(), indent=2, ensure_ascii=False))


async def _eval():
    from .evals import run_evals

    tenant = await _seed()
    await run_evals(tenant)


async def _mic():
    from .voice.local_mic import run_local

    await run_local(await _seed())


def main():
    p = argparse.ArgumentParser(prog="receptionist")
    p.add_argument("cmd", choices=["seed", "chat", "eval", "mic", "serve", "serve-retell", "calls"])
    p.add_argument("--caller", default="+15555550123", help="fake caller ID for chat")
    p.add_argument("--port", type=int, default=8080)
    a = p.parse_args()
    if a.cmd == "seed":
        print("seeded tenant", asyncio.run(_seed()))
    elif a.cmd == "chat":
        asyncio.run(_chat(a.caller))
    elif a.cmd == "eval":
        asyncio.run(_eval())
    elif a.cmd == "mic":
        asyncio.run(_mic())
    elif a.cmd == "calls":
        asyncio.run(_calls())
    elif a.cmd == "serve":
        import uvicorn

        from .voice.server import create_app
        asyncio.run(_seed())
        uvicorn.run(create_app(), host="0.0.0.0", port=a.port)
    elif a.cmd == "serve-retell":
        import uvicorn

        from .voice.retell_server import create_app as create_retell_app
        asyncio.run(_seed())
        uvicorn.run(create_retell_app(), host="0.0.0.0", port=a.port)


if __name__ == "__main__":
    main()
