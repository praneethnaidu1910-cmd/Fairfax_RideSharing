output "endpoint" {
  value = aws_db_instance.main.endpoint
}

output "identifier" {
  description = "aws_db_instance.main's own identifier -- CloudWatch's AWS/RDS metrics key on this as their DBInstanceIdentifier dimension. For modules/observability."
  value       = aws_db_instance.main.identifier
}

output "address" {
  description = "Hostname only (endpoint without the :port suffix) -- for modules/ecs's DB_HOST, since its entrypoint template builds DATABASE_URL from separate pieces rather than parsing endpoint itself."
  value       = aws_db_instance.main.address
}

output "port" {
  value = aws_db_instance.main.port
}

output "db_name" {
  value = aws_db_instance.main.db_name
}

output "master_username" {
  value = aws_db_instance.main.username
}

output "master_user_secret_arn" {
  description = "The Secrets Manager secret AWS created for the master password (manage_master_user_password). The ECS task definition (Phase 5's ecs module, not yet written) reads the password from here, not from a Terraform variable."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "security_group_id" {
  value = aws_security_group.rds.id
}
