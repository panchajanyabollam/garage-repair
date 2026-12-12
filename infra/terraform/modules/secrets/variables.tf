variable "name" {
  type = string
}

variable "db_address" {
  type = string
}

variable "db_port" {
  type = number
}

variable "db_master_username" {
  type = string
}

variable "db_master_password" {
  type      = string
  sensitive = true
}

variable "external_keys" {
  description = "Keys of the external secret (filled by the deploy workflow)."
  type        = list(string)
}

variable "recovery_window_days" {
  type    = number
  default = 7
}
