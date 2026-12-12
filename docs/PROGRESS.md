# Progress

## Phase 8: Production hardening + environments (in progress, 2026-12-11)

**Built**
- Terraform `modules/stack` for staging and production (see docs/DEPLOYMENT.md): VPC without NAT,
  RDS Postgres 16 (PITR backups), ElastiCache Redis (TLS), S3 recordings (KMS, retention), Secrets
  Manager, ALB restricted to CloudFront, CloudFront HTTPS/WSS without a domain, optional WAF, ECS Fargate
  api/web/worker with circuit-breaker rollback, Cloud Map for web -> api, migrate task, EventBridge
  Scheduler jobs, CloudWatch alarms (log-event and metric) to SNS, SES sender identity.
- Deploy pipeline (`deploy.yml`, staging + production with approval), `app.cli db-bootstrap` (roles on
  RDS from the master user), worker `all` mode (relay + every queue in one task), seed `--platform-only`.
- Runbook: fallback-agent drill, failed deploy, point-in-time restore.

**Not yet:** first real deploy (waits on the AWS repo secrets), alarm chaos test, restore drill record.

## Phase 7: Onboarding, provisioning, billing (2026-12-11)

**Built**
- Signup: `/signup` wizard. With Clerk keys: Clerk sign-up, create an organization, then the company form
  (`POST /v1/signup` accepts a signed-in Clerk user whose org has no company yet). Locally/CI: the same form
  via `/v1/dev/signup`. Creates the company (status `onboarding`), owner user and the step records.
- Provisioner worker (`app/workers/onboarding.py`, queue `provisioner`, its own compose service): steps
  account -> voice agents -> phone number -> SMS/A2P -> widget key -> welcome email -> test call -> live, each
  recorded in `provisioning_steps` (RLS) with status, attempts, note and error. Done steps never re-run;
  waiting steps are re-checked; a failing step retries up to 3 times, then waits for "Retry" in the wizard.
  Runs on tenant.created, billing changes, wizard actions and every call.completed while onboarding.
- Numbers are bought only with a plan in good standing and `RETELL_BUY_NUMBERS=true` (fakes always "buy").
- Billing (Stripe, `integrations/billing/stripe_api.py` + `FakeStripeAPI`): Checkout (subscription, 14-day
  trial, base + metered price), Customer Portal, signed webhooks (`/v1/webhooks/stripe`, raw-body HMAC,
  deduped by event id) -> `billing_status`, plan, trial end. Dunning: payment failed -> 7-day grace ->
  `paused` (calls still answered, messages taken) via `app.cli billing-sweep`; payment restores the status.
  Daily minutes -> Stripe meter events (`app.cli report-usage`, one event per tenant per day, deduped).
- Plan gating: features/limits from `plans`; user limit enforced on `POST /v1/users` (402 `plan_limit`).
- Call-forwarding codes (AT&T, T-Mobile, Verizon codes; RingCentral, Grasshopper, Google Voice steps) in
  `core/config/forwarding.yaml`, shown with the tenant's number. Go-live checklist in the wizard.
- Clerk in the web app: `ClerkProvider`, `<SignIn>`, `<SignUp>`, `<CreateOrganization>`, Clerk middleware,
  all switched on by the publishable key (`CLERK_PUBLISHABLE_KEY` is mapped to the browser bundle). The API
  derives the Clerk issuer and JWKS URL from the publishable key. `app.cli clerk-check` (workflow
  `clerk-check.yml`, push tagged `[clerk-check]`) checks the real keys read-only.

**Acceptance**
- Backend: signup (Clerk + dev), full path to `live` (checkout webhook, number, forwarding codes, test call),
  failed step -> recorded error -> retries -> gives up -> manual retry resumes, number purchase switch,
  webhook signature/dedupe, dunning grace -> paused -> restored, usage metering dedupe, plan limits.
- Playwright: brand-new company signs up, picks a plan, gets a number from the provisioner worker, sees
  forwarding codes and the checklist (stack in compose). All 5 browser tests pass locally.
- **Not yet (staging, phase 8):** "signup to a live answered call in < 30 min" needs the deployed stack, real
  Stripe test keys/prices and a real Retell number (`RETELL_BUY_NUMBERS=true` in staging). The
  "Talk to your AI" browser call needs Retell's web SDK in the wizard (next UI pass).

## Phase 6: Dashboards v1 + auth (2026-12-11)

