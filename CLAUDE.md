# CLAUDE.md: conventions for building DoorDesk

Read `BUILD_SPEC.md` first. It is the source of truth; this file is how we work.

## Process
- Work **phase by phase** (BUILD_SPEC section 20). Don't start phase N+1 until every acceptance
  criterion of phase N passes in CI. At the end of each phase update `docs/PROGRESS.md`.
- The core path (call → triage → book/callback/transfer → job sheet → owner summary) must never break.
- **Check vendor docs before coding any integration** (Retell: https://docs.retellai.com/llms.txt).
  Where docs disagree with the spec, the docs win; record it in `docs/DECISIONS.md`.
- Blocked on something only a human can do? Build against the fake, add it to `docs/HUMAN_TODO.md`, continue.

## Hard rules
- **Retell only. No Twilio anywhere** (numbers, calls, transfers, customer SMS all via Retell).
  `tests/unit/test_layout.py` fails if "twilio" appears in product code.
- **No trade logic in code.** Garage-door specifics live in `backend/packs/garage_doors/`.
  No `if solo:` branches: business shape is policy data.
- **The agent never touches the database.** It acts only through typed tools that call the core API
  (`app/agent/core_client.py`). Emergency handling never depends on model output (`forced_transfer`).
- **Every external call is behind an adapter with an in-memory fake** in `integrations/fakes/`.
  No test may need a paid account or network access.
- **Secrets never in the repo.** Every setting is declared in `backend/app/settings.py` and listed
  with a dummy value in `.env.example` (a test enforces this).
- **LLM model ids come from settings** (`LLM_VOICE_MODEL`, `LLM_ASYNC_MODEL`, `LLM_FALLBACK_MODEL`),
  never hard-coded.
- Staff-alert SMS provider is an **open decision**: always go through `STAFF_SMS_PROVIDER`.

## Code
- Backend: Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy 2.0 async, Alembic. Layers:
  `channels/` (1) → `agent/` (2) → `core/` (3, the only DB writer) → `workers/` (4) → `integrations/` (5).
- **Tenant data only through `tenant_session(tenant_id)`** (or the `tenant_db` dependency). Never set
  `app.tenant_id` by hand, never use `admin_session` outside the admin console. Every new table with
  `tenant_id` needs RLS in its migration; `test_rls_coverage.py` fails otherwise.
- Migrations: expand/contract only, hand-check autogenerate output, keep `alembic check` clean.
- Routers are thin; logic lives in `core/services/`. Pydantic I/O models in `core/schemas/`.
- Logging: `app.observability.logging.get_logger`; bind `tenant_id`, `conversation_id`, `call_id`
  with `bind_context`. Never log raw PII; the redaction processor is a safety net, not a license.
- Workers: register with `@handler("<queue>")` in `app/workers/`; handlers must be idempotent.
- Lint/types: ruff (`make lint`), mypy strict on `app/core` and `app/agent` (`make typecheck`).
- Frontend: Next.js 15 App Router, TypeScript strict, Tailwind; API calls only via `@doordesk/api-client`
  (regenerate with `make openapi`).
- Tests: unit in `backend/tests/unit`, real Postgres/Redis in `tests/integration` (gated by
  `DOORDESK_INTEGRATION=1`), scripted conversations in `tests/conversations`, core E2E in `tests/e2e`.
  Coverage gate 85% on `core/` and `agent/` (enforced from phase 2).

## Commands
`make up` · `make seed` · `make chat` · `make test` · `make test-integration` · `make lint` · `make typecheck` · `make tf-validate` · `make openapi`
