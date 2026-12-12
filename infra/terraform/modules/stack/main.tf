# Module: stack. One whole DoorDesk environment (staging or production), sized by variables.
#
#   CloudFront (HTTPS, *.cloudfront.net or a custom domain, optional WAF)
#     -> ALB (only CloudFront, secret header) -> ECS Fargate: api (/v1, WebSockets), web (everything else)
#   ECS worker (outbox relay + every queue), one-off migrate task, scheduled jobs (EventBridge Scheduler)
#   RDS Postgres 16 + ElastiCache Redis in isolated subnets; S3 recordings; Secrets Manager; SES email.
locals {
  name   = "${var.project}-${var.environment}"
  domain = coalesce(var.public_domain, module.cdn.domain_name)
  url    = "https://${local.domain}"
}

resource "random_password" "master" {
  length  = 40
  special = false
}

resource "random_password" "origin" {
  length  = 48
  special = false
}

module "network" {
  source      = "../network"
  project     = var.project
  environment = var.environment
  region      = var.region
  cidr        = var.vpc_cidr
}

# --- security groups --------------------------------------------------------------------------------

resource "aws_security_group" "tasks" {
  name        = "${local.name}-tasks"
  description = "ECS tasks: app ports from the ALB only"
  vpc_id      = module.network.vpc_id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_alb" {
  for_each                     = toset(["8000", "3000"])
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = module.alb.security_group_id
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  ip_protocol                  = "tcp"
}

resource "aws_security_group" "data" {
  name        = "${local.name}-data"
  description = "Postgres and Redis: from ECS tasks only"
  vpc_id      = module.network.vpc_id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.tasks.id]
  }
  ingress {
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = [aws_security_group.tasks.id]
  }
}

# --- data -------------------------------------------------------------------------------------------

module "rds" {
  source                = "../rds"
  name                  = local.name
  subnet_ids            = module.network.private_subnet_ids
  security_group_ids    = [aws_security_group.data.id]
  master_password       = random_password.master.result
  instance_class        = var.db_instance_class
  multi_az              = var.db_multi_az
  backup_retention_days = var.db_backup_days
  deletion_protection   = var.protect_data
  performance_insights  = var.db_performance_insights
}

module "redis" {
  source             = "../redis"
  name               = local.name
  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [aws_security_group.data.id]
  node_type          = var.redis_node_type
  replicas           = var.redis_replicas
}

data "aws_caller_identity" "this" {}

module "s3" {
  source         = "../s3"
  bucket_name    = "${local.name}-recordings-${data.aws_caller_identity.this.account_id}"
  retention_days = var.recording_retention_days
  force_destroy  = !var.protect_data
}

module "secrets" {
  source             = "../secrets"
  name               = local.name
  db_address         = module.rds.address
  db_port            = module.rds.port
  db_master_username = module.rds.master_username
  db_master_password = random_password.master.result
  external_keys      = var.external_secret_keys
}

# --- edge -------------------------------------------------------------------------------------------

module "alb" {
  source              = "../alb"
  name                = local.name
  vpc_id              = module.network.vpc_id
  subnet_ids          = module.network.public_subnet_ids
  origin_secret       = random_password.origin.result
  deletion_protection = var.protect_data
}

resource "aws_wafv2_web_acl" "this" {
  count = var.enable_waf ? 1 : 0
  name  = local.name
  scope = "CLOUDFRONT"
  default_action {
    allow {}
  }
  rule {
    name     = "aws-common"
    priority = 1
    override_action {
      none {}
    }
    statement {
      managed_rule_group_statement {
        vendor_name = "AWS"
        name        = "AWSManagedRulesCommonRuleSet"
        # Retell's WebSocket/webhook bodies and call transcripts trip the body-size rule.
        rule_action_override {
          name = "SizeRestrictions_BODY"
          action_to_use {
            count {}
          }
        }
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-common"
      sampled_requests_enabled   = true
    }
  }
  rule {
    name     = "rate-limit"
    priority = 2
    action {
      block {}
    }
    statement {
      rate_based_statement {
        limit              = var.waf_rate_limit
        aggregate_key_type = "IP"
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-rate"
      sampled_requests_enabled   = true
    }
  }
  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = local.name
    sampled_requests_enabled   = true
  }
}

module "cdn" {
  source          = "../cdn"
  name            = local.name
  alb_dns_name    = module.alb.dns_name
  origin_secret   = random_password.origin.result
  aliases         = var.public_domain == null ? [] : [var.public_domain]
  certificate_arn = var.certificate_arn
  web_acl_arn     = var.enable_waf ? aws_wafv2_web_acl.this[0].arn : null
}

# --- email ------------------------------------------------------------------------------------------

resource "aws_sesv2_email_identity" "sender" {
  count          = var.ses_identity == null || var.ses_identity == "" ? 0 : 1
  email_identity = var.ses_identity # an address (AWS emails a confirmation link) or a domain (DKIM records)
}
