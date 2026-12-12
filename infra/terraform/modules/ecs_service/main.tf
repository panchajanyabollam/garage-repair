# Module: ecs_service. One Fargate task definition and (unless create_service = false, for one-off tasks
# like migrations and scheduled jobs) a service. Deployments use the circuit breaker with automatic
# rollback: a new version that doesn't become healthy is replaced by the previous one.
locals {
  env     = [for k, v in var.environment : { name = k, value = v }]
  secrets = [for k, v in var.secrets : { name = k, valueFrom = v }]
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name}"
  retention_in_days = var.log_retention_days
}

resource "aws_ecs_task_definition" "this" {
  family                   = var.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.cpu
  memory                   = var.memory
  execution_role_arn       = var.execution_role_arn
  task_role_arn            = var.task_role_arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([merge(
    {
      name        = "app"
      image       = var.image
      essential   = true
      command     = var.command
      environment = local.env
      secrets     = local.secrets
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.this.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "app"
        }
      }
      stopTimeout = 60 # let live calls and in-flight jobs finish on deploy
    },
    var.port == null ? {} : { portMappings = [{ containerPort = var.port, protocol = "tcp" }] },
  )])
}

resource "aws_service_discovery_service" "this" {
  count = var.discovery_name == null ? 0 : 1
  name  = var.discovery_name
  dns_config {
    namespace_id   = var.discovery_ns_id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 10
      type = "A"
    }
  }
  # No health_check_custom_config: AWS doesn't echo an empty one back, so it forced a replacement on every
  # deploy (which fails while tasks are registered). ECS health checks still decide which tasks get traffic.
}

resource "aws_ecs_service" "this" {
  count                             = var.create_service ? 1 : 0
  name                              = var.name
  cluster                           = var.cluster_arn
  task_definition                   = aws_ecs_task_definition.this.arn
  desired_count                     = var.desired_count
  launch_type                       = "FARGATE"
  enable_execute_command            = var.enable_exec
  health_check_grace_period_seconds = var.target_group_arn == null ? null : 60
  wait_for_steady_state             = false
  propagate_tags                    = "SERVICE"

  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = var.security_group_ids
    assign_public_ip = var.assign_public_ip
  }

  dynamic "service_registries" {
    for_each = var.discovery_name == null ? [] : [1]
    content {
      registry_arn = aws_service_discovery_service.this[0].arn
    }
  }

  dynamic "load_balancer" {
    for_each = var.target_group_arn == null ? [] : [1]
    content {
      target_group_arn = var.target_group_arn
      container_name   = "app"
      container_port   = var.port
    }
  }
}
