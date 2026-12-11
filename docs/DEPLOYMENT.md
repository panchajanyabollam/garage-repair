# Deployment

Phase 8 fills this in. Plan (BUILD_SPEC section 19):

- Environments: **local** (Docker Compose), **staging** (own AWS account, own Retell workspace, Stripe
  test mode, auto-deploy on `main`), **production** (separate account, manual approval).
- Terraform: `infra/terraform/envs/<env>`, state in S3 with a DynamoDB lock table:
  `terraform -chdir=infra/terraform/envs/staging init -backend-config=bucket=... -backend-config=key=... -backend-config=region=... -backend-config=dynamodb_table=...`
- Pipeline: build + push images (ECR) → migrations as a one-off ECS task → deploy staging → smoke →
  manual approval → prod migrate + rolling deploy → smoke → auto rollback.
- Images: `infra/docker/{api,worker,web}.Dockerfile`; build args `GIT_SHA`, `NEXT_PUBLIC_API_URL`.
