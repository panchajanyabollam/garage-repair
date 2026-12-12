# BUILD SPEC: AI Front Office for Garage Door Companies

> **Audience: Claude Code.** This document is the complete build specification for a production,
> multi-tenant, self-serve SaaS that answers calls and leads for garage door companies, books jobs,
> follows up, and syncs with their software. Voice runs on **Retell AI**.
> Build it phase by phase (section 20). Each phase ends with acceptance criteria that must pass
> before the next phase starts.

Version 1.0, 2026-12-11. Product name placeholder: **DoorDesk** (rename freely; keep it in one config value).

---

## 0. How to use this document

### 0.1 Ground rules for the builder
1. **Work phase by phase.** Do not start phase N+1 until every acceptance criterion of phase N passes
   in CI. At the end of each phase, update `docs/PROGRESS.md` (what was built, what passed, known gaps).
2. **The core must work end to end first.** Phases 0 to 6 deliver: a call comes in through Retell, the
   agent triages it in English or Spanish, books a job or schedules a callback or live-transfers to the
   on-call tech, the job lands in the job sheet, and the owner gets an email and SMS summary. Nothing
   in later phases may break that path. The E2E test for it (section 18.4) runs on every PR.
3. **Check vendor docs before coding any integration.** Retell, Stripe, Google, Microsoft, AWS,
   Jobber, Housecall Pro, ServiceTitan, Angi, Thumbtack, and Google LSA change their APIs. Fetch the
   current docs (Retell publishes an index at `https://docs.retellai.com/llms.txt`) and do not guess
   message shapes. Where this spec names a field and the docs disagree, the docs win; note the
   difference in `docs/DECISIONS.md`.
4. **No trade logic in code.** Everything garage-door-specific lives in the vertical pack (section 7).
   No `if solo:` branches: business shape is policy data (section 7.3).
5. **The agent never touches the database.** It acts only through typed tools that call the core API.
6. **Every external call is behind an adapter interface with a fake.** Tests and local dev run with
   fakes; no test needs a paid account.
7. **Secrets never in the repo.** `.env.example` lists every variable with a dummy value.
8. **When blocked by something only a human can do** (buy an account, accept vendor terms, get partner
   API approval, A2P 10DLC registration), build against the fake, add the item to
   `docs/HUMAN_TODO.md`, and continue.
9. Use the `claude-api` skill / current Anthropic docs when writing LLM code; use the model IDs in
   config, never hard-coded.

### 0.2 Decisions baked into this spec
These were chosen as defaults. Each is isolated behind config or an adapter so a change is local.

| # | Decision | Default | Where it is isolated |
|---|---|---|---|
| D1 | Who runs the conversation on calls | **Retell Custom LLM WebSocket → our agent** (Retell does telephony, STT, TTS, turn-taking; our agent decides what to say and calls tools) | `channels/voice/retell/` |
| D2 | Phone numbers and calls | **Retell only. No Twilio account.** Numbers are bought through Retell's Create Phone Number API; inbound, outbound, transfers and recordings all run in Retell | `integrations/telephony/retell.py` |
| D3 | LLM | **Anthropic Claude primary** (`claude-haiku-5-5` for live voice/chat turns, `claude-sonnet-5-5` for summaries, scoring, reports), **OpenAI as automatic fallback** | `agent/llm/` |
| D4 | CRMs | **Jobber + Housecall Pro full; ServiceTitan built behind a feature flag** (needs partner approval) | `integrations/crm/` |
| D5 | Calendars | **Google Calendar + Microsoft 365/Outlook + built-in scheduler** (default) | `integrations/calendar/` |
| D6 | Cloud | **AWS**: ECS Fargate, RDS Postgres, SQS, EventBridge Scheduler, ElastiCache Redis, S3, Secrets Manager, KMS; Terraform; GitHub Actions | `infra/` |
| D7 | Billing | **Stripe** subscriptions (3 tiers) + metered usage (minutes over plan) | `integrations/billing/` |
| D8 | Scope | **All three tiers fully built**, in phase order | section 20 |
| D9 | Auth | **Clerk** (orgs = tenants, roles, invites, MFA) | `apps/web` + `api/auth/` |
| D10 | Email / SMS | **Postmark** for email. **Retell SMS** for customer texting on the tenant's Retell number (two-way via a Retell chat agent, A2P 10DLC through Retell). **AWS End User Messaging SMS** for platform alerts to owners and techs (see 10.1; flagged: confirm with the person) | `integrations/messaging/` |
| D11 | Maps / geo | **Google Maps Platform** (geocoding, distance matrix, service-area check) | `integrations/geo/` |

**Open decision (deferred by the product owner):** how staff alerts (owner and on-call SMS) are sent:
AWS SMS (current default), Retell SMS after A2P approval, or app push only. Build behind
`STAFF_SMS_PROVIDER` so any choice is a config change, and list it in `docs/DECISIONS.md` as open.

Open product inputs (use placeholders; listed in `docs/HUMAN_TODO.md`): product name, plan prices,
default "average job value" per job type for revenue-recovered, legal copy (terms, privacy, recording disclosure).

---

## 1. Product summary

A garage door company signs up with its phone number and company details and is live in about
30 minutes with no developer. From then on an AI front office:

- answers every call it is given (all calls, or only missed / busy / after-hours via carrier
  forwarding), 24/7, in English and Spanish;
