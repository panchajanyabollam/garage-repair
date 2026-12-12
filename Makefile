# DoorDesk developer commands. Run `make help`.
SHELL := /bin/bash
COMPOSE := docker compose
API_URL ?= http://localhost:8000
WEB_URL ?= http://localhost:3000

.PHONY: help setup up down logs ps smoke migrate seed test test-backend test-frontend test-integration lint typecheck fmt \
        tf-fmt tf-validate openapi tunnel clean

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-18s %s\n",$$1,$$2}'

setup: ## install backend (uv) and frontend (pnpm) deps; create .env
	@test -f .env || cp .env.example .env
	cd backend && uv sync
	cd frontend && pnpm install

up: ## build and start the whole local stack, wait until healthy
	@test -f .env || cp .env.example .env
	$(COMPOSE) up -d --build --wait --wait-timeout 300
	@$(MAKE) --no-print-directory smoke

down: ## stop the stack (keeps the database volume)
	$(COMPOSE) down

logs: ## follow logs
	$(COMPOSE) logs -f --tail=100

ps: ## show service status
	$(COMPOSE) ps

smoke: ## check health endpoints of the running stack
	@set -e; \
	curl -fsS $(API_URL)/healthz && echo; \
	curl -fsS $(API_URL)/readyz && echo; \
	curl -fsS $(WEB_URL)/api/health && echo; \
	$(COMPOSE) exec -T worker python -m app.workers.healthcheck 30 && echo "worker: ok"; \
	echo "smoke: all services healthy"

test: test-backend test-frontend ## unit tests, backend + frontend (no services needed)

test-backend:
	cd backend && uv run pytest --cov=app --cov-report=term-missing:skip-covered

test-frontend:
	cd frontend && pnpm -r test

test-integration: ## backend tests against real Postgres/Redis, incl. tenant isolation (run `make up` first)
	cd backend && DOORDESK_INTEGRATION=1 \
	  DATABASE_URL=postgresql+asyncpg://app_user:app_user@localhost:5432/doordesk \
	  DATABASE_ADMIN_URL=postgresql+asyncpg://admin_user:admin_user@localhost:5432/doordesk \
	  DATABASE_MIGRATOR_URL=postgresql+asyncpg://migrator:migrator@localhost:5432/doordesk \
	  REDIS_URL=redis://localhost:6379/0 uv run pytest tests/integration tests/conversations -q

lint: ## ruff + eslint
	cd backend && uv run ruff check . && uv run ruff format --check .
	cd frontend && pnpm -r lint

typecheck: ## mypy + tsc
	cd backend && uv run mypy app
	cd frontend && pnpm -r typecheck

fmt: ## auto-format
	cd backend && uv run ruff check --fix . && uv run ruff format .

tf-fmt:
	terraform -chdir=infra/terraform fmt -recursive

tf-validate: ## terraform fmt check + validate every env (no backend, no AWS calls)
	terraform -chdir=infra/terraform fmt -check -recursive
	@for env in staging production; do \
	  terraform -chdir=infra/terraform/envs/$$env init -backend=false -input=false >/dev/null && \
	  terraform -chdir=infra/terraform/envs/$$env validate || exit 1; \
	done

openapi: ## write docs/openapi.json from the app and regenerate the TS client
	cd backend && uv run python -c "import json; from app.main_api import create_app; print(json.dumps(create_app(health_checks={}).openapi(), indent=2))" > ../docs/openapi.json
	cd frontend && pnpm --filter @doordesk/api-client generate

chat: ## talk to the agent in the terminal (TENANT=acme|solo, FAKE=1 for the offline model)
	cd backend && uv run python -m app.cli chat --tenant $(or $(TENANT),acme) $(if $(FAKE),--fake,)

tunnel: ## expose the local API for real Retell webhooks + LLM WebSocket (phase 4)
	@command -v cloudflared >/dev/null || { echo "install cloudflared first"; exit 1; }
	@echo "When the tunnel prints https://<name>.trycloudflare.com, set in .env and restart the API:"
	@echo "  RETELL_LLM_WS_URL=wss://<name>.trycloudflare.com/v1/voice/retell/llm"
	@echo "  RETELL_EVENTS_URL=https://<name>.trycloudflare.com/v1/voice/retell/events"
	@echo "  RETELL_INBOUND_URL=https://<name>.trycloudflare.com/v1/voice/retell/inbound"
	@echo "then: uv run python -m app.cli retell-provision --tenant acme --area-code 312  (USE_FAKES=false)"
	cloudflared tunnel --url $(API_URL)

migrate: ## apply migrations to the running local database
	$(COMPOSE) run --rm migrate alembic upgrade head

seed: ## (re)load demo tenants: Acme Garage Doors (team), Solo Sam's Doors (solo)
	$(COMPOSE) run --rm migrate python -m app.core.seed

demo-data: ## add a finished demo call (with recording) and today's job to Acme
	$(COMPOSE) exec -T api python -m app.cli demo-data --tenant acme

e2e: ## Playwright browser tests against the running stack (phase 6 acceptance)
	demo="$$($(COMPOSE) exec -T api python -m app.cli demo-data --tenant acme)" && echo "demo: $$demo" && \
	  cd frontend/apps/web && E2E_DEMO="$$demo" pnpm exec playwright test

clean: ## stop the stack and delete local volumes
	$(COMPOSE) down -v
