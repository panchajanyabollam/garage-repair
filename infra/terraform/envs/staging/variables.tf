variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "image_tag" {
  description = "Git SHA of the images to run (set by the deploy workflow)."
  type        = string
}

variable "email_from" {
  type    = string
  default = "DoorDesk <calls@doordesk.example>"
}

variable "ses_identity" {
  type    = string
  default = null
}

variable "alarm_emails" {
  type    = list(string)
  default = []
}

variable "retell_buy_numbers" {
  description = "Let signup buy real Retell numbers (costs money)."
  type        = bool
  default     = false
}
