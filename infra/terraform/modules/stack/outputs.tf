output "url" {
  value = local.url
}

output "cluster" {
  value = aws_ecs_cluster.this.name
}

output "services" {
  value = [module.api.service_name, module.web.service_name, module.worker.service_name]
}

output "migrate_task_definition" {
  value = module.migrate.task_definition_arn
}

output "task_subnets" {
  value = module.network.public_subnet_ids
}

output "task_security_group" {
  value = aws_security_group.tasks.id
}

output "ecr_repositories" {
  value = { for k, r in aws_ecr_repository.this : k => r.repository_url }
}

output "external_secret_name" {
  value = module.secrets.external_name
}

output "alarm_topic_arn" {
  value = aws_sns_topic.alarms.arn
}
