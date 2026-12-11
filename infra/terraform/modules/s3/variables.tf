variable "project" {
  description = "Project slug used in resource names."
  type        = string
  default     = "doordesk"
}

variable "environment" {
  description = "staging or production."
  type        = string
}

variable "tags" {
  description = "Extra tags for every resource."
  type        = map(string)
  default     = {}
}