**Built**
- Sign-in: Clerk session tokens verified per Clerk's manual JWT guide (RS256 via JWKS or PEM key, `iss`,
  `azp` against allowed origins, `sts != pending`; bearer header or `__session` cookie). Active org (`o.id`)
  -> tenant through a narrow `org_lookup` RLS policy (migration 0005); user -> `users.clerk_user_id`; our
  `users.role` is the permission source. Dev login (`/login`, demo users) for local and CI only.
- Roles enforced by the API: owner/office for the dashboard routers, owner-only billing and team edits,
  technicians only on `/v1/tech/*` (and only their own jobs); service tokens keep agent/worker access.
- API: `/v1/me`, `/v1/home`, signed 5-minute recording links (S3 presign, or API-signed proxy links where
  the browser can't reach S3), `/v1/billing`, `/v1/tech/jobs|oncall|transfers`, `/v1/events/stream` (SSE,
  RLS-scoped outbox poll), `job.updated` events, per-tenant S3 prefixes for recordings.
- Web (Next.js, TanStack Query, typed api-client, same-origin `/v1` proxy): owner/office dashboard (home,
  calls list + detail with audio/transcript/summary, job sheet with edit/assign, callbacks, contacts,
  settings incl. on-call and team, billing), technician PWA (`/tech`: today's jobs, map link, en route ->
  in progress -> completed with invoice amount, on-call switch, recent transfers), live refresh via SSE,
  EN/ES strings by user locale.
- Demo seed: technician logins for Dave and Rosa (Acme) and Sam (solo); `make demo-data` adds a finished
  call with recording and today's job.

**Acceptance**
- Playwright (`make e2e`, runs in CI on the compose stack): owner logs in, sees the call with playable
  audio + transcript + summary, edits the job and assigns Dave; Dave sees it on `/tech` (phone viewport)
  and completes it with an invoice amount; office user can't see billing (UI and API); Solo Sam's sees
  nothing of Acme. Passed locally against the full `make up` stack.
- API tests: Clerk token checks (bad azp/iss/exp/pending/forged), unknown org/user, roles, tech scoping,
  signed links, tenant B isolation for users, SSE. Full suite 228 passed, coverage 93% on core + agent.
- **Not yet:** "deploy to staging and demo the full inbound-call loop" needs the AWS staging stack
  (phase 8) and a Clerk instance (`docs/HUMAN_TODO.md`). The web app's Clerk sign-in UI is wired when
  Clerk keys exist; until then dev login is the only sign-in (never enabled in staging/production).

## Phase 5: Post-call pipeline (2026-12-11)

