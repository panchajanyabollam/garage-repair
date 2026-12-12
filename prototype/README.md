# Garage door AI receptionist: open-model prototype

A bare-bones phone receptionist for a garage door company, built only from open models.
It greets the caller, triages emergency vs routine, collects details, and then books a
job, schedules a callback, or transfers the caller live to the on-call technician.
It handles English and Spanish.

The same code runs in two places, and only configuration changes between them:

| | Laptop (CPU) | Rented GPU (RunPod / Vast / Lambda) |
|---|---|---|
| LLM | Ollama, `qwen3:4b` (or `llama3.2:3b`) | vLLM, `Qwen/Qwen3-8B` (8–14B fits one 24–48 GB card) |
| Speech to text | faster-whisper `small`, int8 | faster-whisper `large-v3-turbo`, float16 |
| Text to speech | Kokoro (ONNX) | Kokoro |
| Good for | text chat, building, scripted tests, slow voice | real phone calls at about 1 s per turn |
| Config | `PROFILE=laptop` (`profiles/laptop.env`) | `PROFILE=gpu` (`profiles/gpu.env`) |

---

## 1. How the pieces fit

```
                 ┌──────────────── channels ────────────────┐
  phone call ──► │ Twilio ─► /twilio/voice (TwiML)          │
                 │        ─► /twilio/ws  (8 kHz audio)       │
                 │           Pipecat pipeline:               │
                 │  VAD ─► Whisper ─► triage hint ─► LLM ─► Kokoro ─► caller
  laptop mic ──► │  (same pipeline, local audio transport)   │
  typing     ──► │  text chat loop (no audio)                │
                 └──────────────────┬────────────────────────┘
                                    │ same prompt, same tools
                 ┌──────────────────▼────────────────────────┐
                 │ agent brain                               │
                 │  system prompt = rules + tenant + pack    │
                 │  tools: check_availability, create_booking│
                 │   schedule_callback, transfer_to_oncall,  │
                 │   end_call                                │
                 └──────────────────┬────────────────────────┘
                                    │ HTTP only
                 ┌──────────────────▼────────────────────────┐
                 │ core API (FastAPI): the only DB writer     │
                 │  tenants, technicians, fake calendar,     │
                 │  bookings, callbacks, transfers, call log │
                 └──────────────────┬────────────────────────┘
                                    ▼
                          SQLite (Postgres later)

   vertical pack (packs/garage_doors.yaml): job types, triage rules, intake,
   persona, greetings EN/ES, trade rules, scripted test calls. Pure data.
```

**Why it's built this way**

- **The LLM is just a URL.** Ollama and vLLM both speak the OpenAI chat API, so the agent
  talks to `LLM_BASE_URL` and never knows which one is behind it. Moving to the GPU, or to a
  hosted API later, is an env change.
- **The agent can't touch the database.** Each tool is a thin wrapper over one core API call
  (`receptionist/agent/tools.py`). The core enforces tenant scope and booking rules, such as
  "no double-booking past crew capacity". Tool errors go back to the model as
  `{"error": ...}`, so it recovers mid-call (offers another window or a callback) and the
  call doesn't crash.
- **Trade knowledge is data.** Everything about garage doors is in
  `packs/garage_doors.yaml`. HVAC or plumbing would be another YAML file, with no code change.
- **A keyword triage net.** Small models sometimes miss urgency. Before the LLM sees each
  caller turn, the pack's keyword rules (EN + ES) can add a hint such as *likely SAFETY:
  car trapped*. The LLM still decides, but a trapped car won't get treated as routine.
  The hint is kept out of the saved transcript.
- **One brain, many channels.** Text chat and voice share `prepare_call()`, which loads the
  tenant context, builds the prompt and tools, and opens the call log. Only the loop
  differs: in voice, Pipecat runs the tool loop; in text, `TextConversation` does.

**Triage policy** (set in the pack and the prompt):

| Level | Example | Office open | Office closed |
|---|---|---|---|
| safety | car or person trapped, injury | transfer to on-call now | transfer to on-call now |
| urgent | door won't close, spring or cable snapped | same/next-day window | transfer to on-call |
| routine | opener slow, noisy, quotes, tune-up | book a window | book a window |

If nobody is on call, or the caller prefers it, the agent schedules a callback.

## 2. Code map

