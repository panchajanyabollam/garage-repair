# Environment: production. Phase 0 skeleton: modules are wired with no resources yet (phase 8 fills them in).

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

locals {
  environment = "production"
}

module "network" {
  source      = "../../modules/network"
  environment = local.environment
}

module "rds" {
  source      = "../../modules/rds"
  environment = local.environment
}

module "redis" {
  source      = "../../modules/redis"
  environment = local.environment
}

module "s3" {
  source      = "../../modules/s3"
  environment = local.environment
}

module "secrets" {
  source      = "../../modules/secrets"
  environment = local.environment
}

module "alb" {
  source      = "../../modules/alb"
  environment = local.environment
}

module "cdn" {
  source      = "../../modules/cdn"
  environment = local.environment
}

module "api" {
  source      = "../../modules/ecs_service"
  environment = local.environment
}

module "web" {
  source      = "../../modules/ecs_service"
  environment = local.environment
}

module "queues" {
  source      = "../../modules/sqs_queue"
  environment = local.environment
}