- triages emergencies (car trapped, person trapped, door won't close, broken spring) and live-transfers
  them to the on-call technician;
- books jobs into the company's calendar or CRM, or schedules a callback when it can't;
- replies to web-form, Google LSA, Angi and Thumbtack leads in under 60 seconds, by SMS, email and an
  AI outbound call;
- runs a website chat widget that answers questions and books jobs;
- follows up on unaccepted quotes, asks happy customers for Google reviews and routes unhappy ones to
  the owner;
- sends an instant summary of every call, and a weekly results report;
- syncs customers, jobs and quotes with Jobber, Housecall Pro or ServiceTitan.

### 1.1 Tiers (each feature is a flag in `plans.features`)

| Feature | Tier 1 "Never Miss a Call" | Tier 2 "Lead" | Tier 3 "Scale" |
|---|---|---|---|
| 24/7 voice agent, EN+ES, triage, booking, callbacks | ✓ | ✓ | ✓ |
| Live transfer to on-call tech (rota, retries, fallback) | ✓ | ✓ | ✓ |
| Instant call summary + transcript (email, SMS) | ✓ | ✓ | ✓ |
| Job sheet + dashboard + technician view | ✓ | ✓ | ✓ |
| Built-in scheduler, Google / Outlook calendar sync | ✓ | ✓ | ✓ |
| Lead response < 60 s (web form, LSA, Angi, Thumbtack) | | ✓ | ✓ |
| Website chat widget | | ✓ | ✓ |
| Two-way SMS conversations with the agent | | ✓ | ✓ |
| Quote follow-up sequences | | ✓ | ✓ |
| Review engine | | ✓ | ✓ |
| Weekly results report | ✓ (basic) | ✓ (full) | ✓ |
| CRM integrations (Jobber, HCP, ServiceTitan) | | | ✓ |
| AI call scoring + coaching | | | ✓ |
| Dispatch assistant | | | ✓ |
| Photo diagnosis | | | ✓ |
| Maintenance-membership agent + reactivation campaigns | | | ✓ |

Plan limits (placeholders): included voice minutes, numbers, users, locations. Overage billed per minute.

---

## 2. Architecture

### 2.1 Five layers

```
┌────────────────────────── 1. CHANNELS (adapters) ───────────────────────────┐
│ Voice: Retell (numbers, Custom LLM WS, webhooks, transfers)                  │
│ SMS: Retell SMS (customers) + AWS SMS (staff alerts)   Email: Postmark       │
│ Web chat: widget WS      Leads: web form, Google LSA, Angi, Thumbtack, email │
│ All normalize to an Interaction event                                        │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
┌──────────────────────────── 2. AGENT BRAIN ─────────────────────────────────┐
│ LangGraph graph, trade-neutral; reads tenant effective config + vertical pack│
│ LLM router (Claude → OpenAI fallback); typed tools → core API only           │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │ HTTP (service token, tenant-scoped)
┌──────────────────────────── 3. DOMAIN CORE ─────────────────────────────────┐
│ FastAPI, the ONLY database writer. Versioned REST /v1. Tenant scope + RLS.   │
│ Scheduling, bookings, callbacks, contacts, jobs, quotes, leads, calls...     │
│ Transactional outbox → domain events                                         │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │ outbox relay → SQS (Redis locally)
┌──────────────────────── 4. WORKERS + EVENT BUS ─────────────────────────────┐
│ summarizer, notifier, lead_responder, followup_scheduler, review_engine,     │
│ crm_sync, calendar_sync, reporter, provisioner, scorer, photo_diagnoser,     │
│ campaign_runner, usage_meter, billing_sync. Idempotent; queue + DLQ each.    │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
┌──────────────────────────── 5. INTEGRATIONS ────────────────────────────────┐
│ CRMAdapter (builtin, jobber, housecall_pro, servicetitan)                    │
│ CalendarAdapter (builtin, google, microsoft)  TelephonyAdapter (retell)       │
│ Messaging (postmark, retell_sms, aws_sms)  Billing (stripe)  Geo (maps)      │
│ ReviewPlatform (google business profile)  LeadSource adapters                │
└─────────────────────────────────────────────────────────────────────────────┘
Postgres (RLS on every tenant table) · Redis (sessions, rate limits, locks) · S3 (recordings, photos)
```

### 2.2 The Interaction event (every channel emits this)
```json
{
  "interaction_id": "uuid", "tenant_id": "uuid", "channel": "voice|sms|email|chat|lead",
  "conversation_id": "uuid", "contact": {"phone": "+1...", "email": "...", "name": "..."},
  "direction": "inbound|outbound", "content": {"type": "text|audio_transcript|form|photo", "...": "..."},
  "metadata": {"provider": "retell", "provider_ref": "call_abc", "lead_source": "angi", "...": "..."},
  "occurred_at": "ISO-8601"
}
```

### 2.3 Inbound call sequence (the core path)

```
Caller ─► company's number (carrier forwards on no-answer/busy/after-hours, or rings directly)
      ─► tenant's Retell number ─► Retell
Retell ─► POST /v1/voice/retell/inbound  (call_inbound webhook, <10 s)
          we resolve tenant by to_number; return override_agent_id (tenant's Retell agent),
          dynamic_variables {tenant_id, company_name, lang_hint}, metadata {tenant_id, conversation_id}
          if tenant inactive/unpaid → still answer with a voicemail-only agent (never drop a call)
Retell ─► WSS /v1/voice/retell/llm/{call_id}   (Custom LLM WebSocket)
          we send config {auto_reconnect, call_details}; receive call_details (metadata);
          run prepare_call() → greeting as first response; then per response_required:
          LangGraph turn → tools → streamed text chunks → content_complete
          transfer: response with transfer_number (on-call phone) after the "connecting you" line
          end: response with end_call:true
Retell ─► POST /v1/voice/retell/events  (call_started, call_ended, call_analyzed, transfer_*)
          signature verified (x-retell-signature); stored; call.completed domain event
Workers ─► summarizer → notifier (email+SMS to owner/on-call) → crm_sync / calendar_sync → usage_meter
```

---

## 3. Tech stack

| Concern | Choice |
|---|---|
| Backend language | Python 3.12, `uv` for deps |
| API | FastAPI, Pydantic v2, SQLAlchemy 2.0 (async, `asyncpg`), Alembic |
| Agent | LangGraph; Anthropic SDK + OpenAI SDK behind `LLMRouter` |
| Workers | Python, one process type per queue, `aioboto3` SQS consumer; Redis Streams locally |
| Scheduling | EventBridge Scheduler (prod) / APScheduler-backed local scheduler (dev) for delayed jobs (follow-ups, reminders, weekly reports) |
| DB | PostgreSQL 16 with RLS; `pg_partman` for time partitioning of `interactions`, `usage_costs`, `audit_log` |
| Cache / locks / rate limit | Redis 7 |
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind, shadcn/ui, TanStack Query, Clerk; one app with `/app` (customer), `/tech` (technician, mobile-first PWA), `/admin` |
| Chat widget | Separate tiny bundle (`packages/widget`, Preact + WebSocket, < 40 KB gz), served from CDN |
| API client | OpenAPI → generated TS client (`openapi-typescript` + `openapi-fetch`) |
| Infra | Docker, Docker Compose (local), Terraform (AWS), GitHub Actions |
| Observability | OpenTelemetry (traces, metrics), structured JSON logs (`structlog`), CloudWatch, Sentry, Grafana dashboards optional |
| Testing | pytest, pytest-asyncio, testcontainers (Postgres, Redis), respx (HTTP fakes), Playwright (web E2E), Vitest (frontend units) |
| Lint / types | ruff, mypy (strict on `core/`, `agent/`), eslint, tsc |

---

## 4. Repository layout (monorepo)

```
doordesk/
  README.md  CLAUDE.md  .env.example  docker-compose.yml  Makefile
  docs/  ARCHITECTURE.md  DECISIONS.md  PROGRESS.md  HUMAN_TODO.md  RUNBOOK.md
         DEPLOYMENT.md  LIMITATIONS.md  TIER3_DESIGN.md  API.md (generated)
  backend/
    pyproject.toml
    app/
      main_api.py            # FastAPI app factory: core API + channel endpoints
      main_worker.py         # `python -m app.main_worker <queue>`
      settings.py            # pydantic-settings; all env vars
      core/                  # domain core (layer 3)
        db/ (session.py, rls.py, base.py)
        models/              # SQLAlchemy models, one file per aggregate
        schemas/             # Pydantic I/O models
        services/            # scheduling.py, booking.py, callbacks.py, contacts.py, leads.py,
                             # quotes.py, reviews.py, oncall.py, reports.py, tenants.py, usage.py
        api/v1/              # routers; thin, call services
        events/ (outbox.py, types.py, relay.py)
        config/ (effective.py, packs.py, policies.py)   # config merge (section 7)
        auth/ (clerk.py, service_tokens.py, permissions.py)
      agent/                 # layer 2
        graph.py  state.py  nodes/  tools.py  prompts/  llm/ (router.py, anthropic.py, openai.py)
        triage.py  language.py  guardrails.py
      channels/              # layer 1
        voice/retell/ (inbound_webhook.py, llm_ws.py, events_webhook.py, agent_provisioner.py, protocol.py)
        sms/retell_sms.py  email/postmark_inbound.py  chat/ws_gateway.py
        leads/ (webform.py, google_lsa.py, angi.py, thumbtack.py, email_parser.py)
      workers/               # layer 4, one module per worker
      integrations/          # layer 5
        crm/ (base.py, builtin.py, jobber.py, housecall_pro.py, servicetitan.py, registry.py)
        calendar/ (base.py, builtin.py, google.py, microsoft.py)
        telephony/ (base.py, retell.py)
        messaging/ (postmark.py, retell_sms.py, aws_sms.py)
        billing/stripe.py  geo/google_maps.py  reviews/google_business.py
        fakes/               # in-memory fake for EVERY adapter
    migrations/              # Alembic
    packs/garage_doors/v1.yaml
    tests/ unit/ integration/ conversations/ e2e/
  frontend/
    apps/web/                # Next.js (customer /app, technician /tech, admin /admin, onboarding /signup)
    packages/widget/         # chat widget
    packages/api-client/     # generated
  infra/
    terraform/ modules/ (network, ecs_service, rds, sqs_queue, redis, s3, secrets, alb, cdn)
               envs/ staging/ production/
    docker/ (api.Dockerfile, worker.Dockerfile, web.Dockerfile)
  .github/workflows/ ci.yml  deploy-staging.yml  deploy-prod.yml  nightly-evals.yml
  scripts/ seed_demo.py  make_test_call.py  replay_dlq.py  load_test/
```

Reuse from the existing prototype (`/mnt/project-files/prototype/`): `packs/garage_doors.yaml` (move to
`packs/garage_doors/v1.yaml` and extend), the slot-window scheduling logic in `core/api.py`, the tool
specs in `agent/tools.py`, the outcome-ranking rule, `<think>` stripping, keyword triage net, and the
scripted test conversations. The Pipecat/Whisper/Kokoro voice code and all Twilio code are **not** used.

---

## 5. Data model

All tenant tables have `tenant_id uuid not null`, `created_at`, `updated_at`, and RLS. Primary keys are
UUIDv7. Money is integer cents. Times are `timestamptz` UTC; tenant timezone is used only for display and
business-hours logic. Soft delete via `deleted_at` where noted.

### 5.1 Platform (no RLS, admin role only)
- `plans` (id, code `tier1|tier2|tier3`, name, stripe_price_ids jsonb, included_minutes, features jsonb, limits jsonb)
- `vertical_packs` (id, key, version, definition jsonb, status `draft|published|retired`, published_at)
- `platform_admins` (user_id, role)
- `feature_flags` (key, default, tenant_overrides jsonb)

### 5.2 Tenant and people
- `tenants` (id, name, legal_name, slug, status `onboarding|live|paused|suspended|offboarded`, timezone,
  locale_default, languages text[], vertical_pack_id, pack_version, plan_id, stripe_customer_id,
  stripe_subscription_id, clerk_org_id, business_shape `solo|team`, address, service_area jsonb
  (zips, radius_km, polygon), live_at)
- `tenant_settings` (tenant_id PK, version int, settings jsonb, policies jsonb) + `tenant_settings_history`
- `business_hours` (tenant_id, weekday, open_time, close_time) + `holidays` (tenant_id, date, label)
- `users` (id, tenant_id, clerk_user_id, name, email, phone, role `owner|office|technician`, locale, notify_prefs jsonb)
- `technicians` (id, tenant_id, user_id nullable, name, phone, skills text[], home_base geo, active, color)
- `oncall_schedules` (id, tenant_id, technician_id, starts_at, ends_at, priority) and
  `oncall_overrides` (manual "I'm on call now" toggles)

### 5.3 Telephony and voice
- `phone_numbers` (id, tenant_id, e164, provider `retell`, retell_number_id, inbound_agent_id, fallback_agent_id,
  purpose `main|tracking|sms`, forwarding_mode `all|no_answer_busy|after_hours`, status, a2p_status)
- `retell_agents` (id, tenant_id, language `en|es|multi`, retell_agent_id, voice_id, config_version, last_synced_at)
- `calls` (id, tenant_id, conversation_id, contact_id, provider_call_id unique, direction, from_e164,
  to_e164, started_at, ended_at, duration_s, disconnect_reason, language, triage_level, outcome
  `booked|callback|transferred|transfer_failed|info|voicemail|spam|abandoned`, summary, transcript jsonb,
  recording_s3_key, sentiment, config_version, latency_p50_ms, latency_p95_ms, cost_cents, flags jsonb)
- `transfers` (id, tenant_id, call_id, technician_id, target_e164, attempt, status `ringing|bridged|no_answer|failed`, started_at, ended_at)
- `voicemails` (id, tenant_id, call_id, recording_s3_key, transcript)

### 5.4 Customers, conversations, work
- `contacts` (id, tenant_id, name, phones text[], emails text[], addresses jsonb, language, tags,
  sms_opt_in bool, sms_opt_out_at, marketing_opt_in, source, lifetime_value_cents)
- `conversations` (id, tenant_id, contact_id, channel, status `open|closed`, started_at, last_activity_at, assigned_user_id)
- `interactions` (id, tenant_id, conversation_id, channel, direction, content jsonb, provider_ref, occurred_at) — partitioned monthly
- `jobs` (id, tenant_id, contact_id, job_type code, attributes jsonb (validated by pack intake schema),
  urgency `safety|urgent|routine`, status `new|scheduled|dispatched|in_progress|completed|cancelled|no_show`,
  address jsonb, geo, window_start, window_end, technician_id, source_conversation_id, source `call|chat|sms|lead|manual|crm`,
  estimated_value_cents, invoiced_value_cents, notes, completed_at)
- `callbacks` (id, tenant_id, contact_id, conversation_id, reason, urgency, preferred_time_text, due_at,
  status `open|done|cancelled`, assigned_user_id, completed_at)
- `quotes` (id, tenant_id, contact_id, job_id, items jsonb, total_cents, status `draft|sent|viewed|accepted|declined|expired`, sent_at, accepted_at, followup_sequence_id)
- `followup_sequences` / `followup_steps` (scheduled outbound touches with channel, template, send_at, status)
- `leads` (id, tenant_id, source `webform|google_lsa|angi|thumbtack|email|chat|other`, external_id,
  raw_payload jsonb, contact_id, received_at, first_response_at, first_response_channel, status
  `new|contacted|booked|lost|spam`, job_id)
- `reviews_requests` (id, tenant_id, job_id, contact_id, sent_at, rating int, feedback text, routed_to `google|owner`, clicked_at)
- `reviews` (id, tenant_id, platform, external_id, rating, text, author, posted_at, reply_text, replied_at)
- `attachments` (id, tenant_id, owner_type, owner_id, s3_key, mime, source)
- `photo_diagnoses` (id, tenant_id, attachment_id, job_id, findings jsonb, suggested_parts jsonb, confidence, model)
- `memberships` (id, tenant_id, contact_id, plan_name, price_cents, interval, status, next_visit_due)
- `campaigns` / `campaign_targets` (outbound reactivation / membership; consent and calling-hour checks)
- `call_scores` (id, tenant_id, call_id, scorer `ai`, rubric_version, scores jsonb, coaching jsonb)

### 5.5 Integrations and plumbing
- `crm_connections` / `calendar_connections` (id, tenant_id, provider, status `connected|unhealthy|revoked`,
  credentials_encrypted bytea (KMS envelope), scopes, cursor jsonb, last_sync_at, last_error)
- `external_refs` (tenant_id, entity_type, entity_id, provider, external_id, unique(provider, external_id, tenant_id))
- `outbox_events` (id, tenant_id, type, payload jsonb, created_at, published_at, attempts)
- `processed_messages` (consumer, message_id, processed_at) — idempotency
- `webhook_receipts` (id, provider, idempotency_key unique, received_at, status)
- `usage_costs` (id, tenant_id, call_id/conversation_id, component `telephony|retell|llm|sms|email|maps|vision`,
  quantity, unit, cost_micros, latency_ms, meta) — partitioned monthly
- `notifications` (id, tenant_id, channel, to, template, status, provider_ref, error)
- `audit_log` (id, tenant_id nullable, actor, action, target, diff jsonb, ip, at) — partitioned
- `weekly_reports` (id, tenant_id, week_start, metrics jsonb, html_s3_key, sent_at)

### 5.6 Row-Level Security
- Every request resolves a tenant first (Clerk org → tenant; dialled number; widget key; webhook path;
  service token claim) and runs inside a transaction with `SET LOCAL app.tenant_id = '<uuid>'`.
- Policy on every tenant table: `USING (tenant_id = current_setting('app.tenant_id')::uuid)` and same
  `WITH CHECK`. `FORCE ROW LEVEL SECURITY`.
- App connects as `app_user` (no `BYPASSRLS`). Migrations use `migrator`. Admin console uses
  `admin_user` via a separate engine and every admin read/write goes to `audit_log`.
- Indexes lead with `tenant_id`. A test enumerates all tables with a `tenant_id` column and fails if
  any lacks RLS + both policies.

---

## 6. Core API (v1)

REST, JSON, OpenAPI published at `/v1/openapi.json`. Auth: Clerk JWT (dashboard), service tokens
(agent, workers; tenant-scoped, short-lived, signed), HMAC/signatures (webhooks), widget public key +
origin check (chat). Rate-limited per tenant and per IP (Redis). All mutating endpoints accept
`Idempotency-Key`.

Resource groups (each with list/get/create/update where it makes sense; cursor pagination):
`/tenants/me`, `/settings`, `/business-hours`, `/users`, `/technicians`, `/oncall` (schedule, current,
toggle), `/phone-numbers`, `/contacts`, `/conversations` (+ `/interactions`), `/calls` (+ recording
signed URL, transcript), `/jobs`, `/availability` (query), `/bookings` (create = job+window),
`/callbacks`, `/quotes`, `/leads`, `/reviews`, `/reports` (weekly, metrics), `/integrations/crm`,
`/integrations/calendar`, `/billing` (portal link, usage), `/widget` (config, key rotate),
`/admin/*` (tenants, impersonate, DLQ, flags, cost), and channel endpoints under `/v1/voice`, `/v1/sms`,
`/v1/email`, `/v1/chat`, `/v1/leads`, `/v1/webhooks/{provider}`.

Agent tool endpoints (service token only) are the same services, exposed under `/v1/agent/*` with
compact responses designed for LLM consumption.

### 6.1 Scheduling rules (owned by `services/scheduling.py`)
- Availability source per tenant: `builtin` (slot windows × crew capacity, from the prototype),
  `google` / `microsoft` (free/busy on chosen calendars, then same window grid), or `crm` (adapter's
  `get_availability`). Fallback to builtin if the external source errors; mark the booking `needs_confirmation`.
- Respect: business hours, holidays, lead time (default 1 h), service area (geo check; out-of-area →
  agent offers callback or refers), job-type duration from pack, travel buffer (solo shape), max jobs per window.
- Booking holds: `check_availability` returns windows with a 5-minute Redis hold token;
  `create_booking` must present it. Prevents double-booking across concurrent calls. DB unique/exclusion
  constraint is the final guard.
- Urgency: `safety` → no booking, transfer; `urgent` → earliest same/next-day window in hours,
  after hours → transfer per policy; `routine` → normal.

---

## 7. Configuration: effective config, vertical packs, business shape

### 7.1 Effective config
`platform defaults → vertical pack (pinned version) → business-shape preset → tenant overrides`,
deep-merged, validated by a Pydantic model `EffectiveConfig`, versioned (hash), cached in Redis, busted on
change. Every call/conversation records `config_version`.

### 7.2 Vertical pack (garage doors v1)
Start from the prototype YAML and extend it to this schema (`core/config/packs.py`):
- `job_types[]`: code, label (en/es), default_duration_min, typical_value_cents, skills_required[], crm_mappings{provider: external job type}
- `triage[]`: level, reason, keyword lists en/es (keyword net), plus `llm_criteria` text
- `intake`: JSON schema of required and helpful fields per job type (door state, single/double, opener brand, photo wanted)
- `persona`, `greeting` (en/es), `trade_rules[]`, `faq[]` (Q/A for chat and calls: diagnostic fee, warranties, brands serviced — tenant-overridable)
- `catalog[]` (optional price ranges the tenant may enable the agent to quote)
- `followup_templates`, `review_templates`, `report_labels` (en/es)
- `service_location`: `at_customer`
- `test_conversations[]` (the prototype's 3 plus at least 15 more: see 18.3)

New trade = new pack file + its conversation tests pass. No code change.

### 7.3 Business shape policies (typed, with strategies)
```yaml
transfer_policy: {ring_sequence: [oncall, owner], ring_timeout_s: 20, retries: 1,
                  fallback: urgent_sms|urgent_callback|voicemail, whisper_message: true}
answer_policy: {mode: all|no_answer_busy|after_hours, languages: [en, es]}
booking_policy: {allow_booking: true, require_confirmation: false, quote_prices: false, max_days_ahead: 14}
notify_policy: {call_summary: [email, sms], urgent: [sms, push], recipients: [owner, oncall]}
calendar_policy: {source: builtin|google|microsoft|crm, travel_buffer_min: 30}
recording_policy: {record: true, disclosure: auto_by_state, retention_days: 365}
```
Presets: **solo** (ring owner, retry once, urgent SMS, one calendar with travel buffers, SMS+email
summaries, combined mobile view) and **team** (on-call rota → owner → urgent callback, per-tech calendars,
email summaries + SMS for urgent, separate office/tech views). Switching shape = changing settings.

---

## 8. Agent brain

### 8.1 Graph (LangGraph, one graph for voice, web chat, email and lead replies)
Exception: two-way SMS runs on a Retell-hosted chat agent (Retell's Custom LLM is voice-only, see 10.1).
Its prompt is generated from the same pack and tenant config and its functions call the same `/v1/agent/*`
tools, so booking rules stay identical. Conversation tests run against both.
```
load_context → detect_language → triage → route
   route: safety → announce_transfer → transfer_to_oncall → (fail) → urgent_callback
          urgent+after_hours → same as safety per transfer_policy
          info question → answer_faq → route
          booking → collect_intake → check_availability → confirm_window → create_booking
          no fit / caller prefers → schedule_callback
          spam/wrong number → polite_close
   → wrap_up (recap, confirm SMS opt-in, goodbye) → end
```
In practice the voice loop is a **tool-calling agent with the graph as state machine guardrails**: each
node sets which tools are allowed and what must be collected next; the LLM produces the wording. State
(`AgentState`): tenant config, language, triage level + reason, collected intake fields, offered windows
+ hold tokens, actions taken, transcript.

### 8.2 Tools (typed, call `/v1/agent/*`)
`lookup_customer(phone)`, `check_availability(urgency, job_type, preferred_date?, address?)`,
`create_booking(...)` (requires hold token), `reschedule_booking`, `cancel_booking`,
`schedule_callback(...)`, `transfer_to_oncall(reason, ...)`, `take_message(...)`,
`answer_faq(question)` (tenant FAQ + pack FAQ retrieval), `check_service_area(address)`,
`send_sms_confirmation(...)`, `request_photos(...)` (T3), `suggest_dispatch(...)` (T3),
`offer_membership(...)` (T3), `end_conversation(summary)`.
Tool errors return `{"error": ...}` to the model so it recovers (other window, callback) without crashing.

### 8.3 Triage
1. Keyword net from pack (EN/ES) produces a hint before each LLM turn (kept out of saved transcript).
2. LLM classifies with pack `llm_criteria`; the stricter of the two wins for `safety`.
3. Safety language: tell callers never to touch springs/cables; emergency release cord only if door is fully closed; if injury, tell them to call 911 first.

### 8.4 Language
Detect from first caller utterance (and Retell transcript language); switch prompt + Retell voice
(Spanish-capable voice; prefer one multilingual agent if Retell supports in-call language switching,
else separate EN and ES agents chosen at `call_inbound` from caller history or IVR-less detection
"para español..." in greeting). Summaries for the owner are always in the tenant's language.

### 8.5 LLM router
- Voice/chat turns: `claude-haiku-5-5` (streaming), temperature low, max tokens small; prompt caching on
  the static system prompt.
- Fallback: on timeout (first token > 1.5 s) or 5xx, retry once on OpenAI fallback model; if both fail,
  the agent says a fixed line, records a callback, and alerts.
- Offline/async (summaries, scoring, reports, photo diagnosis): `claude-sonnet-5-5` (vision for photos).
- All model IDs in settings. Log tokens, latency, cost per call to `usage_costs`.

### 8.6 Guardrails
No prices unless `booking_policy.quote_prices` and catalog present; never promise arrival times outside
booked window; never give DIY spring/cable instructions; never collect card numbers; PII redaction in
logs; prompt-injection resistant tool layer (tools validate tenant + inputs server-side).

---

## 9. Retell integration (voice channel)

### 9.1 Account model
One Retell workspace for the platform. Per tenant: one or two Retell **agents** of type Custom LLM
pointing at `wss://{API_HOST}/v1/voice/retell/llm` (Retell appends `/{call_id}`), with voice, language,
responsiveness, interruption sensitivity, ambient sound, backchannel, end-call-after-silence,
max call duration, and webhook URL `https://{API_HOST}/v1/voice/retell/events`. Agents are created and
updated by `agent_provisioner.py` through the Retell API whenever tenant voice settings change.

### 9.2 Numbers (Retell only, no Twilio account)
Provisioner buys a local number through Retell's **Create Phone Number** API (tenant's area code, fall
back to nearby codes), then updates it with:
- `inbound_agent_id` = the tenant's **fallback agent** (9.5), so a call is still answered if our servers fail;
- `inbound_webhook_url` = our `call_inbound` endpoint, which switches each call to the tenant's Custom LLM agent;
- the tenant's SMS chat agent as inbound/outbound SMS agent once SMS is approved (10.1).
Release the number through the Retell API on offboarding. Companies keep their existing business line
and forward to this number (section 13); porting their main line into Retell is a later option.

### 9.3 Endpoints to build
| Endpoint | Purpose | Rules |
|---|---|---|
| `POST /v1/voice/retell/inbound` | `call_inbound` webhook | Verify signature. Resolve tenant by `to_number`. Return `override_agent_id`, `dynamic_variables`, `metadata {tenant_id, conversation_id}`. Respond < 2 s (budget is 10 s, 3 attempts). Dedupe by `call_id`. Unknown number → platform voicemail agent. |
| `WS /v1/voice/retell/llm/{call_id}` | Custom LLM protocol | Send `config {auto_reconnect: true, call_details: true, transcript_with_tool_calls: false}`. Answer `ping_pong`. On `call_details` load tenant from metadata. Send greeting as first `response` (response_id 0). On `response_required`/`reminder_required`: run turn, stream `response` chunks with same `response_id`, end with `content_complete: true`; drop stale responses when a newer `response_id` arrives. `update_only`: refresh transcript only. Transfer: final chunk with `transfer_number`. End: `end_call: true`. Optionally `update_agent` to tune responsiveness. |
| `POST /v1/voice/retell/events` | call lifecycle webhooks | Verify `x-retell-signature` over raw body. Handle `call_started`, `call_ended`, `call_analyzed`, `transfer_started/bridged/cancelled/ended`. Return 2xx fast, process async via outbox. Idempotent. |

Keep a pure protocol module (`protocol.py`) with Pydantic models for every Retell message so the WS
handler is testable with a fake Retell client.

### 9.4 Live transfer
- Policy ring sequence → for each target: say "I'm connecting you to {tech} now", send `transfer_number`
  (E.164). Retell only transfers to numbers in a supported setup; confirm warm transfer support for
  Custom LLM agents in current docs. Preferred: **warm transfer with whisper** (tech hears a one-line
  summary first) if available; else cold transfer and SMS the summary to the tech simultaneously.
- Track via `transfer_*` webhooks. On `transfer_cancelled`/no answer: if Retell returns the caller to
  the agent, continue with next target; otherwise fallback (urgent callback + SMS/email to owner + tell
  caller when to expect a call). Never leave an emergency without an owner alert.

### 9.5 Failure handling ("no dead air")
- Our WS errors → Retell reconnect (auto_reconnect); handler must be resumable from transcript.
- LLM failure → fallback model → fixed safe line + callback record + alert.
- Every tenant gets a **fallback agent**: a Retell-hosted single-prompt agent (Retell LLM, no dependency
  on our servers) that greets with the company name, takes name, number, address and problem, tells
  emergencies the owner will be called right away, and ends. It is the number's bound inbound agent.
- Inbound webhook down or slow → Retell's own retry, then it connects the number's bound agent = the
  fallback agent. Our `call_inbound` response is what switches healthy calls to the Custom LLM agent.
- Our WebSocket unreachable mid-call or at start → if Retell offers an agent-level fallback for Custom
  LLM, point it at the fallback agent (check current docs); otherwise the handler must fail fast
  with a scripted "taking a message" turn, and the fallback number is the tenant's on-call phone.
- API fully down → calls land on the fallback agent; when we recover, a **reconciliation job** pulls
  missed calls with Retell's List Calls API (by time window) and runs them through the normal post-call
  pipeline, so the owner still gets every message. Alert on any reconciled call.

### 9.6 Outbound calls
Used by lead responder (call the lead within 60 s when the lead source allows and consent exists),
callback reminders, quote follow-up (opt-in), membership campaigns. Use Retell Create Phone Call with the
tenant agent in `outbound` mode (different prompt section). Enforce TCPA rules in core: consent, calling
hours 8am–9pm local, DNC/opt-out, frequency caps.

### 9.7 Testing without a phone
- Retell web call (`create-web-call`) wired into the dashboard as "Talk to your AI" button.
- `scripts/make_test_call.py` places a real outbound call to a test number in staging.
- `FakeRetell` for unit/integration tests: drives the WS with scripted transcripts and asserts responses.

---

## 10. Other channels

### 10.1 SMS (Retell SMS + AWS for staff alerts)
Two kinds of texts, two senders:

**Customer texts (confirmations, reminders, lead replies, two-way SMS conversations, review requests):**
Retell SMS on the tenant's Retell number. Per current Retell docs: US numbers only, needs the SMS add-on
and **A2P 10DLC registration through Retell** (business profile, brand, campaign; review takes about
2 to 3 weeks; per-number monthly fee plus per-message cost). Two-way texting runs through a Retell
**chat agent** attached to the number. Retell's Custom LLM is voice-only, so the SMS chat agent is a
Retell-hosted LLM agent whose prompt the provisioner **generates from the same vertical pack and tenant
config** and whose **custom functions call our `/v1/agent/*` tools** (same booking rules, same core).
Outbound texts use Retell's Create Outbound SMS API with the chat agent set to "AI speaks first" and
the message content passed as dynamic variables. `chat_started/chat_ended/chat_analyzed` (and
`transcript_updated`) webhooks → `/v1/sms/retell/events` → Interaction + outbox. Inbound `chat_inbound`
webhook → our endpoint to attach tenant/contact context. STOP/HELP handling: confirm what Retell does,
and always store opt-outs on the contact and check them in core before any send.
Until A2P is approved, customer SMS is "pending" in the dashboard and email is used instead.
Images texted during calls (MMS) can be received per Retell docs: feed them to photo diagnosis (T3).

**Staff alerts (urgent emergency alerts, call summaries by SMS to owner and on-call tech):** these go to
the company's own people, not customers, and must work on day one, so they use **AWS End User Messaging
SMS** from one platform toll-free number (toll-free verification, done once by the platform).
**Flag for the person:** this is the one non-Retell sender in the spec. Alternatives: send staff alerts
through Retell outbound SMS from each tenant's number once approved (simpler vendor list, but nothing
until A2P approval), or push notifications from the technician PWA only. `MessagingAdapter` hides the
choice: `STAFF_SMS_PROVIDER=aws|retell|none`.

### 10.2 Email
Postmark outbound (call summaries, reports, follow-ups) with per-tenant sender signature or platform
domain with reply-to. Postmark inbound webhook for (a) replies to follow-ups, (b) lead emails forwarded
from sources without APIs (parse with LLM extractor into a lead).

### 10.3 Web chat widget
`<script src="https://cdn.{domain}/widget.js" data-key="pk_...">`. WS to `/v1/chat/ws`; origin allowlist
per tenant; anonymous visitor id; same agent graph in chat mode (can show window buttons); hands off to
SMS if visitor leaves a phone; rate limits and bot protection (Cloudflare Turnstile on first message).
Tenant styles colors/greeting in settings. Booking from chat creates the same job.

### 10.4 Lead sources (Tier 2, < 60 s first response)
| Source | Intake | Notes |
|---|---|---|
| Website form | `POST /v1/leads/webform/{tenant_key}` + embeddable form + Zapier-style generic webhook | HMAC optional |
| Google Local Services Ads | Google Ads API LSA lead/conversation reports (poll every 60 s) + lead email parsing fallback | Requires manager account access; message replies only where API allows |
| Angi | Angi Leads webhook (partner) → `/v1/leads/angi/{tenant_key}` | Partner setup per tenant; email fallback |
| Thumbtack | Thumbtack Partner API webhooks (new lead, message) + reply via API | Partner approval required |
| Email-forwarded leads | Postmark inbound address per tenant | LLM extractor |

`lead_responder` worker: on `lead.received` → dedupe/merge contact → within 60 s send SMS (if consent
implied by the inquiry and number present) + email, optionally place AI outbound call, reply inside the
marketplace thread when API allows → record `first_response_at`. SLA metric + alert if p95 > 60 s.

---

## 11. Workers and events

Domain events (outbox): `call.started`, `call.completed`, `call.analyzed`, `transfer.failed`,
`booking.created|updated|cancelled`, `callback.created`, `lead.received`, `quote.sent|accepted|declined`,
`job.completed`, `review.feedback_received`, `contact.opted_out`, `tenant.created|live`,
`integration.unhealthy`, `usage.recorded`.

| Worker | Consumes | Does |
|---|---|---|
| summarizer | call.completed / call.analyzed | LLM summary (owner language), outcome check, sentiment, structured extraction backfill |
| notifier | callback.created, call summarized, transfer.failed, booking.created | Email + SMS + web push per notify_policy; customer SMS confirmations and reminders (24 h, 2 h) |
| lead_responder | lead.received | section 10.4 |
| followup_scheduler | quote.sent, booking.created, callback.created | builds sequences; due steps → notifier / outbound call |
| review_engine | job.completed | section 12.3 |
| crm_sync | booking.*, contact.*, quote.*, job.* | CRMAdapter outbound; inbound applies DomainChanges |
| calendar_sync | booking.* | create/update/delete calendar events; pull busy times |
| reporter | weekly schedule (Monday 7am tenant time) | weekly report email + dashboard |
| provisioner | tenant.created | onboarding steps (section 13) |
| usage_meter | call.completed etc. | costs into `usage_costs`; Stripe metered usage |
| billing_sync | Stripe webhooks | subscription status → tenant status |
| scorer (T3) | call.completed | call scoring + coaching |
| photo_diagnoser (T3) | attachment.created (image) | vision diagnosis |
| campaign_runner (T3) | schedule | membership + reactivation |

Rules: at-least-once delivery, idempotent via `processed_messages`, exponential backoff + jitter, max
attempts → DLQ + alert, replay tool in admin. Visibility timeout > max processing time.

---

## 12. Integrations

### 12.1 CRMAdapter (one adapter per CRM, core never changes)
```python
class CRMAdapter(Protocol):
    provider: str
    def authorize_url(self, tenant_id, redirect_uri, state) -> str
    async def complete_oauth(self, tenant_id, code) -> Credentials
    async def health_check(self, conn) -> Health
    async def upsert_customer(self, conn, contact) -> ExternalRef
    async def create_job(self, conn, job) -> ExternalRef
    async def update_job(self, conn, job, ref) -> None
    async def create_quote(self, conn, quote) -> ExternalRef
    async def get_availability(self, conn, query) -> list[Window]   # optional
    async def verify_webhook(self, headers, raw_body) -> bool
    async def parse_webhook(self, headers, body) -> list[DomainChange]
    async def pull_changes(self, conn, cursor) -> tuple[list[DomainChange], Cursor]
```
- `builtin` adapter = our own job sheet (no-op sync).
- **Jobber** (GraphQL API, OAuth2, webhooks): clients, properties, requests/jobs/visits, quotes; job-type mapping from pack.
- **Housecall Pro** (REST API, API key/OAuth per their current docs, webhooks): customers, jobs, estimates.
- **ServiceTitan** (REST, app registration + tenant approval): customers, locations, jobs, bookings via
  Booking API, job types/business units mapping, capacity API for availability. Behind flag `crm_servicetitan`.
- CRM is source of truth for jobs it owns; we own conversations, calls, leads. CRM outage never blocks
  the call path: booking saved locally, sync retried, dashboard shows "unhealthy, reconnect".
- Contract test suite every adapter must pass against its fake + recorded fixtures.

### 12.2 CalendarAdapter
Google Calendar (OAuth, free/busy, events, push notifications/watch channels) and Microsoft Graph
(OAuth, getSchedule, events, change notifications). Map technicians → calendars. Builtin scheduler when none.

### 12.3 Review engine
On `job.completed` (+ delay from settings): SMS/email "How did we do? 1–5". 4–5 → link to Google review
page (Place ID from onboarding via Google Places). 1–3 → private feedback form → owner alert + task, no
review link. Google Business Profile API (if access granted) to pull reviews and draft AI replies for owner
approval. Respect platform policies: do not gate or incentivize reviews in a way that violates Google
policy — the owner-first routing must still allow the customer to post publicly; make this a setting
and document it in LIMITATIONS.

### 12.4 Billing (Stripe)
Products/prices per tier from `plans`; Checkout in onboarding; Customer Portal for changes; metered
usage (minutes above included) reported daily by usage_meter; webhooks (`checkout.session.completed`,
`customer.subscription.*`, `invoice.payment_failed`) → tenant status. Dunning: 7-day grace, then
`paused` (agent still takes messages, never silently drops calls). Trial: 14 days, configurable.

### 12.5 Geo
Geocode addresses on booking; service-area check; distance matrix for dispatch and travel buffers.

---

## 13. Self-serve onboarding (target: live in ~30 min, no developer)

Owner flow (`/signup`, wizard, resumable):
1. Sign up (Clerk) → create org.
2. Company: name, business phone, address, website, timezone (auto), languages, Google Business listing (Places search).
3. Shape: solo or team; add technicians and on-call (or "it's just me").
4. Hours, service area (ZIPs or radius on a map), job types offered (from pack, toggle), diagnostic fee text, brands.
5. Calendar: built-in, or connect Google/Outlook.
6. Plan + payment (Stripe Checkout).
7. Review the AI: generated greeting and FAQ; pick voice; "Talk to your AI" web call.
8. Number: we provision a local number; show **carrier-specific call forwarding codes** (all, no-answer, busy) for their existing line (AT&T, Verizon, T-Mobile, common VoIP like RingCentral/Grasshopper/Google Voice), with a "call me to test forwarding" button.
9. Test call → mark **live**. Optional: CRM connect, widget snippet, lead source setup.

Provisioner steps (idempotent, each step recorded, retried, resumable, visible in admin):
create tenant + settings from pack template → create Retell Custom LLM agent(s) + fallback agent + SMS chat
agent → buy Retell number → bind agents + inbound webhook → start A2P 10DLC registration in Retell (SMS
add-on) → create widget key + lead
webhook URLs → send welcome email → wait for test call → `live`. Dashboard shows a go-live checklist.

---

## 14. Dashboards (one Next.js app)

**Customer (`/app`)**: Home (today: calls, bookings, emergencies, open callbacks, missed-revenue
saved), Calls (list, filters, audio player, transcript, summary, outcome, "call back" action), Job sheet
(table + calendar views, create/edit, assign tech), Callbacks (queue with due times), Leads (source,
response time, status), Quotes (status, follow-up sequence), Reviews (requests, ratings, private
feedback, Google reviews + AI reply drafts), Reports (weekly, trends), Contacts, Settings (company,
hours, service area, AI greeting/FAQ/voice, transfer + notify policies, team & roles, on-call rota,
numbers + forwarding help, integrations, widget, billing, recording/retention). Realtime updates via
SSE. EN/ES UI.

**Technician (`/tech`, mobile PWA)**: today's jobs with map links, job detail (customer, problem,
photos, AI diagnosis), status updates (en route → in progress → completed with invoice value), on-call
toggle, recent transfers with summaries, push notifications.