```
receptionist/
  config.py            all runtime settings (env + profile file)
  packs.py             loads/validates vertical packs, keyword triage
  core/api.py          FastAPI core: tenants, availability, bookings, callbacks, transfers, calls
  core/models.py       tables (every row has tenant_id)
  core/seed.py         demo tenant "Acme Garage Doors" (2 crews, Dave on call)
  agent/prompt.py      system prompt + greeting built from tenant + pack
  agent/tools.py       tool specs (OpenAI format) + executor -> core API
  agent/core_client.py HTTP client for the core (in-process if CORE_URL is empty)
  agent/session.py     prepare_call() shared by channels; TextConversation loop
  voice/pipeline.py    Pipecat pipeline: VAD, Whisper, triage hint, LLM+tools, Kokoro/Piper
  voice/server.py      Twilio webhook + media-stream WebSocket, live transfer via Twilio REST
  voice/local_mic.py   same pipeline on laptop mic/speakers
  evals.py             runs the pack's scripted calls against the real model
  __main__.py          CLI
packs/garage_doors.yaml
profiles/laptop.env, profiles/gpu.env
scripts/gpu_up.sh      one-shot bring-up on a GPU box
tests/                 core + agent tests against a scripted fake LLM (no model needed)
```

## 3. Run it on a laptop

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/) (or plain pip).

```bash
# 1. Model server
#    install Ollama from https://ollama.com, then:
ollama pull qwen3:4b            # ~2.5 GB; or: ollama pull llama3.2:3b

# 2. App
uv venv -p 3.12 && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest -q                       # 10 tests, no model needed

# 3. Talk to it by typing
receptionist chat               # creates the demo tenant on first run
receptionist calls              # see the logged call, bookings, callbacks
receptionist eval               # scripted calls: pass/fail + LLM latency
```

To use Llama instead of Qwen, set `LLM_MODEL=llama3.2:3b` and `LLM_EXTRA_BODY={}`, either in `.env` or inline.

**Try these in chat:**
- "My opener died, it's not urgent." Expect a routine booking.
- "The spring snapped and my car is trapped!" Expect a live transfer to Dave.
- "Hola, quiero un presupuesto para una puerta nueva, llámenme mañana." Expect a Spanish callback.

**Voice on the laptop (optional, slow on CPU):**
```bash
uv pip install -e ".[voice,mic]"   # needs PortAudio (brew install portaudio / apt install portaudio19-dev)
receptionist mic                    # first run downloads Whisper small + Kokoro (~0.6 GB)
```

**A real phone call from the laptop:** buy a Twilio number, then run
`ngrok http 8080`. Set `PUBLIC_URL` to the ngrok https URL, and set `TWILIO_ACCOUNT_SID`
and `TWILIO_AUTH_TOKEN` in `.env`. Run `receptionist serve`. In Twilio, set the number's
"A call comes in" webhook to `POST {PUBLIC_URL}/twilio/voice`. The demo tenant's number is
`+15550100000`. Calls to any number that isn't set up go to the demo tenant, so this works
right away. To route by number, change `phone_number` in `core/seed.py`.
Expect several seconds of delay per turn on a CPU.

## 4. Switch to a GPU

There are no code changes. On a fresh Ubuntu + CUDA pod (RunPod "PyTorch" template, one
RTX 4090 / A6000 / L40S / A100):

```bash
# copy this folder to the pod (git clone, scp or runpodctl), then:
export PUBLIC_URL=https://<pod-id>-8080.proxy.runpod.net   # RunPod HTTP proxy for port 8080
export TWILIO_ACCOUNT_SID=...  TWILIO_AUTH_TOKEN=...
bash scripts/gpu_up.sh
```

The script installs the app, starts vLLM with tool calling on port 8000, runs
`receptionist eval`, and then starts the phone server on 8080. Point the Twilio webhook at
`{PUBLIC_URL}/twilio/voice`. To try a bigger model, run `LLM_MODEL=Qwen/Qwen3-14B bash scripts/gpu_up.sh`.

