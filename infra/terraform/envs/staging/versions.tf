terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0, < 7.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6"
    }
  }

  # Partial config: pass bucket/key/region/dynamodb_table via `terraform init -backend-config=...`.
  # See docs/DEPLOYMENT.md. Each environment lives in its own AWS account.
  backend "s3" {}
}