**Admin (`/admin`)**: tenants (status, plan, usage, health), provisioning step status + retry,
audited impersonation (read-only by default), cost and latency per tenant/call, DLQ browser + replay,
feature flags, pack versions, Retell agent sync status, global search by phone/call id.

---

## 15. Reports and metrics

Weekly report (email + page): calls answered (by hour, after-hours share), emergencies handled,
transfers (success rate), bookings, callbacks, leads + median first-response time, quotes followed up /
won, reviews requested / received / avg rating, **revenue recovered**.

Revenue recovered (default formula, configurable): sum over jobs whose source conversation was an
after-hours, missed or busy call, chat, or lead handled by the AI and that reached `completed`: use
`invoiced_value_cents` if known (from CRM or tech), else `estimated_value_cents`, else pack
`typical_value_cents` for the job type × tenant's close-rate setting. Show the method on the report.

---

## 16. Reliability, observability, cost

- Every inbound request gets `trace_id`; logs JSON with `tenant_id`, `conversation_id`, `call_id`.
- OTel spans: Retell WS turn (time from `response_required` to first chunk = **turn latency**), LLM
  first token, tool calls, DB. Target: p50 first chunk < 700 ms, p95 < 1.2 s (Retell adds STT/TTS).
- Metrics + CloudWatch alarms: call answer failures, WS errors, LLM fallback rate, transfer failure,
  lead first-response p95 > 60 s, queue age, DLQ > 0, webhook 5xx, Stripe failures, provisioning stuck > 15 min.
