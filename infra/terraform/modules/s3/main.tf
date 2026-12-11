# Module: s3
# S3 bucket (recordings, exports) with per-tenant prefixes, lifecycle/retention, KMS, public access blocked.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-s3"
  tags = merge(var.tags, { Module = "s3" })
}
