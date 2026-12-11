"""Run the vertical pack's scripted calls against the configured LLM and check outcomes.

Use it to compare models: `PROFILE=laptop receptionist eval` vs `PROFILE=gpu receptionist eval`.
"""

from __future__ import annotations

import statistics

from .agent.session import TextConversation
from .packs import load_pack


async def run_evals(tenant_id: str, pack_key: str = "garage_doors", verbose: bool = True,
                    http=None, llm=None, settings=None) -> list[dict]:
    pack = load_pack(pack_key)
    results = []
    for tc in pack.test_conversations:
        conv = await TextConversation.start(tenant_id, tc.caller_phone, http=http, llm=llm, settings=settings)
        if verbose:
            print(f"\n=== {tc.name} ===\nAGENT: {conv.call.greeting}")
        for line in tc.turns:
            if conv.ended:
                break
            reply = await conv.say(line)
            if verbose:
                print(f"CALLER: {line}\nAGENT: {reply}")
        await conv.close()
        calls = [e for e in conv.call.state.tool_log if "error" not in e["result"]]
        want = tc.expect["tool"]
        hit = [e for e in calls if e["tool"] == want]
        ok = bool(hit) and all(e["args"].get("urgency") == tc.expect["urgency"]
                               for e in hit if "urgency" in tc.expect)
        lat = conv.latencies_ms
        results.append({"name": tc.name, "pass": ok, "tools": [e["tool"] for e in conv.call.state.tool_log],
                        "llm_ms_median": int(statistics.median(lat)) if lat else 0})
    if verbose:
        print("\n--- results ---")
        for r in results:
            print(f"{'PASS' if r['pass'] else 'FAIL'}  {r['name']:<22} tools={r['tools']}  "
                  f"median LLM call {r['llm_ms_median']} ms")
    return results
