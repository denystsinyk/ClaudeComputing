output "vpc_id" {
  value = aws_vpc.main.id
}

output "private_subnet_ids" {
  value = var.single_az_endpoints && var.enable_vpc_endpoints ? [aws_subnet.private[0].id] : aws_subnet.private[*].id
}

output "all_private_subnet_ids" {
  value = aws_subnet.private[*].id
}

output "runner_security_group_id" {
  value = aws_security_group.runner.id
}
