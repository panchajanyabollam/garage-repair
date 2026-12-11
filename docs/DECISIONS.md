# Decisions

## Baked into the spec (BUILD_SPEC 0.2)
| # | Decision | Default |
|---|---|---|
| D1 | Conversation on calls | Retell Custom LLM WebSocket → our agent |
| D2 | Numbers and calls | Retell only, **no Twilio account** (confirmed by the product owner 2026-12-11) |
| D3 | LLM | Claude primary (`claude-haiku-5-5` live turns, `claude-sonnet-5-5` async), OpenAI fallback |
| D4 | CRMs | Jobber + Housecall Pro full; ServiceTitan behind a flag |
| D5 | Calendars | Google + Microsoft 365 + built-in scheduler |
| D6 | Cloud | AWS (ECS Fargate, RDS, SQS, EventBridge Scheduler, ElastiCache, S3, Secrets Manager, KMS), Terraform, GitHub Actions |
| D7 | Billing | Stripe subscriptions + metered minutes |
| D8 | Scope | All three tiers, in phase order |
| D9 | Auth | Clerk |
| D10 | Email / SMS | Postmark email; Retell SMS for customers; staff alerts: see open decision |
| D11 | Geo | Google Maps Platform |

## Open
- **Staff alert SMS (owner / on-call):** AWS End User Messaging SMS (current default), Retell SMS after
  A2P approval, or app push only. Deferred by the product owner (2026-12-11). Isolated behind
  `STAFF_SMS_PROVIDER=aws|retell|none`; changing it is config only.
- **OpenAI fallback model id:** `LLM_FALLBACK_MODEL` defaults to a placeholder (`gpt-4.1-mini`).
  Confirm against current OpenAI docs in phase 3.

## Made during the build
| Date | Phase | Decision | Why |
|---|---|---|---|
| 2026-12-11 | 0 | Monorepo lives at the repo root (spec shows it under `doordesk/`). | The repo *is* the product. |
| 2026-12-11 | 0 | The earlier prototype moved to `prototype/`, kept as reference, excluded from CI. | Spec says reuse pack, slot logic, tool specs, test conversations; voice/Twilio code is not used. |
| 2026-12-11 | 0 | Retell endpoint paths in settings follow spec 2.3 (`/v1/voice/retell/...`). SMS events: `/v1/sms/retell/events` (placeholder). | Confirm against Retell docs in phase 4/11. |
| 2026-12-11 | 0 | Local queue backend is Redis Streams (one stream `q:<queue>`, consumer group `workers`). SQS backend comes in phase 8. | Spec section 3. |
| 2026-12-11 | 0 | App connects as non-superuser `doordesk_app` (NOBYPASSRLS); migrations run as owner `doordesk`. | RLS must apply to the app (phase 1). |
| 2026-12-11 | 0 | uv is installed in images from PyPI (`pip install uv`), not copied from the ghcr image. | Works behind restrictive registries/proxies. |
| 2026-12-11 | 0 | pnpm hoists `*eslint*` publicly (`pnpm-workspace.yaml`). | `eslint-config-next` resolves plugins from the project root. |
| 2026-12-11 | 0 | Trivy runs report-only in phase 0; becomes blocking (CRITICAL) in phase 8. | Avoid red CI from upstream CVEs before there is anything to deploy. |
| 2026-12-11 | 0 | Log redaction masks phone numbers and emails in all string fields except `*_id` keys. | PII rule (spec 17); ids can contain digit runs. |
| 2026-12-11 | 1 | DB roles named per spec 5.6: `migrator`, `app_user`, `admin_user` (phase 0's `doordesk_app` renamed). New env `DATABASE_MIGRATOR_URL`. | Spec. |
| 2026-12-11 | 1 | `tenants` pins its pack by `vertical_pack_key` + `pack_version` instead of a `vertical_pack_id` FK. | Pinning is by key/version; the published definition is looked up in `vertical_packs`. |
| 2026-12-11 | 1 | `current_tenant_id()` = `NULLIF(current_setting('app.tenant_id', true), '')::uuid`; tenant is set with `set_config(..., true)` (transaction-local, same as SET LOCAL but parameterizable). | No tenant set -> zero rows, never an error path that leaks. |
| 2026-12-11 | 1 | Native monthly partitions + DEFAULT partition, created by `ensure_monthly_partitions()`, instead of pg_partman. | pg_partman isn't in the stock image; revisit on RDS (phase 8). |
| 2026-12-11 | 1 | `processed_messages` and `webhook_receipts` are platform tables (no tenant_id, no RLS). | Both are written before/independent of tenant resolution. |
| 2026-12-11 | 1 | `audit_log.tenant_id` is nullable (platform actions); RLS shows a tenant only its own rows; app_user may only SELECT/INSERT it. | Append-only audit. |
| 2026-12-11 | 1 | Business-shape presets and platform defaults are YAML in `backend/config/`; tenant pack overrides limited to greeting, persona, faq, catalog, follow-up/review templates, report labels. | Shape is data (spec 7.3); trade logic stays in the pack. |
| 2026-12-11 | 1 | Phase 1 tenant resolution is an `X-Tenant-ID` header, enabled only when ENV is local/test. | Real resolvers (Clerk, service tokens, dialled number) come with phases 2, 4, 6. |
| 2026-12-11 | 1 | Demo tenant ids are uuid5 of their slug. | Idempotent seed under RLS. |
| 2026-12-11 | 2 | Booking capacity is enforced in Postgres (`booking_slots`, unique tenant/window/slot_no, `ON CONFLICT DO NOTHING` over slot 1..capacity); Redis holds only reserve, they never decide. | Correct under concurrency even if Redis loses holds. |
| 2026-12-11 | 2 | Idempotency key row is inserted first in the same transaction as the write; concurrent duplicates wait on the unique index, then replay. Same key + different body -> 422. | Exactly-once effects without a distributed lock. |
| 2026-12-11 | 2 | Service tokens are HS256 JWTs (`aud=doordesk-core`, `tid`, `sub`, `scp`) signed with `SERVICE_TOKEN_SECRET`; a valid token's tenant wins over the dev header. | Agent/workers call the core API as a tenant without a user session. |
| 2026-12-11 | 2 | The outbox relay is its own compose service (`relay`, worker image) running as `admin_user`, claiming rows with `FOR UPDATE SKIP LOCKED`. | Relay reads all tenants; several relays can run safely. |
| 2026-12-11 | 2 | Coverage measured with `concurrency = ["greenlet", "thread"]`. | SQLAlchemy async runs ORM code in greenlets; otherwise coverage under-reports. |
