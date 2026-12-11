# Module: cdn
# CloudFront for the chat widget bundle (packages/widget).
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-cdn"
  tags = merge(var.tags, { Module = "cdn" })
}
