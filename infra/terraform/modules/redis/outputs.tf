# TLS in transit: clients use rediss://
output "url" {
  value = "rediss://${aws_elasticache_replication_group.this.primary_endpoint_address}:6379/0"
}

output "id" {
  value = aws_elasticache_replication_group.this.id
}
