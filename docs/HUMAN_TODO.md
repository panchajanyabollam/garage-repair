# Things a human must do

From BUILD_SPEC section 21. Tick them off as they are done. The build continues against fakes meanwhile.

## Accounts and keys
- [ ] Retell accounts + API keys (staging and prod), billing for numbers and the SMS add-on (needed from phase 4).
      The key must have the webhook badge (it signs webhooks). Add as `RETELL_API_KEY` (never in chat).
- [ ] Pick Retell voices: a multilingual (EN+ES) default voice id → `RETELL_DEFAULT_VOICE_EN` / `_ES`
- [ ] Phase 4 manual checks once the key exists: `make tunnel`, `python -m app.cli retell-provision --tenant acme`,
      web call books a job, staging number books a job, safety call transfers to a test cell
- [ ] A2P 10DLC business profile / brand / campaign in Retell (customer SMS)
- [ ] Staff alert SMS: decide the provider (open decision); if AWS, an AWS toll-free number + verification
- [ ] Anthropic API key and OpenAI API key: add as GitHub repo secrets `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` so `nightly-evals.yml` measures the real-model pass rate (phase 3 acceptance: >= 90%, 100% safety); also put them in your local `.env` with `LLM_PROVIDER=anthropic` to try `make chat` with Claude
- [ ] AWS (staging): repo secrets `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (optional `AWS_REGION`, default
      us-east-1), optional `ALARM_EMAIL`; then run "Deploy staging". Confirm the SNS alarm subscription email.
- [ ] AWS production account + GitHub environment `production` with required reviewers
- [ ] Generate a strong `SERVICE_TOKEN_SECRET` per environment (Secrets Manager) and plan rotation; the dev default must never reach staging/prod
- [ ] Domain + DNS
- [x] Clerk application with Organizations; repo secrets `CLERK_PUBLISHABLE_KEY` + `CLERK_SECRET_KEY` (2026-12-11). Issuer/JWKS come from the publishable key. Staging/prod: also set `CLERK_AUTHORIZED_PARTIES` to the app origin
- [ ] Stripe account (test mode first) (phase 7). Blocked for now (Stripe is invite-only in India); billing runs on
      the stand-in until an account is possible: a product per plan with a monthly base price and a metered
      minutes price tied to a Billing Meter with event name `doordesk_minutes` (sum; first N minutes free tier);
      put the ids in `STRIPE_PRICES` ({"tier1": {"base": "price_..", "metered": "price_.."}}), `STRIPE_SECRET_KEY`,
      a webhook endpoint `/v1/webhooks/stripe` (events: checkout.session.completed, customer.subscription.*,
      invoice.paid, invoice.payment_failed) -> `STRIPE_WEBHOOK_SECRET`; turn on the Customer Portal
- [ ] Staging: `RETELL_BUY_NUMBERS=true` (lets signup buy a real number); schedule `app.cli billing-sweep` (hourly) and `app.cli report-usage` (daily)
- [ ] Email via AWS SES (replaces Postmark, 2026-12-11): verify a sender identity in SES (us-east-1), best a
      domain with DKIM once there is one, set `EMAIL_FROM` to it; request SES production access (until then SES
      only delivers to verified addresses). `EMAIL_BACKEND=ses` (default when not using fakes)
- [ ] Staff-alert SMS: decide `STAFF_SMS_PROVIDER` (aws|retell|none). AWS needs a toll-free/10DLC origination number (`AWS_SMS_ORIGINATION_NUMBER`)
- [ ] Retell SMS: A2P registration for tenant numbers, and an SMS chat agent whose first message is `{{message}}` (`RETELL_SMS_NOTIFY_AGENT_ID`)
- [ ] Spanish Retell voice (`RETELL_DEFAULT_VOICE_ES`), when Spanish is switched on
- [ ] Google Cloud project: Calendar, Places, Maps, Business Profile API access request
- [ ] Microsoft Entra app (Outlook calendar)
- [ ] Jobber developer app; Housecall Pro API access; ServiceTitan partner application
- [ ] Angi and Thumbtack partner access; Google Ads API developer token (LSA)

## Product inputs
- [ ] Product name (placeholder: DoorDesk, one config value `PRODUCT_NAME`)
- [ ] Plan prices and limits
- [ ] Default average job value per job type (revenue recovered)
- [ ] Legal copy: terms, privacy, call recording disclosure
