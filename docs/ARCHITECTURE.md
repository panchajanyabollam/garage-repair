# Architecture

Full detail: `BUILD_SPEC.md` sections 2 to 19. This is the short version.

## Five layers
1. **Channels** (`backend/app/channels/`): Retell voice (Custom LLM WebSocket + webhooks), Retell SMS,
   Postmark email, web chat widget, lead sources. Each normalizes input to an *Interaction* event.
2. **Agent brain** (`backend/app/agent/`): one LangGraph graph for voice, chat, email and lead replies.
   Reads the tenant's effective config + vertical pack. LLM router: Claude primary, OpenAI fallback.
   Acts only through typed tools that call the core API.
3. **Domain core** (`backend/app/core/`): FastAPI `/v1`, the only database writer. Tenant scope + RLS.
   Transactional outbox → domain events.
4. **Workers** (`backend/app/workers/`): one process type per queue (`python -m app.main_worker <queue>`).
   Redis Streams locally, SQS in AWS. Idempotent, at-least-once, DLQ per queue.
5. **Integrations** (`backend/app/integrations/`): CRM, calendar, telephony (Retell), messaging, billing,
   geo, reviews. Each behind an adapter with an in-memory fake.

Data: Postgres 16 (RLS on every tenant table), Redis 7 (sessions, locks, rate limits), S3 (recordings, photos).

## Runtime (phase 0)
| Process | Entrypoint | Health |
|---|---|---|
| api | `uvicorn app.main_api:create_app --factory` | `GET /healthz` (liveness), `GET /readyz` (Postgres + Redis) |
| worker | `python -m app.main_worker <queue>` | heartbeat file, `python -m app.workers.healthcheck` |
| web | Next.js standalone server | `GET /api/health` |

Every HTTP request gets a `trace_id` (from `x-request-id` or generated), echoed back and attached to
every JSON log line.
