# Module: secrets. Two Secrets Manager secrets per environment, read by ECS at task start:
# - "<name>/infra": written by Terraform (database URLs with generated role passwords, service-token key).
# - "<name>/external": third-party keys (Retell, Anthropic, Clerk, Stripe...). Terraform creates it with
#   placeholders and never overwrites it; the deploy workflow merges the GitHub repo secrets into it.
resource "random_password" "role" {
  for_each = toset(["migrator", "app", "admin", "service_token"])
  length   = 40
  special  = false # goes into URLs unescaped
}

locals {
  host = "${var.db_address}:${var.db_port}/doordesk"
  pw   = { for k, v in random_password.role : k => v.result }
  infra = {
    DATABASE_URL          = "postgresql+asyncpg://app_user:${local.pw.app}@${local.host}"
    DATABASE_ADMIN_URL    = "postgresql+asyncpg://admin_user:${local.pw.admin}@${local.host}"
    DATABASE_MIGRATOR_URL = "postgresql+asyncpg://migrator:${local.pw.migrator}@${local.host}"
    DATABASE_MASTER_URL   = "postgresql+asyncpg://${var.db_master_username}:${var.db_master_password}@${local.host}"
    SERVICE_TOKEN_SECRET  = local.pw.service_token
  }
}

resource "aws_secretsmanager_secret" "infra" {
  name                    = "${var.name}/infra"
  recovery_window_in_days = var.recovery_window_days
}

resource "aws_secretsmanager_secret_version" "infra" {
  secret_id     = aws_secretsmanager_secret.infra.id
  secret_string = jsonencode(local.infra)
}

resource "aws_secretsmanager_secret" "external" {
  name                    = "${var.name}/external"
  recovery_window_in_days = var.recovery_window_days
}

resource "aws_secretsmanager_secret_version" "external" {
  secret_id     = aws_secretsmanager_secret.external.id
  secret_string = jsonencode({ for k in var.external_keys : k => "" })
  lifecycle {
    ignore_changes = [secret_string]
  }
}
