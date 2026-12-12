variable "project" {
  type    = string
  default = "doordesk"
}

variable "environment" {
  type = string
}

variable "region" {
  type = string
}

variable "image_tag" {
  description = "Image tag (git SHA) for api, worker and web. The deploy workflow sets it."
  type        = string
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "public_domain" {
  description = "Custom domain (needs certificate_arn). Null: the CloudFront *.cloudfront.net address."
  type        = string
  default     = null
}

variable "certificate_arn" {
  type    = string
  default = null
}

variable "protect_data" {
  description = "Deletion protection on the database, ALB and buckets (production)."
  type        = bool
  default     = false
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_multi_az" {
  type    = bool
  default = false
}

variable "db_backup_days" {
  type    = number
  default = 7
}

variable "db_performance_insights" {
  type    = bool
  default = false
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}

variable "redis_replicas" {
  type    = number
  default = 0
}

variable "recording_retention_days" {
  type    = number
  default = 365
}

variable "api_cpu" {
  type    = number
  default = 512
}

variable "api_memory" {
  type    = number
  default = 1024
}

variable "api_count" {
  type    = number
  default = 1
}

variable "web_count" {
  type    = number
  default = 1
}

variable "worker_cpu" {
  type    = number
  default = 256
}

variable "worker_memory" {
  type    = number
  default = 512
}

variable "container_insights" {
  type    = bool
  default = false
}

variable "enable_waf" {
  type    = bool
  default = false
}

variable "waf_rate_limit" {
  description = "Requests per 5 minutes per IP before WAF blocks."
  type        = number
  default     = 2000
}

variable "enable_schedules" {
  type    = bool
  default = true
}

variable "seed_demo" {
  description = "Seed the demo companies (staging) or only plans + packs (production)."
  type        = bool
  default     = false
}

variable "email_from" {
  type    = string
  default = "DoorDesk <calls@doordesk.example>"
}

variable "ses_identity" {
  description = "Email address or domain to verify in SES for sending. Null: manage it outside Terraform."
  type        = string
  default     = null
}

variable "billing_backend" {
  description = "fake until a Stripe account exists, then stripe."
  type        = string
  default     = "fake"
}

variable "llm_fallback_provider" {
  type    = string
  default = "none"
}

variable "retell_buy_numbers" {
  type    = bool
  default = false
}

variable "retell_adopt_unassigned_numbers" {
  description = "Before buying, take a Retell account number no agent answers yet (bought by hand for KYC)."
  type        = bool
  default     = false
}

variable "retell_max_numbers" {
  description = "Cap on phone numbers in the whole Retell account (0 = no cap)."
  type        = number
  default     = 0
}

variable "staff_sms_provider" {
  type    = string
  default = "none"
}

variable "alarm_emails" {
  type    = list(string)
  default = []
}

variable "external_secret_keys" {
  description = "Third-party keys read from the external secret (filled by the deploy workflow)."
  type        = list(string)
  default = [
    "RETELL_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLERK_PUBLISHABLE_KEY", "CLERK_SECRET_KEY",
    "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "SENTRY_DSN", "RETELL_SMS_NOTIFY_AGENT_ID",
  ]
}

variable "extra_env" {
  type    = map(string)
  default = {}
}