**Built**
- Workers (`app/workers/postcall.py`), each behind `once()` (`processed_messages`, keyed on the outbox
  `event_id`) plus per-send dedupe keys on `notifications`:
  - `summarizer` (call.completed; call.analyzed only fills a missing summary): facts written by code from the
    call brief, a 1-2 sentence narrative + sentiment from `LLM_ASYNC_MODEL`; falls back to the facts alone.
    Emits `call.summarized` once.
  - `notifier`: owner/office/on-call summary (email and/or SMS per `notify_policy`), urgent alerts for
    `transfer.failed` and urgent/safety `callback.created` (one per emergency per recipient and channel),
    customer booking confirmation (Retell SMS from the tenant's A2P-approved number, else email) and
    scheduled 24 h / 2 h reminders.
  - `reminders` sweep (`python -m app.cli send-reminders`; cancelled if the job moved or was cancelled).
  - `usage_meter`: Retell cost from `call_cost.combined_cost` (else per-minute estimate), LLM rows linked to
    the call, email/SMS rows per send; `calls.cost_cents` recomputed.
  - `recordings`: copies Retell's `recording_url` to S3 (SSE-KMS) and stores the key.
- Adapters with fakes: Postmark / SMTP email, AWS End User Messaging SMS / Retell SMS / none (`STAFF_SMS_PROVIDER`),
  S3 blob store. Unit prices in `config/unit_prices.yaml`.
- Migration 0004: notifications get `dedupe_key` (unique per tenant), `due_at`, `sent_at`, `call_id`, `payload`.
- `call_ended` webhook stores `recording_url` and `call_cost`.
- Default Retell voice `retell-Cimo` (Panchu's pick, verified against the live voice list). Spanish voice
  left as a placeholder (English first, by Panchu's choice).

**Acceptance**
- Core E2E (18.4) in `tests/e2e/test_core_path.py`, all fakes: inbound call → WebSocket booking →
  call_ended + call_analyzed → relay → workers → job and summary visible through the API, owner summary
  email sent once, customer confirmation SMS from the tenant number, recording stored, cost rows for
  retell/llm/email/sms; redelivery sends nothing new; reminders sent once at due time. A dropped emergency
  transfer gives exactly one urgent alert per recipient and channel. Runs in CI.
- Full suite 215 passed; coverage 94% on core + agent; ruff, mypy clean.
- Staging (owner gets email + SMS within 60 s of a real call): waits for staging (phase 8) and the Postmark
  token / SMS sender in `HUMAN_TODO.md`.

## Phase 4: Retell voice channel (2026-12-11)

**Built** (`backend/app/channels/voice/retell/`)
- `protocol.py`: Pydantic models for every Custom LLM WebSocket frame, the `call_inbound` webhook and the
  lifecycle webhooks (unknown fields and frame types are ignored). `signature.py`: `X-Retell-Signature`
  HMAC-SHA256 over raw body + timestamp, 5-minute window.
- `llm_ws.py` (`RetellLLMSession`): config + ping/pong, greeting as response 0, one turn at a time, stale
  `response_id` chunks dropped, transfer as the last chunk (`transfer_number`), next ring target when Retell
  hands the caller back, urgent callback + end when none answers, `reminder_required` → "are you still
  there?", fixed line + `end_call` on any internal error, resume after reconnect (sessions in Redis),
  per-call turn latency p50/p95 saved on the call.
- `inbound_webhook.py`: resolves the tenant by dialled number (narrow RLS lookup policy, migration 0003),
  registers call + conversation once per `call_id`, returns the Custom LLM agent with metadata; paused
  tenants and tenants without a synced agent get the fallback agent; unknown numbers get the platform
  voicemail agent (if set).
- `events_webhook.py`: call_started / call_ended / call_analyzed / transfer_* → calls + transfers rows,
  `call.completed`, `call.analyzed`, and `transfer.failed` + urgent callback when a transfer never bridged
  (also when the caller never came back to the agent). Receipts dedupe retries.
- `agent_provisioner.py`: one multilingual Custom LLM agent per tenant, a Retell-hosted fallback agent
  (Retell LLM, message-taking prompt), number purchase with area-code fallback, binding (fallback agent as
  inbound agent + our inbound webhook), re-sync on `tenant.config_changed`, release on offboarding.
- `reconcile.py`: List Calls over a window → calls we never heard about (API down) are stored with their
  transcript and flagged `reconciled`, so `call.completed` drives the owner summary.
- `router.py`: `/v1/voice/retell/inbound`, `/v1/voice/retell/events`, `WS /v1/voice/retell/llm/{call_id}`,
  `POST /v1/voice/web-call` (backend for "Talk to your AI").
- Retell REST adapter `integrations/telephony/retell_api.py` + `integrations/fakes/retell.py`
  (`FakeRetellAPI`, `FakeRetellCall` WebSocket driver). Workers `provisioner` and `reconciler`;
  CLI `retell-provision`, `retell-reconcile`; `make tunnel` prints the URLs to set.
- Tenant setting `voice` (voice id, responsiveness, interruption sensitivity, backchannel, silence and
  duration limits, reminders). `tenant.created` / `tenant.config_changed` events now emitted.

**Acceptance**
- FakeRetell tests (`tests/conversations/test_voice_retell.py`, 18): greeting, booking, Spanish, emergency
  transfer, transfer failure (next target, then urgent callback, no duplicate on the end webhook), dropped
  transfer still alerts, end_call, stale response_id dropping (before and mid-stream), reconnect without
  re-greeting, unregistered call refused, reminder, inbound dedupe + signature, paused tenant → fallback
  agent, events idempotency, web call, provisioning + area-code fallback, reconciliation. Passing locally.
- Turn latency p50 recorded per call (`calls.latency_p50_ms`, `latency_p95_ms`); the suite prints the p50
  (fake LLM, in-process core: ~6 ms; the real number comes from staging).
- Manual (needs Retell keys, see HUMAN_TODO): web call to the demo tenant books a job; real phone call to a
  staging number books a job; a safety call transfers to a test cell.

**Known gaps**
- Reconciliation and provisioning run from workers/CLI; the 15-minute schedule arrives with phase 8.
- Warm transfer with whisper is not used: Custom LLM responses only carry `transfer_number` (cold);
  the summary-to-tech SMS comes with the phase 5 notifier.
- `scripts/make_test_call.py` (outbound test call) waits for Create Phone Call in phase 11 (outbound).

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
