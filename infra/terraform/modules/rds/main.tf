# Module: rds
# RDS PostgreSQL 16, Multi-AZ, PITR, read replica for reports, KMS encryption, pg_partman.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-rds"
  tags = merge(var.tags, { Module = "rds" })
}
