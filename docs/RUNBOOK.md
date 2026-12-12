# Runbook

## Calls are not being answered by the AI
1. Callers still get the Retell fallback agent (message taking) because every number's inbound agent is
   the fallback agent; our webhook only switches healthy calls to the AI agent.
2. Check the `call-answer-failure` and `api-no-healthy-targets` alarms, then the api logs.
3. After recovery, the reconciliation job (every 15 min) stores calls our system missed and creates
   callbacks for them (`voice.reconciled_call` in the jobs logs).
Drill (staging): scale the api service to 0 (`aws ecs update-service --desired-count 0`), call the
staging number: the fallback agent answers; scale back to 1; within 15 minutes the call appears in the
dashboard with a callback.

## A deploy failed
- Migration failed: nothing changed in the running services. Read the migrate log printed by the workflow.
- Rollout failed: the circuit breaker already rolled the service back. Fix and redeploy.
- Manual rollback: re-run "Deploy" for the previous good commit (images are kept, tags are immutable).

## Restore the database (point in time)
1. `aws rds restore-db-instance-to-point-in-time --source-db-instance-identifier doordesk-<env>-db
   --target-db-instance-identifier doordesk-<env>-db-restore --restore-time <UTC time>`
2. Check the restored copy (connect from an ECS exec shell with the master URL).
3. Swap: rename the old instance, rename the restored one to `doordesk-<env>-db` (the DB URLs use the
   address, which follows the name), then `terraform apply` to re-attach settings.
Record each drill (date, restore time, duration) below.

| Date | Environment | Restored to | Duration | Notes |
|---|---|---|---|---|
