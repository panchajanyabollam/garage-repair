# --- scheduled jobs (EventBridge Scheduler -> ECS RunTask) ---------------------------------------------

locals {
  schedules = {
    reminders     = { cron = "rate(5 minutes)", command = ["python", "-m", "app.cli", "send-reminders"] }
    reconcile     = { cron = "rate(15 minutes)", command = ["python", "-m", "app.cli", "retell-reconcile", "--minutes", "30"] }
    billing-sweep = { cron = "rate(1 hour)", command = ["python", "-m", "app.cli", "billing-sweep"] }
    report-usage  = { cron = "cron(15 1 * * ? *)", command = ["python", "-m", "app.cli", "report-usage"] }
  }
}

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecs:RunTask"]
        Resource = ["${replace(module.jobs.task_definition_arn, "/:\\d+$/", "")}:*"]
      },
      {
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = [aws_iam_role.execution.arn, aws_iam_role.task.arn]
      },
    ]
  })
}

resource "aws_scheduler_schedule" "jobs" {
  for_each            = var.enable_schedules ? local.schedules : {}
  name                = "${local.name}-${each.key}"
  schedule_expression = each.value.cron
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_ecs_cluster.this.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = module.jobs.task_definition_arn
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = module.network.public_subnet_ids
        security_groups  = [aws_security_group.tasks.id]
        assign_public_ip = true
      }
    }
    input = jsonencode({ containerOverrides = [{ name = "app", command = each.value.command }] })
    retry_policy {
      maximum_retry_attempts = 1
    }
  }
}

# --- alarms (BUILD_SPEC 16) -------------------------------------------------------------------------------

resource "aws_sns_topic" "alarms" {
  name = "${local.name}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(var.alarm_emails)
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.value
}

locals {
  # structured log event -> alarm. Fires on any occurrence in 5 minutes unless a threshold is given.
  log_alarms = {
    call-answer-failure   = { event = "voice.start_failed", threshold = 1, group = module.api.log_group }
    voice-turn-errors     = { event = "voice.turn_failed", threshold = 3, group = module.api.log_group }
    llm-fallback          = { event = "llm.primary_failed", threshold = 5, group = module.api.log_group }
    llm-unavailable       = { event = "agent.llm_unavailable", threshold = 1, group = module.api.log_group }
    calls-missed-by-ai    = { event = "voice.reconciled_call", threshold = 1, group = module.jobs.log_group }
    urgent-no-recipient   = { event = "notify.urgent_no_recipient", threshold = 1, group = module.worker.log_group }
    worker-failures       = { event = "worker.handler_failed", threshold = 5, group = module.worker.log_group }
    outbox-relay-errors   = { event = "outbox.relay_error", threshold = 3, group = module.worker.log_group }
    onboarding-failures   = { event = "onboarding.step_failed", threshold = 3, group = module.worker.log_group }
    bad-webhook-signature = { event = "voice.bad_signature", threshold = 10, group = module.api.log_group }
  }
}

resource "aws_cloudwatch_log_metric_filter" "events" {
  for_each       = local.log_alarms
  name           = "${local.name}-${each.key}"
  log_group_name = each.value.group
  pattern        = "{ $.event = \"${each.value.event}\" }"
  metric_transformation {
    name          = each.key
    namespace     = "DoorDesk/${var.environment}"
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_metric_alarm" "events" {
  for_each            = local.log_alarms
  alarm_name          = "${local.name}-${each.key}"
  namespace           = "DoorDesk/${var.environment}"
  metric_name         = each.key
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
  depends_on          = [aws_cloudwatch_log_metric_filter.events]
}

locals {
  metric_alarms = {
    api-5xx = {
      namespace = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count", stat = "Sum", threshold = 10, op = "GreaterThanOrEqualToThreshold"
      dims      = { LoadBalancer = module.alb.arn_suffix, TargetGroup = module.alb.api_target_group_arn_suffix }
    }
    api-no-healthy-targets = {
      namespace = "AWS/ApplicationELB", metric = "HealthyHostCount", stat = "Minimum", threshold = 1, op = "LessThanThreshold"
      dims      = { LoadBalancer = module.alb.arn_suffix, TargetGroup = module.alb.api_target_group_arn_suffix }
    }
    db-cpu = {
      namespace = "AWS/RDS", metric = "CPUUtilization", stat = "Average", threshold = 80, op = "GreaterThanOrEqualToThreshold"
      dims      = { DBInstanceIdentifier = module.rds.identifier }
    }
    db-free-storage = {
      namespace = "AWS/RDS", metric = "FreeStorageSpace", stat = "Minimum", threshold = 2147483648, op = "LessThanThreshold"
      dims      = { DBInstanceIdentifier = module.rds.identifier }
    }
    redis-memory = {
      namespace = "AWS/ElastiCache", metric = "DatabaseMemoryUsagePercentage", stat = "Maximum", threshold = 80, op = "GreaterThanOrEqualToThreshold"
      dims      = { ReplicationGroupId = module.redis.id }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "metrics" {
  for_each            = local.metric_alarms
  alarm_name          = "${local.name}-${each.key}"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dims
  statistic           = each.value.stat
  period              = 300
  evaluation_periods  = 2
  threshold           = each.value.threshold
  comparison_operator = each.value.op
  treat_missing_data  = each.key == "api-no-healthy-targets" ? "breaching" : "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}
