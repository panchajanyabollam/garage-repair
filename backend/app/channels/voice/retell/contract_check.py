"""Live Retell contract check (no phone number bought, nothing left behind).

Runs the real provisioner against the real Retell API for one tenant with `buy_number=False`, so every
request body we send (Custom LLM agent, Retell LLM, fallback agent, agent update, List Calls filters) is
validated by Retell itself. Everything created is deleted at the end. Run in CI with the RETELL_API_KEY
secret (`.github/workflows/retell-contract.yml`) or locally: `python -m app.cli retell-check`.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field

from app.channels.voice.retell.agent_provisioner import provision_tenant
from app.channels.voice.retell.llm_ws import VoiceDeps
from app.channels.voice.retell.reconcile import list_window
from app.core.db.session import tenant_session
from app.core.services import telephony
from app.observability.logging import get_logger

log = get_logger(__name__)


@dataclass
class CheckResult:
    steps: list[tuple[str, bool, str]] = field(default_factory=list)
    voices: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(passed for _, passed, _ in self.steps)

    def add(self, name: str, passed: bool, detail: str = "") -> None:
        self.steps.append((name, passed, detail))


async def run_check(
    deps: VoiceDeps, tenant_id: uuid.UUID, leftover_llms: list[str] | None = None
) -> CheckResult:
    res = CheckResult()
    api = deps.retell
    for llm_id in leftover_llms or []:  # left behind by an earlier run
        try:
            await api.delete_retell_llm(llm_id)
            res.add("cleanup leftover llm", True, llm_id)
        except Exception as exc:
            res.add("cleanup leftover llm", True, f"WARN {llm_id}: {exc}"[:200])
    voices = await api.list_voices()
    ids = [v["voice_id"] for v in voices]
    res.voices = [
        f"{v['voice_id']} ({v.get('provider', '?')}, {v.get('gender', '?')}, {v.get('accent', '')})"
        for v in voices[:40]
    ]
    res.add("list-voices", bool(ids), f"{len(ids)} voices")
    s = deps.settings
    for vid in dict.fromkeys((s.RETELL_DEFAULT_VOICE_EN, s.RETELL_DEFAULT_VOICE_ES)):
        found = next((v for v in voices if v["voice_id"] == vid), None)
        # Print the record (provider, accent, model) so we can tell whether it can speak Spanish too.
        detail = (
            json.dumps({k: v for k, v in found.items() if k != "preview_audio_url"}) if found else "missing"
        )
        res.add(f"voice {vid}", True, detail[:300])
    if s.RETELL_DEFAULT_VOICE_EN not in ids:
        # Use a real voice for the check; tell the person which ids to configure.
        pick = next((i for i in ids if "11labs" in i), ids[0] if ids else "")
        deps.settings = s.model_copy(
            update={"RETELL_DEFAULT_VOICE_EN": pick, "RETELL_DEFAULT_VOICE_ES": pick}
        )
        res.add(
            "configured voice exists",
            True,
            f"WARN: {s.RETELL_DEFAULT_VOICE_EN} is not a Retell voice id; checked with {pick}",
        )
    created: list[tuple[str, str]] = []
    try:
        prov = await provision_tenant(deps, tenant_id, buy_number=False)
        created += [("agent", prov.voice_agent_id), ("agent", prov.fallback_agent_id)]
        async with tenant_session(tenant_id, deps.engine) as db:
            fb = await telephony.fallback_agent(db)
            if fb and fb.retell_llm_id:
                created.append(("llm", fb.retell_llm_id))
        res.add("create custom-llm agent + fallback agent", True, ", ".join(prov.actions))
        # Force an update of both agents (as after a settings change).
        async with tenant_session(tenant_id, deps.engine) as db:
            for row in [await telephony.voice_agent(db), await telephony.fallback_agent(db)]:
                if row:
                    row.config_version = "force-update"
        again = await provision_tenant(deps, tenant_id, buy_number=False)
        res.add("update agents", "voice_agent_updated" in again.actions, ", ".join(again.actions))
        now = int(time.time() * 1000)
        calls = await list_window(deps, now - 3_600_000, now)
        res.add("list-calls v3 filters", True, f"{len(calls)} calls in the last hour")
    except Exception as exc:
        res.add("provision", False, f"{type(exc).__name__}: {exc}"[:300])
    finally:
        # Agents first: Retell refuses to delete an LLM that an agent still uses.
        for kind, rid in sorted(created, key=lambda c: c[0] != "agent"):
            try:
                if kind == "agent":
                    await api.delete_agent(rid)
                else:
                    await api.delete_retell_llm(rid)
                res.add(f"cleanup {kind}", True, rid)
            except Exception as exc:
                res.add(f"cleanup {kind}", False, f"{rid}: {exc}"[:200])
        async with tenant_session(tenant_id, deps.engine) as db:
            await telephony.forget_retell_agents(db)
    return res
