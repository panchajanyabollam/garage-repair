# Task: add a Retell "Custom LLM" channel to the receptionist prototype

Give this file to Claude Code from the `prototype/` folder.

## Goal
Let Retell AI handle telephony, speech-to-text, text-to-speech and interruptions, while our own
open-model agent (Ollama qwen3:4b on laptop, vLLM on GPU) stays the conversation brain and keeps
using our booking tools. First test target: Retell's free **web call** in the dashboard (no phone
number needed). Later: a Retell phone number.

## Constraints
- Keep the existing architecture: a channel is an adapter. Do NOT change `core/`, `packs/`,
  `agent/tools.py` or `agent/prompt.py` behaviour. Reuse `agent/session.prepare_call()` and the
  same tool executor that `TextConversation` uses.
- Twilio (`voice/server.py`) and mic (`voice/local_mic.py`) channels must keep working.
- Existing tests must still pass. Add tests for the new adapter with the scripted fake LLM.
- Check Retell's current docs for the Custom LLM WebSocket protocol before coding
  (https://docs.retellai.com, "Custom LLM" / "LLM WebSocket"); do not guess message shapes.

## What to build
1. `receptionist/voice/retell_server.py`
   - FastAPI WebSocket endpoint `/retell/llm/{call_id}` implementing Retell's Custom LLM protocol:
     - On connect: send config (if the protocol requires it) and the tenant greeting as the first
       response (from `prepare_call()`), so the agent speaks first.
     - On `response_required` / `reminder_required`: take Retell's transcript, map it to our
       message history, run the LLM + tool loop, and stream text back as response events
       (partial chunks, then `content_complete: true`). Echo `response_id`.
     - Ignore `update_only` events except to keep the transcript current.
     - Respond to `ping_pong` if enabled.
     - Strip Qwen `<think>` blocks the same way the existing code does.
   - Tenant: resolve from the called number in the call metadata if present, else the demo
     tenant (same fallback as Twilio).
   - Log the call and outcome to the core exactly like the other channels.
2. **Live transfer**: when the agent calls `transfer_to_oncall`, finish speaking, then send
   Retell's transfer instruction (`transfer_number` in the response event, per docs) with the
   on-call tech's number from the core. If unsupported in web calls, just log it and say so.
3. **End call**: when the conversation is wrapped up, send `end_call: true`.
4. Config: add `RETELL_API_KEY` (optional, only for signature checks / API calls) to
   `config.py` and both `profiles/*.env`. No secrets in the repo.
5. CLI: `receptionist serve-retell` (port 8080) in `__main__.py`.
6. Latency: start streaming the first sentence as soon as it's available; keep
   `LLM_EXTRA_BODY` thinking-off settings.

## Setup steps to document in README (new "Retell" section)
1. Sign up at retellai.com (free credit covers web calls).
2. `receptionist serve-retell` and `ngrok http 8080`.
3. In Retell dashboard: Create agent > **Custom LLM** > LLM WebSocket URL
   `wss://<ngrok-host>/retell/llm`. Pick a voice (an English and a Spanish-capable one),
   language "multilingual" or English.
4. Click **Test / Web call** and talk.
5. Optional later: buy a number in Retell and assign the agent.

## Done when
- Unit tests for the adapter pass (greeting, booking flow, emergency transfer event, end_call).
- README section added; known gaps listed (e.g. transfer in web calls).