- Sentry for API, workers, web.
- Per-call cost: Retell (call cost from the call object, number fees, SMS), AWS SMS, LLM tokens,
  email, maps → `usage_costs`; shown per call in admin and aggregated per tenant per day.
- Retries with backoff + jitter on every outbound HTTP (tenacity), circuit breakers per provider.
- Graceful degradation table (implement all): see section 9.5 + CRM/calendar down → local booking +
  sync later; email down → SMS; SMS down → email; Redis down → DB-only path for holds (advisory locks).

## 17. Security and compliance
- Clerk auth, roles enforced server-side (owner, office, technician, platform_admin); MFA for admins.
- RLS (5.6); per-tenant S3 prefixes, signed URLs (5 min); KMS envelope encryption of integration tokens.
- Webhook signature checks: Retell (calls and chats), Stripe, Postmark, CRMs; replay protection.
- Secrets in AWS Secrets Manager, injected as env at task start; rotation runbook.
- Recording consent: disclosure line in greeting when `recording_policy.disclosure` requires (two-party
  consent states by caller/business state); retention job deletes recordings after N days.
- TCPA/SMS: consent capture, STOP handling, quiet hours, A2P 10DLC (via Retell), toll-free verification (staff alerts).
- PII: redact phone/email/address in logs; data export + delete per contact and per tenant (offboarding).
- OWASP basics, dependency scanning (Dependabot, `pip-audit`, `npm audit`), container scanning (Trivy).

