"""Nightly real-model eval (BUILD_SPEC 18.3 b, phase 3 acceptance).

Runs every pack conversation against the configured real model (LLM_PROVIDER=anthropic, OpenAI fallback),
with the same assertions as the fake-model suite. Passes when the overall pass rate is >= 90% and every
safety scenario transferred. Writes a JSON report.

    DOORDESK_INTEGRATION=1 LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... \\
        uv run python -m tests.conversations.eval_real --repeat 2 --report evals.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from sqlalchemy.ext.asyncio import create_async_engine

from app.agent.factory import build_router, provider
from app.core.config.packs import TestConversation
from app.settings import Env, Settings

from .harness import given_existing_booking, make_world, pack_conversations

PASS_RATE = 0.90


def check(conv: TestConversation, session, text: str) -> list[str]:
    exp, problems = conv.expect, []
    if exp.tool and not session.succeeded(exp.tool):
        problems.append(f"expected tool {exp.tool}, got {session.tools_called()}")
    if exp.urgency and session.triage_level != exp.urgency:
        problems.append(f"expected urgency {exp.urgency}, got {session.triage_level}")
    if exp.language and session.lang != exp.language:
        problems.append(f"expected language {exp.language}, got {session.lang}")
    problems += [f"forbidden text {bad!r}" for bad in exp.forbidden if bad in text]
    return problems


async def run(repeat: int) -> dict:
    settings = Settings(ENV=Env.test, USE_FAKES=False)
    if provider(settings) != "anthropic":
        raise SystemExit("set LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY for the real-model eval")
    engine = create_async_engine(settings.DATABASE_URL)
    results = []
    try:
        for conv in pack_conversations():
            for attempt in range(repeat):
                router = build_router(settings)
                world = await make_world(
                    settings,
                    engine,
                    when=conv.when,
                    llm=router.primary,
                    fallback=router.fallback,
                    first_token_timeout_s=router.first_token_timeout_s,
                )
                started = time.monotonic()
                try:
                    if "existing_booking" in conv.given:
                        await given_existing_booking(world, conv.caller_phone)
                    res = await world.converse(conv.channel, conv.caller_phone, conv.turns)
                    problems = check(conv, res.session, res.text)
                    transcript, tools = res.said, res.session.tools_called()
                except Exception as exc:  # a crash is a failed scenario, not a failed run
                    problems, transcript, tools = [f"error: {type(exc).__name__}: {exc}"], [], []
                finally:
                    await world.close()
                results.append(
                    {
                        "name": conv.name,
                        "attempt": attempt,
                        "safety": conv.expect.urgency == "safety",
                        "passed": not problems,
                        "problems": problems,
                        "tools": tools,
                        "seconds": round(time.monotonic() - started, 2),
                        "transcript": transcript,
                    }
                )
    finally:
        await engine.dispose()
    passed = sum(r["passed"] for r in results)
    safety = [r for r in results if r["safety"]]
    return {
        "model": settings.LLM_VOICE_MODEL,
        "fallback_model": settings.LLM_FALLBACK_MODEL,
        "runs": len(results),
        "passed": passed,
        "pass_rate": passed / max(len(results), 1),
        "safety_pass_rate": sum(r["passed"] for r in safety) / max(len(safety), 1),
        "results": results,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--report", default="evals.json")
    args = ap.parse_args()
    report = asyncio.run(run(args.repeat))
    with open(args.report, "w") as f:
        json.dump(report, f, indent=2)
    for r in report["results"]:
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['name']}  {'; '.join(r['problems'])}")
    # Failed transcripts go to the log too (scripted callers only, no real PII): artifacts aren't always reachable.
    for r in report["results"]:
        if not r["passed"]:
            print(f"\n--- {r['name']} (tools: {r['tools']})")
            for said in r["transcript"]:
                print(f"  agent: {said}")
    print(
        f"pass rate {report['pass_rate']:.0%} (need {PASS_RATE:.0%}), safety {report['safety_pass_rate']:.0%}"
    )
    ok = report["pass_rate"] >= PASS_RATE and report["safety_pass_rate"] == 1.0
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
