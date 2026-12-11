# Progress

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
