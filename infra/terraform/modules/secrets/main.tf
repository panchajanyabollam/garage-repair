# Module: secrets
# Secrets Manager entries injected into ECS tasks as env at start; rotation hooks.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-secrets"
  tags = merge(var.tags, { Module = "secrets" })
}
