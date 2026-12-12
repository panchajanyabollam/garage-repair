output "vpc_id" {
  value = aws_vpc.this.id
}

# Anything placed in the public subnets (ALB, Fargate tasks) needs the internet gateway and routes first.
# The depends_on also pulls them into the deploy's targeted applies.
output "public_subnet_ids" {
  value      = aws_subnet.public[*].id
  depends_on = [aws_internet_gateway.this, aws_route_table_association.public]
}

output "private_subnet_ids" {
  value = aws_subnet.private[*].id
}