What `PROFILE=gpu` changes is only `profiles/gpu.env`:
`LLM_BASE_URL` (vLLM), `LLM_MODEL`, `LLM_EXTRA_BODY` (vLLM's thinking switch),
`STT_MODEL=large-v3-turbo`, `STT_DEVICE=cuda`, `STT_COMPUTE_TYPE=float16`.

## 5. Configuration reference

| Variable | Meaning |
|---|---|
| `PROFILE` | `laptop` or `gpu`: which `profiles/*.env` supplies defaults |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | any OpenAI-compatible endpoint |
| `LLM_EXTRA_BODY` | JSON fields for the provider. It turns Qwen3 "thinking" off: Ollama uses `{"reasoning_effort":"none"}`, vLLM uses `{"chat_template_kwargs":{"enable_thinking":false}}` |
| `STT_MODEL`, `STT_DEVICE`, `STT_COMPUTE_TYPE` | faster-whisper model and hardware |
| `TTS_ENGINE`, `TTS_VOICE` | `kokoro` (`af_heart`, Spanish `ef_dora`) or `piper` |
| `DATABASE_URL` | SQLite by default; a Postgres URL also works |
| `CORE_URL` | empty: the core runs in-process. Set it to call a separately deployed core |
| `PUBLIC_URL`, `TWILIO_*` | phone calls and live transfer |

## 6. What was verified, and what wasn't

Verified in the build environment (no GPU, and no model downloads allowed there):
- All 10 tests pass. They cover the calendar and crew capacity, double-booking refusal,
  tenant isolation, transfer fallback when nobody is on call, the full booking, emergency
  transfer and Spanish callback flows through the real OpenAI client against a scripted
  fake model, `<think>` stripping, the Twilio webhook TwiML, and the EN/ES triage keywords.
- `receptionist chat` works end to end against a mock model server.
- The Pipecat 1.18 pipeline builds: services, tool schema, VAD, aggregators and worker.
  Kokoro synthesized English and Spanish on CPU (about 1 s for 4 s of audio).

Not verified yet. Do these first on your machine:
- A real LLM (Ollama/vLLM). Run `receptionist eval`; how well a 4B model follows the
  tool protocol is the main thing to watch.
- Whisper model download and transcription, plus a live Twilio call and transfer.

## 7. Retell (Custom LLM channel)

[Retell AI](https://retellai.com) handles telephony, speech-to-text, text-to-speech, and
interruption detection. This channel plugs the receptionist agent into Retell as a **Custom LLM**
WebSocket server: Retell calls our endpoint with the live transcript, we run the LLM + tools, and
send the reply back using Retell's response-streaming protocol.

### Quick start (web call, no phone number needed)

1. Sign up at [retellai.com](https://retellai.com) (free credit covers web calls).
2. Start the server and expose it:
   ```bash
   receptionist serve-retell          # port 8080 by default
   ngrok http 8080
   ```
3. In the Retell dashboard: **Agents → Create agent → Custom LLM**.
   - **LLM WebSocket URL**: `wss://<ngrok-host>/retell/llm/my-agent`
   - Pick a voice (e.g. `11labs - Myra` for English, or a Spanish-capable one).
   - Language: **Multilingual** or English.
4. Click **Test → Web call** and talk to the agent.

Optional: buy a Retell phone number and assign the agent to it. Calls to that number are
automatically routed to your Custom LLM endpoint. Set `RETELL_API_KEY` in `.env` if you want
to verify Retell's WebSocket request signatures in future.

### Configuration

| Variable | Meaning |
|---|---|
| `RETELL_API_KEY` | Optional. Retell API key for future signature verification. |

### Known gaps

- **Live transfer in web calls**: The server sends `transfer_number` in the response event (correct
  per the protocol), but Retell's web call widget does not perform the actual transfer; it only
  works on phone calls. The number is logged. Test on a real Retell phone number to verify.
- **No signature verification**: The `/retell/llm/*` endpoint is unauthenticated. Add Retell
  webhook-style signature verification before using in production.
- **Single-chunk response**: The server sends the full LLM response as one content chunk followed
  by `content_complete: true`, rather than sentence-by-sentence. This is correct per the protocol
  but slightly increases time-to-first-word compared to true streaming. Upgrade `_llm_turn` to
  use `stream=True` LLM calls for lower latency.

## 8. Known limitations (on purpose, for a prototype)

- **TTS voice doesn't switch languages.** The agent answers in Spanish, but Kokoro keeps
  the configured voice. Next step: switch the voice when Whisper detects Spanish.
- **Rough transfer timing.** The Twilio transfer starts 6 s after the agent says
  "connecting you". There's no retry, and no return to the agent if the tech doesn't answer.
- **CPU voice is slow.** Expect multi-second turns. Use the laptop for text and scripted
  tests, and the GPU for calls.
- **Left out for now:** auth on the core API, Twilio signature validation, email/SMS
  summaries, queues/workers, the CRM adapter, dashboards, Postgres RLS + Alembic,
  per-call cost tracking, and recording consent.
- **Scripted evals use fixed caller lines.** They're a smoke test of triage and tool use,
  not a conversation simulator.
