# Module: sqs_queue
# One SQS queue + DLQ (redrive), visibility timeout > max processing time, DLQ depth alarm.
# Phase 0 skeleton: inputs and outputs are wired; resources arrive in phase 8 (production hardening).

locals {
  name = "${var.project}-${var.environment}-sqs-queue"
  tags = merge(var.tags, { Module = "sqs_queue" })
}
