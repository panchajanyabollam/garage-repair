# Progress

## Phase 3: Agent brain, text (2026-12-11)

**Built** (`backend/app/agent/`)
- LangGraph graph per caller turn (`graph.py`): `prepare` (language detection + pack keyword triage net) ->
  `forced_transfer` for safety, and for urgent after hours when `transfer_policy.urgent_after_hours=transfer`
  (never depends on the model) -> `llm` <-> `tools` loop -> `give_up` after `AGENT_MAX_TOOL_STEPS`.
- Typed tools (`tools.py`) calling only `/v1/agent/*` with a tenant-scoped service token and idempotency keys:
  classify_triage, lookup_contact, answer_faq, check_service_area, check_availability, create_booking,
  schedule_callback, take_message, cancel_booking, reschedule_booking, transfer_to_oncall, end_call. Which
  tools the model may use depends on state (no booking for safety, create_booking only after windows were
  offered, cancel/reschedule only for the caller's own jobs). Errors return `{"error": ...}` to the model.
- Prompts: system prompt built from pack + config (stable per config version for prompt caching); per-call
  facts and triage hints as mid-conversation system notes; fixed EN/ES lines for emergencies, outages and
  guardrails (`prompts/lines.py`); pack-supplied safety advice.
- Guardrails (`guardrails.py`): text is released sentence by sentence after checks for prices (unless the
  tenant quotes prices), card numbers, and pack-defined forbidden DIY advice.
- LLM layer (`llm/`): Claude via the Anthropic SDK (streaming, prompt caching, thinking off + low effort for
  live turns, no sampling params), OpenAI fallback, router with a 1.5 s first-token deadline and one
  fallback retry, `LLMUnavailable` -> fixed line + urgent callback. Usage costed from `config/llm_prices.yaml`
  into `usage_costs`.
- Runtime (`runtime.py`): `start` / `turn` / `transfer_failed` for channels; records transcript turns, usage
  and outcome through the core API. Session store in memory (Redis comes with the voice channel).
- Core additions: full `/v1/agent/context`, `check_service_area` (zip/city; geocoding later),
  `/v1/agent/conversations` (+ turns, close), `/v1/agent/usage`, injectable clock for tests, Spanish window
  labels, `transfer_policy.urgent_after_hours`.
- Fake LLM (`integrations/fakes/llm.py`): deterministic rule-based receptionist that reads only what a model
  sees; `FailingLLM` for outages. `python -m app.cli chat --tenant acme [--fake]` (`make chat`).

**Acceptance**
- Conversation suite (`tests/conversations`): all 20 pack scenarios pass with the fake LLM through the real
  graph and core API on Postgres, plus failure scenarios: nobody on call, transfer fails, text-channel
  emergency, first-token timeout -> fallback, both models down, tool error recovery, transcript/usage
  recorded. Emergencies: 100% transfer (car trapped EN/ES, spring broken after hours, ad-hoc emergency).
- Real-model nightly eval: `tests/conversations/eval_real.py` + `nightly-evals.yml` (>= 90% and 100% safety).
  **Pending keys**: runs as soon as `ANTHROPIC_API_KEY` (and optionally `OPENAI_API_KEY`) are repo secrets.
- Unit: both SDKs exercised against mocked HTTP streams, router fallback rules, guardrails, triage, language,
  prompt, tool gating, FAQ retrieval. 172 backend tests; 94% coverage on core + agent.

**Known gaps**
- The 90% real-model pass rate is not measured yet (needs API keys).
- Sessions live in process memory; multi-instance voice needs the Redis store (phase 4).
- Service area is zip/city matching until the Maps adapter (spec 12.5).
- The keyword net can only raise urgency, so "how much is a broken spring?" is triaged urgent (harmless:
  it changes booking horizon and allows transfer, not the conversation).
- `send_sms_confirmation`, photo and T3 tools arrive with their channels/phases.

## Phase 2: Domain core API (2026-12-11)

**Built**
- Services in `core/services/` (routers stay thin): people (users, technicians, hours, holidays, on-call
  schedule/overrides/toggle), contacts (E.164 normalisation, lookup by phone), conversations + interactions,
  calls, callbacks, jobs (status transitions; `completed` and call end emit outbox events), scheduling.
- Scheduling: windows from business hours + pack durations, lead time, holidays, urgent horizon; holds in
  Redis (sorted set per window + Lua, `MemoryHoldStore` fake); bookings need a live hold token; capacity is
  enforced in Postgres by `booking_slots` (unique tenant/window/slot_no) so it holds even if Redis is wrong.
  Cancel and reschedule free/move slots.
- `Idempotency-Key` on every mutating `/v1` POST (`idempotency_keys` table, same tx as the write): replay
  returns the stored response with `idempotent-replayed: true`; same key + different body -> 422.
- Outbox: `emit()` writes `outbox_events` in the business transaction; `outbox_relay` (compose service
  `relay`) moves them to Redis Streams queues by event type with `FOR UPDATE SKIP LOCKED`.
- Service tokens (HS256, `aud=doordesk-core`, scopes): `/v1/agent/*` tools (context, check_availability,
  create/cancel/reschedule booking, schedule_callback, lookup_contact, oncall) need scope `agent`.
- Uniform error body `{"error": {"code", "message"}}`; cursor pagination (`Page[T]`).
- Migration `0002`: `booking_slots`, `idempotency_keys` with RLS.
- OpenAPI at `/v1/openapi.json`, committed as `docs/openapi.json`; TS client regenerated (`make openapi`).

**Acceptance**
- `tests/integration/test_scheduling.py` (9): capacity, lead time, holidays, closed days, hold expiry,
  20 parallel bookings for one window with capacity 2 -> exactly 2 succeed (with and without holds).
- `tests/integration/test_api_v1.py` (10): all routers, idempotency replay/mismatch/concurrency, agent
  scopes, outbox relay.
- OpenAPI generated; CI fails if `docs/openapi.json` is stale.
- Coverage gate in CI: 85% on `app/core` + `app/agent` (91% now). 114 backend tests pass.

**Known gaps**
- Calendar/CRM sync of bookings arrives with phases 6 and 9; bookings are internal-calendar only.
- No staff auth yet (Clerk, phase 5): routes use the dev `X-Tenant-ID` resolver or service tokens.

## Phase 1: Data layer, tenancy, config (2026-12-11)

**Built**
- Tier 1 tables from spec 5 (31 tables): platform (plans, vertical_packs, platform_admins, feature_flags),
  tenant + people, telephony (phone_numbers, retell_agents, calls, transfers, voicemails), work (contacts,
  conversations, interactions, jobs, callbacks), plumbing (external_refs, outbox_events, processed_messages,
  webhook_receipts, usage_costs, notifications, audit_log, weekly_reports). UUIDv7 ids, cents, timestamptz.
- Alembic (`backend/migrations`), migration `0001`: tables, `current_tenant_id()`, RLS enabled + forced with a
  USING + WITH CHECK policy on every tenant table, grants per role, monthly partitions (+ DEFAULT) for
  `interactions`, `usage_costs`, `audit_log` via `ensure_monthly_partitions()`.
- Roles: `migrator` (owns tables), `app_user` (NOBYPASSRLS), `admin_user` (BYPASSRLS, admin console).
  app_user can't touch partitions directly, can't write platform tables, can't delete tenants or
  rewrite `audit_log`.
- `tenant_session(tenant_id)` sets `app.tenant_id` transaction-locally; tenant context middleware with a
  resolver chain (phase 1: `X-Tenant-ID` dev header, disabled in staging/prod); `/v1/tenants/me`,
  `/v1/config/effective`.
- Vertical pack schema (`core/config/packs.py`) and `packs/garage_doors/v1.yaml` extended per spec 7.2:
  bilingual labels, durations, typical values, skills, CRM mappings, triage with LLM criteria, intake JSON
  schemas per job type, FAQ, catalog, follow-up/review templates, report labels, 20 scripted conversations.
- Effective config (`core/config/effective.py`): platform defaults -> pack -> shape preset -> tenant overrides,
  validated (`EffectiveConfig`), versioned by content hash, Redis cache busted on change; settings updates
  keep `tenant_settings_history`. Solo/team presets in `backend/config/business_shapes.yaml`.
- Seed (`python -m app.core.seed`, run by the compose `migrate` service): plans, published packs,
  "Acme Garage Doors" (team) and "Solo Sam's Doors" (solo).

**Acceptance**
- Isolation suite passes (`tests/integration/test_tenant_isolation.py`, 10 tests incl. API level).
- RLS coverage test passes (`tests/integration/test_rls_coverage.py`).
- Effective config for both demo tenants validates and is versioned (`test_effective_config_db.py`).
- Pack v1 validates (`tests/unit/test_packs.py`).
- CI: migrations up/down/up + `alembic check` (no drift), all of the above on Postgres 16.

**Known gaps**
- Tables for later tiers (quotes, leads, reviews, attachments, memberships, campaigns, call_scores,
  crm/calendar connections) arrive with their phases.
- Cross-tenant foreign keys are prevented by the services and RLS on reads, not by composite FKs.
- pg_partman isn't used (not in the stock Postgres image); a scheduled job must call
  `ensure_monthly_partitions()` monthly (phase 8). The DEFAULT partition keeps inserts safe meanwhile.

## Phase 0: Foundation (2026-12-11)

**Built**
- Monorepo per spec section 4: `backend/` (FastAPI app factory, worker entrypoint, settings, layer
  packages), `frontend/` (pnpm workspace: Next.js 15 web app with `/app`, `/tech`, `/admin`, `/signup`
  placeholders; widget and api-client packages), `infra/` (Dockerfiles, Terraform skeleton), `docs/`.
- Settings (`pydantic-settings`) declaring every env var in spec section 22; `.env.example` with dummies.
- Structured JSON logging (structlog) with `trace_id` per request and PII redaction; Sentry hook (no-op without DSN).
- Health: API `/healthz` (liveness) and `/readyz` (Postgres + Redis, 503 when degraded); web `/api/health`;
  worker heartbeat + `app.workers.healthcheck`.
- Worker runtime: handler registry, Redis Streams queue, ack-after-success, broker-error backoff;
  `system` queue as a smoke target.
- Docker Compose: postgres 16, redis 7, localstack (S3/SQS), mailpit, api, worker, web, all with health checks.
- Makefile: `setup up down logs ps smoke test test-integration lint typecheck fmt tf-validate openapi tunnel clean`.
- CI (`ci.yml`): ruff, ruff format, mypy, pytest (unit + integration on Postgres/Redis services),
  eslint, tsc, vitest, Next build, Terraform fmt + validate, Compose stack up + health + integration tests,
  Trivy (report-only). Skeletons: `deploy-staging.yml`, `deploy-prod.yml`, `nightly-evals.yml`.
- Terraform: modules (network, ecs_service, rds, sqs_queue, redis, s3, secrets, alb, cdn) with inputs/outputs,
  staging + production envs wired, no resources yet.
- Garage-door pack copied from the prototype to `backend/packs/garage_doors/v1.yaml` (extended in phase 1).

**Acceptance**
- `make up` starts all services healthy: verified locally.
- `make test` passes: verified locally.
- Health endpoints respond: verified via `make smoke` and `make test-integration`.
- CI green on a PR: see the phase 0 PR.

**Known gaps (by design, later phases)**
- No database schema/migrations yet (phase 1). No auth (phase 6). Terraform has no resources (phase 8).
- SQS queue backend not implemented (phase 8); OpenTelemetry tracing not wired yet (added with the
  Retell WS turn-latency spans in phase 4).
- Coverage gate (85% on `core/` and `agent/`) starts in phase 2, when those packages have code.
