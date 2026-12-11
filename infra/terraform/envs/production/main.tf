# Environment: production. Everything lives in modules/stack; this file only sizes it.
provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "doordesk"
      Environment = "production"
      ManagedBy   = "terraform"
    }
  }
}

module "stack" {
  source                  = "../../modules/stack"
  environment             = "production"
  region                  = var.aws_region
  image_tag               = var.image_tag
  email_from              = var.email_from
  ses_identity            = var.ses_identity
  alarm_emails            = var.alarm_emails
  protect_data            = true
  db_instance_class       = "db.t4g.small"
  db_multi_az             = true
  db_backup_days          = 14
  db_performance_insights = true
  redis_node_type         = "cache.t4g.small"
  redis_replicas          = 1
  api_count               = 2
  web_count               = 2
  worker_cpu              = 512
  worker_memory           = 1024
  container_insights      = true
  enable_waf              = true
  public_domain           = var.public_domain
  certificate_arn         = var.certificate_arn
  retell_buy_numbers      = true
}

output "url" {
  value = module.stack.url
}

# Separate outputs so a targeted apply (deploy workflow: ECR first, then the migrate task) can read them.
output "ecr" {
  value = module.stack.ecr_repositories
}

output "migrate" {
  value = {
    cluster              = module.stack.cluster
    task_definition      = module.stack.migrate_task_definition
    subnets              = module.stack.task_subnets
    security_group       = module.stack.task_security_group
    external_secret_name = module.stack.external_secret_name
  }
}

output "services" {
  value = module.stack.services
}
