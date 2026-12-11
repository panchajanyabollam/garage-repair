# Module: network
# VPC, public/private subnets across AZs, NAT, VPC endpoints (S3, ECR, Secrets Manager, SQS).
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-network"
  tags = merge(var.tags, { Module = "network" })
}
