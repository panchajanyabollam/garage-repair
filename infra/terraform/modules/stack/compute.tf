# --- images, cluster, roles ---------------------------------------------------------------------------

resource "aws_ecr_repository" "this" {
  for_each             = toset(["api", "worker", "web"])
  name                 = "${local.name}-${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = !var.protect_data
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "this" {
  for_each   = aws_ecr_repository.this
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 30 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 30 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_ecs_cluster" "this" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = var.container_insights ? "enabled" : "disabled"
  }
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${local.name}-ecs-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = [module.secrets.infra_arn, module.secrets.external_arn]
    }]
  })
}

resource "aws_iam_role" "task" {
  name               = "${local.name}-ecs-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "Recordings"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
        Resource = [module.s3.arn, "${module.s3.arn}/*"]
      },
      {
        Sid      = "Email"
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = "*"
      },
      {
        Sid      = "StaffSms"
        Effect   = "Allow"
        Action   = ["sms-voice:SendTextMessage"]
        Resource = "*"
      },
      {
        Sid      = "ExecIntoTasks"
        Effect   = "Allow"
        Action   = ["ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel", "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel"]
        Resource = "*"
      },
    ]
  })
}

# --- configuration shared by every container -----------------------------------------------------------

locals {
  image = { for k, r in aws_ecr_repository.this : k => "${r.repository_url}:${var.image_tag}" }
  env = merge({
    ENV                             = var.environment
    LOG_JSON                        = "true"
    USE_FAKES                       = "false"
    PUBLIC_API_URL                  = local.url
    PUBLIC_WEB_URL                  = local.url
    CORE_API_URL                    = "http://127.0.0.1:8000" # the agent runs inside the api task
    RETELL_LLM_WS_URL               = "wss://${local.domain}/v1/voice/retell/llm"
    RETELL_EVENTS_URL               = "${local.url}/v1/voice/retell/events"
    RETELL_INBOUND_URL              = "${local.url}/v1/voice/retell/inbound"
    RETELL_SMS_EVENTS_URL           = "${local.url}/v1/sms/retell/events"
    REDIS_URL                       = module.redis.url
    QUEUE_BACKEND                   = "redis"
    AWS_REGION                      = var.region
    S3_BUCKET                       = module.s3.bucket
    BLOB_BACKEND                    = "s3"
    RECORDING_URLS                  = "s3"
    EMAIL_BACKEND                   = "ses"
    EMAIL_FROM                      = var.email_from
    BILLING_BACKEND                 = var.billing_backend
    LLM_PROVIDER                    = "anthropic"
    LLM_FALLBACK_PROVIDER           = var.llm_fallback_provider
    AUTH_DEV_LOGIN                  = "false"
    CLERK_AUTHORIZED_PARTIES        = jsonencode([local.url])
    RETELL_BUY_NUMBERS              = tostring(var.retell_buy_numbers)
    RETELL_MAX_NUMBERS              = tostring(var.retell_max_numbers)
    RETELL_ADOPT_UNASSIGNED_NUMBERS = tostring(var.retell_adopt_unassigned_numbers)
    STAFF_SMS_PROVIDER              = var.staff_sms_provider
    GIT_SHA                         = var.image_tag
  }, var.extra_env)
  secrets = merge(
    { for k in module.secrets.infra_keys : k => "${module.secrets.infra_arn}:${k}::" },
    { for k in var.external_secret_keys : k => "${module.secrets.external_arn}:${k}::" },
  )
  # the master URL is only for db-bootstrap (migrate task)
  app_secrets = { for k, v in local.secrets : k => v if k != "DATABASE_MASTER_URL" }
  common = {
    region             = var.region
    cluster_arn        = aws_ecs_cluster.this.arn
    subnet_ids         = module.network.public_subnet_ids
    security_group_ids = [aws_security_group.tasks.id]
    execution_role_arn = aws_iam_role.execution.arn
    task_role_arn      = aws_iam_role.task.arn
  }
}

# --- services ----------------------------------------------------------------------------------------

# The web app's /v1 proxy reaches the API inside the VPC: api.<namespace>:8000 (Cloud Map).
resource "aws_service_discovery_private_dns_namespace" "this" {
  name = "${local.name}.internal"
  vpc  = module.network.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "api_from_tasks" {
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = aws_security_group.tasks.id
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
}

module "api" {
  source             = "../ecs_service"
  name               = "${local.name}-api"
  image              = local.image["api"]
  cpu                = var.api_cpu
  memory             = var.api_memory
  port               = 8000
  target_group_arn   = module.alb.api_target_group_arn
  desired_count      = var.api_count
  discovery_name     = "api"
  discovery_ns_id    = aws_service_discovery_private_dns_namespace.this.id
  environment        = local.env
  secrets            = local.app_secrets
  enable_exec        = true
  region             = local.common.region
  cluster_arn        = local.common.cluster_arn
  subnet_ids         = local.common.subnet_ids
  security_group_ids = local.common.security_group_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = local.common.task_role_arn
}

module "web" {
  source             = "../ecs_service"
  name               = "${local.name}-web"
  image              = local.image["web"]
  cpu                = 256
  memory             = 512
  port               = 3000
  target_group_arn   = module.alb.web_target_group_arn
  desired_count      = var.web_count
  environment        = { API_INTERNAL_URL = "http://api.${aws_service_discovery_private_dns_namespace.this.name}:8000" }
  secrets            = { CLERK_SECRET_KEY = "${module.secrets.external_arn}:CLERK_SECRET_KEY::" }
  region             = local.common.region
  cluster_arn        = local.common.cluster_arn
  subnet_ids         = local.common.subnet_ids
  security_group_ids = local.common.security_group_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = local.common.task_role_arn
}

module "worker" {
  source             = "../ecs_service"
  name               = "${local.name}-worker"
  image              = local.image["worker"]
  command            = ["all"]
  cpu                = var.worker_cpu
  memory             = var.worker_memory
  desired_count      = 1
  environment        = local.env
  secrets            = local.app_secrets
  enable_exec        = true
  region             = local.common.region
  cluster_arn        = local.common.cluster_arn
  subnet_ids         = local.common.subnet_ids
  security_group_ids = local.common.security_group_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = local.common.task_role_arn
}

# One-off: create DB roles, migrate, seed plans/packs. The deploy workflow runs it before services roll.
module "migrate" {
  source         = "../ecs_service"
  name           = "${local.name}-migrate"
  image          = local.image["api"]
  create_service = false
  command = ["sh", "-c", join(" && ", [
    "python -m app.cli db-bootstrap",
    "alembic upgrade head",
    var.seed_demo ? "python -m app.core.seed" : "python -m app.core.seed --platform-only",
  ])]
  environment        = local.env
  secrets            = local.secrets
  region             = local.common.region
  cluster_arn        = local.common.cluster_arn
  subnet_ids         = local.common.subnet_ids
  security_group_ids = local.common.security_group_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = local.common.task_role_arn
  # The deploy runs this task after a targeted apply of this module, so its role policies must come with it.
  depends_on = [
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy.execution_secrets,
    aws_iam_role_policy.task,
  ]
}

# Scheduled jobs share one task definition; each schedule overrides the command.
module "jobs" {
  source             = "../ecs_service"
  name               = "${local.name}-jobs"
  image              = local.image["api"]
  create_service     = false
  command            = ["python", "-m", "app.cli", "--help"]
  environment        = local.env
  secrets            = local.app_secrets
  region             = local.common.region
  cluster_arn        = local.common.cluster_arn
  subnet_ids         = local.common.subnet_ids
  security_group_ids = local.common.security_group_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = local.common.task_role_arn
}
