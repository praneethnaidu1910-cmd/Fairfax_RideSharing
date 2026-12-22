output "repository_urls" {
  description = "Map of short name (api/matcher/web) to full ECR repository URL, for Phase 6's deploy.yml to `docker push` to."
  value       = { for name, repo in aws_ecr_repository.repo : name => repo.repository_url }
}

output "repository_arns" {
  value = { for name, repo in aws_ecr_repository.repo : name => repo.arn }
}
