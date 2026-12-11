# Module: alb
# ALB with WebSocket support (idle timeout >= 3600 s for the Retell LLM WebSocket), ACM cert, WAF.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-alb"
  tags = merge(var.tags, { Module = "alb" })
}