## 18. Testing strategy

18.1 Unit: services, scheduling math, policy merge, triage net, protocol models, adapters vs fakes.
18.2 Integration (testcontainers Postgres/Redis): API with RLS on; **tenant isolation suite** (tenant A
token can never read/write B; raw SQL with wrong `app.tenant_id` returns zero rows); outbox → worker
flow; idempotency of every webhook.
18.3 Conversation tests (`tests/conversations/`): scripted callers run through the real graph against
(a) a scripted fake LLM on every PR and (b) the real model nightly (`nightly-evals.yml`), asserting
tools called, triage level, language, no forbidden content. Minimum set: routine booking EN/ES, car
trapped EN/ES, spring broken after hours, door won't close in hours, quote request → estimate booking,
prefers callback, out of service area, existing customer reschedule, cancel, price question, wrong
number/spam, caller angry, caller switches language mid-call, nobody on call, transfer fails, LLM
timeout, tool error recovery, FAQ (warranty/brands), chat booking, SMS booking, lead reply.
18.4 **Core E2E** (on every PR, all fakes): FakeRetell sends `call_inbound` → WS session books a job →
`call_ended` + `call_analyzed` webhooks → summarizer + notifier run → job visible via API and in
Playwright job sheet → fake email/SMS captured with summary. Second scenario: emergency → transfer →
`transfer_cancelled` → fallback callback + urgent SMS.
18.5 Staging smoke (post-deploy): real Retell web call via API with a scripted synthetic caller (or
real outbound test call), real test lead, real Stripe test-mode checkout.
18.6 Load: Locust/k6 for 200 concurrent WS sessions + webhook bursts; DB query p95 < 50 ms.
Coverage gate: 85% on `core/` and `agent/`.

