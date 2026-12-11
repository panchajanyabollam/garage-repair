output "infra_arn" {
  value = aws_secretsmanager_secret.infra.arn
}

output "external_arn" {
  value = aws_secretsmanager_secret.external.arn
}

output "external_name" {
  value = aws_secretsmanager_secret.external.name
}

output "infra_keys" {
  value = keys(local.infra)
}
