# DoorDesk

AI front office for garage door companies: answers calls 24/7 in English and Spanish through
**Retell AI**, triages emergencies, books jobs, follows up on leads, and syncs with the company's
software. Multi-tenant, self-serve SaaS.

- **Build spec:** [`BUILD_SPEC.md`](BUILD_SPEC.md) (the source of truth; built phase by phase)
- **Progress:** [`docs/PROGRESS.md`](docs/PROGRESS.md) · **Decisions:** [`docs/DECISIONS.md`](docs/DECISIONS.md)
  · **Human to-dos:** [`docs/HUMAN_TODO.md`](docs/HUMAN_TODO.md)
- **Conventions for Claude Code:** [`CLAUDE.md`](CLAUDE.md)
- The earlier open-model prototype is kept in [`prototype/`](prototype/) as reference only.

## Local setup (< 15 minutes)

Needs Docker (with Compose v2), `make`, [uv](https://docs.astral.sh/uv/), Node 22 and pnpm 10.

```bash
make setup     # .env from .env.example, backend + frontend deps
make up        # build + start postgres, redis, localstack, mailpit, migrate+seed, api, worker, outbox relay, web; waits for health
make test      # backend (pytest) + frontend (vitest) unit tests, no services needed
make test-integration   # backend tests + conversation suite against the running stack
make chat FAKE=1         # talk to the receptionist agent in the terminal (offline model)
make chat TENANT=solo    # with Claude: set LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY in .env
make lint typecheck
make down      # stop (make clean also deletes the database volume)
```

| Service | URL |
|---|---|
| API | http://localhost:8000 (`/healthz`, `/readyz`, `/docs`) |
| Web | http://localhost:3000 (`/api/health`) |
| Mailpit (captured email) | http://localhost:8025 |
| Postgres | `localhost:5432` db `doordesk`; roles `migrator`, `app_user` (RLS), `admin_user` |
| Redis | `localhost:6379` |
| LocalStack (S3, SQS) | http://localhost:4566 |

`make up` also applies migrations and seeds two demo tenants: **Acme Garage Doors** (team,
`3a3d5364-8791-51d0-8bf7-4b764661fb93`) and **Solo Sam's Doors** (solo, `164aaea5-ebf9-58b7-8053-8edccaf8daa0`).
Locally, pick a tenant with the `X-Tenant-ID` header:

```bash
curl -H "X-Tenant-ID: 3a3d5364-8791-51d0-8bf7-4b764661fb93" localhost:8000/v1/config/effective
```

Everything runs with fakes (`USE_FAKES=true`): no paid account is needed for local dev or tests.

## Layout

```
backend/    FastAPI core API, agent brain, channels, workers, integrations (Python 3.12, uv)
frontend/   Next.js web app (/app, /tech, /admin, /signup), chat widget, generated API client (pnpm)
infra/      Dockerfiles, Terraform (modules + staging/production envs)
docs/       architecture, decisions, progress, runbook, deployment, human to-dos
prototype/  earlier open-model receptionist prototype (reference only, not part of the product)
```