## 19. Infrastructure and delivery

- Envs: **local** (Docker Compose: postgres, redis, localstack SQS/S3, api, workers, web, mailpit; fakes
  by default; `make tunnel` with ngrok/cloudflared for real Retell webhooks and the Custom LLM WebSocket), **staging** (own AWS account
  or VPC, own Retell workspace (separate API key and numbers), Stripe test mode, auto-deploy on
  `main`), **production** (separate account, manual approval).
- AWS: VPC with private subnets, ALB (WebSocket enabled, idle timeout ≥ 3600 s for Retell WS), ECS
  Fargate services `api` (autoscale on CPU + active WS), `worker-*` (autoscale on queue depth), `web`
  (or Vercel if preferred, note in DECISIONS), RDS Postgres Multi-AZ + PITR + read replica for reports,
  ElastiCache Redis, SQS + DLQs, EventBridge Scheduler, S3 (+ lifecycle), CloudFront for widget,
  Secrets Manager, KMS, WAF on ALB, Route 53, ACM.
- CI (`ci.yml`, on PR): ruff, mypy, eslint, tsc, unit, integration, conversation tests (fake LLM),
  core E2E, Playwright smoke, Alembic migration up/down check, RLS coverage test, Docker build, Trivy.
- CD: `main` → build + push images (ECR) → run migrations (one-off task) → deploy staging → smoke tests →
  manual approval → prod migrate + rolling deploy → smoke → auto rollback on failed health/smoke.
