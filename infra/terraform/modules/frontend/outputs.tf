output "bucket_name" {
  description = "For Phase 6's deploy.yml to `aws s3 sync` the build to."
  value       = aws_s3_bucket.web.id
}

output "bucket_arn" {
  value = aws_s3_bucket.web.arn
}

output "distribution_id" {
  description = "For Phase 6's deploy.yml to invalidate after every deploy."
  value       = aws_cloudfront_distribution.web.id
}

output "distribution_domain_name" {
  description = "The *.cloudfront.net URL the app is actually reachable at before a custom domain exists."
  value       = aws_cloudfront_distribution.web.domain_name
}

output "distribution_arn" {
  value = aws_cloudfront_distribution.web.arn
}
