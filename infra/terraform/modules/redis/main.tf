# Module: redis
# ElastiCache Redis 7 (cache, locks, rate limits), encryption in transit and at rest.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-redis"
  tags = merge(var.tags, { Module = "redis" })
}