- Migrations: expand/contract only; never break the previous app version.
- Docs: README (local setup in < 15 min), DEPLOYMENT, RUNBOOK (deploy/rollback, migrations, DLQ replay,
  secret rotation, Retell/LLM outage, re-provision number, offboard tenant, incident template).

---

## 20. Build phases and acceptance criteria

Each phase: implement → tests → update `docs/PROGRESS.md` → all CI green.

### Phase 0: Foundation
Monorepo as in section 4, tooling, Docker Compose, settings, logging, Sentry hook, CI pipeline skeleton,
Terraform skeleton (modules, empty envs), `CLAUDE.md` with conventions, `.env.example`.
**Accept:** `make up` starts all services; `make test` runs and passes; CI green on a PR; health endpoints respond.

### Phase 1: Data layer, tenancy, config
All section 5 tables needed by Tier 1 (others can come with their phase), Alembic migrations, RLS +
roles, tenant context middleware, pack loader + schema, effective-config merge, business-shape presets,
seed script (demo tenant "Acme Garage Doors", team shape; plus "Solo Sam's Doors", solo shape).
**Accept:** isolation suite passes; RLS coverage test passes; effective config for both demo tenants
validates and is versioned; pack v1 (extended prototype YAML) validates.

### Phase 2: Domain core API
Services + `/v1` routers for tenants, settings, hours, users, technicians, on-call, contacts,
conversations, calls, jobs, availability + holds, bookings, callbacks; outbox + relay; service tokens.
**Accept:** scheduling tests (capacity, lead time, holidays, holds under concurrency: 20 parallel bookings for
one slot with capacity 2 → exactly 2 succeed); OpenAPI generated; idempotency keys honored.

### Phase 3: Agent brain (text)
LangGraph graph, tools, prompts EN/ES, triage net, LLM router with fallback, fake LLM, `chat` CLI
(`python -m app.cli chat --tenant acme`).
**Accept:** full conversation suite (18.3) passes with fake LLM; nightly real-model eval ≥ 90% pass;
emergency scenarios 100% transfer.

