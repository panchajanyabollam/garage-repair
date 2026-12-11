variable "name" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "origin_secret" {
  type      = string
  sensitive = true
}

variable "deletion_protection" {
  type    = bool
  default = false
}
