output "state_bucket_name" {
  description = "Pass this as the `bucket` key in each environment's backend.hcl."
  value       = aws_s3_bucket.state.id
}

output "lock_table_name" {
  description = "Pass this as the `dynamodb_table` key in each environment's backend.hcl."
  value       = aws_dynamodb_table.lock.name
}

output "aws_region" {
  value = var.aws_region
}
