# Module: ecs_service
# One ECS Fargate service (api, web or a worker-<queue>), task definition, autoscaling (CPU, active WS, queue depth).
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-ecs-service"
  tags = merge(var.tags, { Module = "ecs_service" })
}
