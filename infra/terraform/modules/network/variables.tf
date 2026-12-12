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

variable "cidr" {
  type    = string
  default = "10.40.0.0/16"
}
