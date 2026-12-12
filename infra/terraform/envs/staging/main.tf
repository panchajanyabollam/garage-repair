# Environment: staging. Everything lives in modules/stack; this file only sizes it.
provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "doordesk"
      Environment = "staging"
      ManagedBy   = "terraform"
    }
  }
}

module "stack" {
  source       = "../../modules/stack"
  environment  = "staging"
  region       = var.aws_region
  image_tag    = var.image_tag
  email_from   = var.email_from
  ses_identity = var.ses_identity
  alarm_emails = var.alarm_emails
  # low cost: one small task each, no NAT, no WAF, single-AZ data, demo companies seeded
  seed_demo          = true
  retell_buy_numbers = var.retell_buy_numbers
  retell_max_numbers = var.retell_max_numbers
  # Retell requires the first number to be bought in its dashboard (KYC); signup then takes that one.
  retell_adopt_unassigned_numbers = true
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
