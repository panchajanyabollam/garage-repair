# Progress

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
