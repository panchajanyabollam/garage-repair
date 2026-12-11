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
- [ ] AWS accounts (staging, production)
- [ ] Generate a strong `SERVICE_TOKEN_SECRET` per environment (Secrets Manager) and plan rotation; the dev default must never reach staging/prod
- [ ] Domain + DNS
- [ ] Clerk application (phase 6): enable Organizations; set `CLERK_ISSUER` (Frontend API URL), `CLERK_JWKS_URL` (or `CLERK_JWT_KEY`), `CLERK_AUTHORIZED_PARTIES`, `CLERK_SECRET_KEY`, `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`; then wire the Clerk sign-in UI
- [ ] Stripe account + products/prices (phase 7)
- [ ] Postmark server + sender domain with DKIM/SPF (phase 5): set `POSTMARK_SERVER_TOKEN`, `EMAIL_FROM`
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