### Phase 4: Retell voice channel ★
`protocol.py`, inbound webhook, LLM WebSocket, events webhook, agent provisioner, transfer + fallback,
web-call button backend, FakeRetell, `make tunnel` dev flow, Retell number purchase + binding (scripted), fallback agent, missed-call reconciliation job.
**Accept:** FakeRetell tests cover greeting, booking, Spanish, emergency transfer, transfer failure,
end_call, stale response_id dropping, reconnect; manual: a Retell web call to the demo tenant books a
job; a real phone call to a staging number books a job and a safety call transfers to a test cell. Turn latency
p50 recorded.

### Phase 5: Post-call pipeline
summarizer, notifier (Postmark email, Retell SMS to customers, AWS SMS to staff; fakes locally), customer confirmations + reminders,
recordings to S3, usage_meter (cost per call).
**Accept:** core E2E (18.4) passes in CI; owner receives email + SMS within 60 s of call end in staging;
cost row per component exists for each call.

### Phase 6: Dashboards v1 + auth ★ CORE COMPLETE
Clerk, roles, customer dashboard (home, calls, job sheet, callbacks, contacts, settings incl. on-call and
policies, "Talk to your AI"), technician PWA, SSE updates.
**Accept:** Playwright: owner logs in, sees the test call with audio + transcript + summary, edits the
job, assigns a tech; tech sees it on `/tech` and marks it complete; office user cannot see billing;
tenant B sees nothing of A. **Deploy to staging and demo the full inbound-call loop.**

### Phase 7: Onboarding, provisioning, billing
Signup wizard, provisioner worker, Stripe plans/checkout/portal/webhooks/metered usage, forwarding
instructions, go-live checklist, plan feature gating.
**Accept:** in staging, a brand-new test company goes from signup to a live answered call in < 30 min
with no code or manual console steps (A2P pending is OK); failed provisioning step retries and resumes.

### Phase 8: Production hardening + prod environment
Full Terraform for staging + prod, CD with approval and rollback, alarms, dashboards, WAF, backups/PITR
restore drill, fallback-agent drill (API down → calls still answered and reconciled), runbook.
**Accept:** prod deploy via pipeline only; forced failure of a deploy auto-rolls back; restore drill
documented; every alarm in section 16 fires in a staging chaos test.

### Phase 9: Calendars
Google + Microsoft adapters, tech ↔ calendar mapping, free/busy availability, two-way event sync.
**Accept:** booking via call appears in Google test calendar within 30 s; busy block in Outlook removes that window from offers; token revocation marks connection unhealthy and falls back to builtin.

### Phase 10: CRM framework + Jobber + Housecall Pro + ServiceTitan
CRMAdapter, registry, OAuth flows, sync worker, inbound webhooks, pull reconciliation, contract tests.
**Accept:** Jobber sandbox: booking creates client + job/visit, Jobber-side job update reflects in our job
sheet; HCP same; ServiceTitan passes contract tests against fixtures (live only when approved); disabling
CRM does not affect calls.

### Phase 11: Tier 2 channels: leads, chat widget, SMS conversations
Lead intake endpoints + adapters, lead_responder, widget package + gateway, two-way SMS agent, A2P status UI.
**Accept:** web-form lead gets SMS + email reply with p95 < 60 s in staging; widget on a test page books
a job; SMS conversation books a job; STOP opts out.

### Phase 12: Tier 2 automation: quote follow-up, review engine, weekly report
**Accept:** a sent quote triggers the configured sequence and stops on accept; job completion triggers
review request, rating 5 → Google link, rating 2 → owner alert and no link; weekly report emails with
correct numbers against a seeded dataset (golden test).

### Phase 13: Admin console
**Accept:** platform admin sees all tenants, cost/latency per call, replays a DLQ message, impersonates
read-only with audit entries; non-admins get 403 everywhere under `/admin`.

### Phase 14: Tier 3 features
14a Call scoring + coaching (rubric in pack; scores per call; coaching tips; trends per agent/office user
for human-handled calls via recording upload or CRM call logs).
14b Dispatch assistant (`suggest_dispatch` tool + dashboard suggestions: skills, location, route time,
workload; re-optimize on cancellations).
14c Photo diagnosis (SMS/MMS + chat upload + link in confirmation SMS; vision model → findings,
suggested parts, confidence; shown to tech; never shown to customer as a price).
14d Maintenance-membership agent (offer on completed jobs, outbound reactivation campaigns with
consent/quiet-hours/frequency rules, membership records + Stripe billing for memberships optional).
Also write `docs/TIER3_DESIGN.md` showing where each plugs in.
**Accept:** each feature behind its plan flag with tests; campaign runner refuses targets without consent or outside hours.

### Phase 15: Launch readiness
Load test, security review, accessibility pass, docs complete, `LIMITATIONS.md`, demo script: new tenant
signup → live call → lead → chat → report.
**Accept:** load targets met; all docs present; demo runs on prod with a test tenant and no code changes.

---

## 21. Things a human must do (seed `docs/HUMAN_TODO.md` with these)
Retell accounts + API keys (staging and prod) with billing for numbers and SMS add-on, A2P 10DLC business
profile/brand/campaign in Retell, AWS toll-free number + verification for staff SMS, Anthropic and
OpenAI keys, AWS accounts, domain + DNS, Clerk app, Stripe account + products, Postmark server + sender
domain (DKIM/SPF), Google Cloud project (Calendar, Places, Maps, Business Profile access request),
Microsoft Entra app, Jobber developer app, Housecall Pro API access, ServiceTitan partner application,
Angi and Thumbtack partner access, Google Ads API developer token for LSA, legal copy, prices, brand name.

## 22. Environment variables (minimum, put all in `.env.example`)
```
ENV, LOG_LEVEL, PUBLIC_API_URL, PUBLIC_WEB_URL, DATABASE_URL, DATABASE_ADMIN_URL, REDIS_URL,
QUEUE_BACKEND=redis|sqs, AWS_REGION, S3_BUCKET, KMS_KEY_ID,
RETELL_API_KEY, RETELL_LLM_WS_URL, RETELL_EVENTS_URL, RETELL_INBOUND_URL, RETELL_SMS_EVENTS_URL,
RETELL_DEFAULT_VOICE_EN, RETELL_DEFAULT_VOICE_ES, STAFF_SMS_PROVIDER=aws|retell|none, AWS_SMS_ORIGINATION_NUMBER,
ANTHROPIC_API_KEY, OPENAI_API_KEY, LLM_VOICE_MODEL=claude-haiku-5-5, LLM_ASYNC_MODEL=claude-sonnet-5-5,
LLM_FALLBACK_MODEL, LLM_FIRST_TOKEN_TIMEOUT_MS=1500,
CLERK_SECRET_KEY, CLERK_PUBLISHABLE_KEY, CLERK_WEBHOOK_SECRET,
STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, POSTMARK_SERVER_TOKEN, POSTMARK_INBOUND_SECRET,
GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_MAPS_API_KEY, MS_CLIENT_ID, MS_CLIENT_SECRET,
JOBBER_CLIENT_ID, JOBBER_CLIENT_SECRET, HCP_CLIENT_ID, HCP_CLIENT_SECRET, SERVICETITAN_*,
THUMBTACK_*, ANGI_*, GOOGLE_ADS_*, SENTRY_DSN, OTEL_EXPORTER_OTLP_ENDPOINT, USE_FAKES=true|false
```

## 23. Definition of done (whole product)
- A new garage door company signs up and is live in about 30 minutes without a developer.
- Calls are answered 24/7 in EN/ES; emergencies transfer or escalate with no dropped emergency; bookings
  land in builtin/Google/Outlook/Jobber/HCP; owner gets summaries within a minute.
- Leads get a first response in under 60 s (p95); chat and SMS book jobs.
- Follow-ups, reviews, weekly reports run automatically.
- Tier 3 features work behind flags.
- Tenant isolation proven by tests; CI/CD with staging + prod; alarms, runbook, docs complete;
  per-call cost and latency visible.
