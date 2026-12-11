# Runbook

Filled in through phase 8. Sections to complete: deploy / rollback, migrations, DLQ replay, secret
rotation, Retell outage, LLM outage, re-provision a number, offboard a tenant, incident template.

## Local stack
- Start: `make up` (waits for health, then runs `make smoke`). Stop: `make down`. Wipe data: `make clean`.
- A service unhealthy? `make ps`, then `docker compose logs <service>`.
- API ready check: `curl localhost:8000/readyz` names the failing dependency.
- Worker health: `docker compose exec worker python -m app.workers.healthcheck 30`.
