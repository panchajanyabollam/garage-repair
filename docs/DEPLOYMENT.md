# Deployment

## Layout (one AWS account per environment; staging and production share `infra/terraform/modules/stack`)

```
Browser / Retell ──HTTPS/WSS──> CloudFront (*.cloudfront.net or your domain, WAF in production)
                                  │  adds secret X-Origin-Verify header
                                  v
                                ALB (accepts CloudFront only) ── /v1/*, /healthz ──> ECS api (FastAPI, Retell WS)
                                  └── everything else ──> ECS web (Next.js) ──Cloud Map──> api:8000
ECS worker (`all`: outbox relay + every queue)     EventBridge Scheduler -> ECS jobs task
RDS Postgres 16 + ElastiCache Redis (private subnets)   S3 recordings (KMS)   Secrets Manager   SES email
```

- No NAT gateway: tasks run in public subnets with public IPs; security groups allow app ports from the
  ALB only; the database and Redis sit in isolated subnets reachable from the tasks only.
- No domain needed: CloudFront's default certificate gives HTTPS and WSS for Retell. Set
  `public_domain` + `certificate_arn` (ACM, us-east-1) when there is one.
- Secrets: `doordesk-<env>/infra` (Terraform: DB URLs with generated passwords, service-token key) and
  `doordesk-<env>/external` (third-party keys, merged from GitHub repo secrets by the deploy workflow).
- Staging is sized to be cheap (roughly $70-90/month: ALB, db.t4g.micro, cache.t4g.micro, three small
  Fargate tasks). Production: Multi-AZ DB, Redis replica, 2x api/web, WAF, Container Insights, deletion
  protection.

## Deploying

Pipeline (`.github/workflows/deploy.yml`, called by `deploy-staging.yml` / `deploy-prod.yml`):
1. Terraform state bucket `doordesk-tfstate-<account>` (created on the first run; S3 native locking).
2. ECR repositories, then build and push `api`, `worker`, `web` tagged with the git SHA (the web image
   gets the Clerk publishable key at build time).
3. Infrastructure the migration needs, then GitHub secrets -> `external` secret.
4. One-off migrate task: `app.cli db-bootstrap` (roles from the master user) -> `alembic upgrade head` ->
   seed (staging: demo companies; production: plans and packs only). A failure stops the deploy.
5. Full `terraform apply`: services roll with the ECS deployment circuit breaker (`rollback = true`):
   a version that doesn't get healthy is replaced by the previous one, and the workflow fails because the
   running image isn't the new SHA.
6. Smoke test: `/healthz`, `/readyz`, `/login` through CloudFront.

- Staging: run "Deploy staging" by hand, or push a commit whose message starts with `[deploy-staging]`.
- Production: "Deploy production" (manual). Add required reviewers to the GitHub environment
  `production` so it waits for approval.

## Operations

- Logs: CloudWatch `/ecs/doordesk-<env>-{api,web,worker,migrate,jobs}`. Shell: `aws ecs execute-command`
  (enabled on api and worker).
- Scheduled jobs: reminders (5 min), Retell reconciliation (15 min), billing sweep (hourly), usage report
  (daily 01:15 UTC).
- Alarms -> SNS topic `doordesk-<env>-alarms` (set repo secret `ALARM_EMAIL` to get emails): call answer
  failures, voice turn errors, LLM fallback / unavailable, calls the AI missed (reconciled), urgent
  alerts with no recipient, worker and relay errors, onboarding failures, bad webhook signatures, API 5xx,
  no healthy API targets, DB CPU and storage, Redis memory.
- Backups: RDS automated backups with point-in-time restore (7 days staging, 14 production). Restore
  drill: `docs/RUNBOOK.md`.
