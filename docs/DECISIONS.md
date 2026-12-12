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
| 2026-12-11 | 3 | Emergencies are deterministic: the keyword net (or the model's classify_triage) raising to safety, or urgent after hours with policy `transfer`, routes to a `forced_transfer` node that announces, gives pack safety advice and transfers without asking the model. | Spec 8.1/8.3: safety must never depend on model output. |
| 2026-12-11 | 3 | Keyword matching tolerates one extra word between keyword words ("spring just broke" matches "spring broke"). | Keeps the pack lists short without missing obvious phrasings. |
| 2026-12-11 | 3 | Live turns call Claude with thinking disabled and effort low; no temperature (current models reject sampling params). Both are settings (`LLM_VOICE_THINKING`, `LLM_VOICE_EFFORT`). | Voice latency budget; checked against the current Anthropic SDK (2.20). |
| 2026-12-11 | 3 | Per-call facts and triage hints are mid-conversation `system` messages, kept append-only in history; the system prompt is static per config version. | Prompt-cache hits; no history edits. |
| 2026-12-11 | 3 | Tool name `end_call` (pack vocabulary) instead of the spec's `end_conversation`; `lookup_contact` instead of `lookup_customer`. | Matches the pack test vocabulary used since phase 1. |
| 2026-12-11 | 3 | The agent fills tenant, urgency, hold tokens, caller id, conversation id and idempotency keys itself; the model only picks a `window_start` from what was offered. | Prompt-injection resistant tool layer (spec 8.6). |
| 2026-12-11 | 3 | On text channels `transfer_to_oncall` pages on-call through an urgent callback (no live leg). | Spec has live transfer only for voice. |
| 2026-12-11 | 3 | Trade-specific safety advice and forbidden-advice regexes live in the pack (`safety_advice`, `forbidden_advice_patterns`). | No trade logic in code. |
| 2026-12-11 | 3 | The offline fake LLM is rule-based and reads only the prompt/messages/tools; it quotes a dollar price when asked so the price guardrail is exercised in CI. | Spec 18.3 (a); meaningful tests without keys. |
| 2026-12-11 | 3 | `LLM_FALLBACK_MODEL` default stays `gpt-4.1-mini` (non-reasoning, fast). Re-check when the OpenAI key is added. | Fallback must be fast; reasoning models add latency. |
| 2026-12-11 | 4 | Numbers bind agents with `inbound_agents: [{agent_id, weight: 1}]` (docs), not the spec's `inbound_agent_id`. | Retell docs (create/update-phone-number). |
| 2026-12-11 | 4 | One multilingual Custom LLM agent per tenant (`language` list, e.g. en-US + es-ES) instead of one agent per language. | Docs allow a language array; callers switch language mid-call. |
| 2026-12-11 | 4 | The WebSocket serves only calls we registered (signed inbound webhook or our web-call endpoint); anything else gets a fixed line and `end_call`. | The WS URL is public and Retell can't sign it. |
| 2026-12-11 | 4 | Tenant lookup by dialled number uses one extra permissive SELECT policy (`number_lookup`, keyed on `app.lookup_e164`) instead of a BYPASSRLS role. | Keeps admin_user out of request paths. |
| 2026-12-11 | 4 | A turn the caller talks over finishes (its tool calls are recorded) but its remaining chunks are dropped; only the newest response_id is answered. A transfer decided in a stale turn is sent on the next response. | Never half-run a booking; never lose an emergency transfer. |
| 2026-12-11 | 4 | Transfer is cold (`transfer_number`). Any `response_required` after a transfer = that target didn't answer → next ring target, then urgent callback. Retell docs don't say whether a failed cold transfer returns the caller, so `call_ended` with no bridged transfer also creates the urgent callback + `transfer.failed`. | Docs silent; never leave an emergency without an owner alert. |
| 2026-12-11 | 4 | Fallback agent: Retell LLM via `create-retell-llm`, referenced as `response_engine {type: "retell-llm", llm_id}`; LLM updates use `PATCH /update-retell-llm/{id}`. Both shapes inferred from the API naming, to confirm on first real run. | Docs pages didn't show them explicitly. |
| 2026-12-11 | 4 | Reconciliation uses `POST /v3/list-calls` (range filter on start_timestamp, pagination_key) and `GET /v1/get-call/{id}` for transcripts. | Docs: v3 list omits transcripts. |
| 2026-12-11 | 5 | Summary facts (outcome, job, window, address, phone) are written by code; the model only writes the narrative. | A summary must never invent an appointment. |
| 2026-12-11 | 5 | `call.analyzed` re-runs the summarizer only when no summary exists. | One model call per call (usage). |
| 2026-12-11 | 5 | Customer texts go out only from a tenant number with `a2p_status=approved`; otherwise email, otherwise skipped (logged). | A2P rules; never text from an unregistered number. |
| 2026-12-11 | 5 | Retell SMS = `create-sms-chat` with an SMS agent whose first message is `{{message}}` (`RETELL_SMS_NOTIFY_AGENT_ID`). | Retell has no plain "send SMS" endpoint. |
| 2026-12-11 | 5 | Idempotency row is written after the handler succeeds; handlers also dedupe each send by key. | Crash mid-handler re-runs it without double-texting. |
| 2026-12-11 | 6 | Permissions come from our `users.role`; Clerk's `o.rol` is informational. Unknown Clerk users get 403 (synced/invited in phase 7 onboarding). | One source of truth for roles, enforced server-side. |
| 2026-12-11 | 6 | Org -> tenant uses an `org_lookup` SELECT policy keyed on `app.lookup_clerk_org`, not a BYPASSRLS role. | Same pattern as the dialled-number lookup. |
| 2026-12-11 | 6 | The browser talks to the API through a same-origin Next route (`/v1/*` proxy, `API_INTERNAL_URL` read at request time). | No CORS, cookies and SSE work, one image for every environment. |
| 2026-12-11 | 6 | SSE polls the tenant's outbox through RLS every 1.5 s instead of Redis pub/sub. | Tenant isolation for free; enough for v1 dashboards. Revisit at scale. |
| 2026-12-11 | 6 | Recording links: S3 presigned (prod) or an API-signed 5-minute link (`RECORDING_URLS=proxy`, local/CI). Keys live under `tenants/{id}/`. | Spec 17 signed URLs; localstack isn't reachable from the browser. |
| 2026-12-11 | 6 | `?access_token=` is accepted only on `/v1/events/stream`. | EventSource can't send headers; nowhere else. |
| 2026-12-11 | 7 | Stripe over plain HTTPS (form-encoded), no SDK; webhook signature checked on the raw body, any `v1` entry may match, extra entries ignored, 5-minute tolerance. | Docs; small surface, easy to fake. |
| 2026-12-11 | 7 | Webhooks find the tenant by Stripe customer id through a `stripe_lookup` RLS policy (migration 0006); we create the customer before Checkout, so every event has it. | Same narrow-lookup pattern as numbers and Clerk orgs. |
| 2026-12-11 | 7 | Usage: all call minutes per UTC day as one meter event (`identifier` = tenant + day); included minutes are a free first tier of the metered price in Stripe. | Re-runs are no-ops; pricing stays in Stripe. |
| 2026-12-11 | 7 | Buying a real Retell number needs `RETELL_BUY_NUMBERS=true` and a plan in good standing (trialing/active). | Numbers cost money; never bought by accident. |
| 2026-12-11 | 7 | A2P registration doesn't block go-live (calls work; texts wait for approval). Registration is started in Retell's console for now. | Spec: "A2P pending is OK". |
| 2026-12-11 | 7 | Cross-tenant sweeps (dunning, usage) read tenant ids with the admin engine, then work in each tenant's RLS session. | Same pattern as the reminder sweep. |
| 2026-12-11 | 7 | Clerk issuer + JWKS URL are derived from the publishable key (`pk_*` = base64 of the Frontend API host). | One secret pair to configure; matches Clerk docs. |
| 2026-12-11 | 7 | Wizard keeps team, hours, calendar on the existing Settings pages; the wizard covers company, plan, number + forwarding, test call, checklist. | Smaller first version; same data either way. |
| 2026-12-11 | 7 | Transactional email moves from Postmark to AWS SES (`SesEmail`, SES v2 SendEmail); Postmark stays as an option. Default when not on fakes: `ses`. | Postmark refused the account without a domain; AWS is already the platform. |
| 2026-12-11 | 7 | Billing stays on the Stripe stand-in until a Stripe account is possible (India invite-only). | Nothing else depends on real billing; the adapter is unchanged. |
| 2026-12-11 | 8 | Queues stay on Redis Streams (ElastiCache) instead of SQS. | Already built and tested; one fewer service. |
| 2026-12-11 | 8 | No NAT gateway: Fargate tasks in public subnets with public IPs, locked down by security groups; data stores in isolated subnets. | Saves ~$32/month per NAT; same isolation for data. |
| 2026-12-11 | 8 | CloudFront in front of the ALB for HTTPS/WSS on *.cloudfront.net; ALB accepts only CloudFront (prefix list + secret header). | No domain yet; Retell needs public wss/https URLs. |
| 2026-12-11 | 8 | Staging runs every worker queue plus the outbox relay in one task (`main_worker all`). | Cost; production can split later. |
| 2026-12-11 | 8 | DB roles on RDS are created by `app.cli db-bootstrap` as the master user (passwords from the three DB URLs). Whether RDS lets the master user grant BYPASSRLS (admin_user) is confirmed on the first deploy. | No superuser on RDS. |
| 2026-12-11 | 8 | Deploys use the AWS access keys from repo secrets (IAM user), state in S3 with native locking (no DynamoDB). | What Panchu set up; simplest. OIDC role later. |

## 2026-12-12: real numbers on staging, capped
Panchu approved buying one Retell number for staging. Staging now has `RETELL_BUY_NUMBERS=true` and
`RETELL_MAX_NUMBERS` (a cap on numbers in the whole Retell account, counted with `GET /v2/list-phone-numbers`),
so the public signup page can't buy more than approved. Stand-in (fake) billing may complete checkout on
staging too (`fake_checkout_allowed`), never in production.

## 2026-12-12: staff phone numbers are verified by a call before they get live transfers
Panchu asked for OTP verification of numbers a company adds. Texting needs A2P approval (not
available yet), so the code is read out on a phone call: `POST /v1/voice/verify-phone` places a Retell
outbound call (`/v2/create-phone-call`, override agent = the tenant's custom-LLM agent, the code in
call metadata), our LLM socket reads it twice and hangs up, and the owner confirms it in Settings.
Only a hash is stored; codes last 10 minutes, 5 tries, 3 calls per number per hour, 20 per company
per day. The transfer ring list only includes verified numbers. Retell numbers can only dial US
numbers (docs), so only +1 numbers can be verified for now. Add a text OTP once SMS is approved.

## 2026-12-12: phone numbers can move between companies
Panchu moved staging's one number to a new test company instead of deleting it (deleting a Retell
number can't be undone; a new one costs ~$2/month). `python -m app.cli retell-unassign-number --number X`
(run on staging with the "Staging operation" workflow) unbinds the number's agents in Retell and marks
the company's row `released`; the number stays on the Retell account, and the next signup adopts it
(`RETELL_ADOPT_UNASSIGNED_NUMBERS`). `phone_numbers.e164` is now unique only among live rows (migration
0008), so a number can move and move back. Later, to give every new signup its own new number, raise
`retell_max_numbers` in `infra/terraform/envs/staging` (each number ~$2/month): no code change.
