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
  description = "Let signup buy real Retell numbers (costs money). On since 2026-12-12 (Panchu approved one)."
  type        = bool
  default     = true
}

variable "retell_max_numbers" {
  description = "Cap on numbers in the whole Retell account, so the public signup can't buy more than approved."
  type        = number
  default     = 1
}
