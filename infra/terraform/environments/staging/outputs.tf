output "vpc_id" {
  value = module.network.vpc_id
}

output "public_subnet_ids" {
  value = module.network.public_subnet_ids
}

output "private_subnet_ids" {
  value = module.network.private_subnet_ids
}

output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

output "github_actions_plan_role_arn" {
  value = module.iam.github_actions_plan_role_arn
}

output "github_actions_deploy_role_arn" {
  description = "Set this repo's AWS_DEPLOY_ROLE_ARN secret to this, for Phase 6's deploy.yml -- only assumable from a push to main."
  value       = module.iam.github_actions_deploy_role_arn
}

output "rds_endpoint" {
  value = module.rds.endpoint
}

output "rds_master_user_secret_arn" {
  value = module.rds.master_user_secret_arn
}

output "alb_dns_name" {
  value = module.alb.alb_dns_name
}

output "alb_api_target_group_arn" {
  value = module.alb.api_target_group_arn
}

output "ecs_cluster_name" {
  value = module.ecs.cluster_name
}

output "ecs_migrate_task_definition_arn" {
  description = "For Phase 6's deploy.yml to `aws ecs run-task` with, before rolling api/matcher."
  value       = module.ecs.migrate_task_definition_arn
}

output "frontend_bucket_name" {
  description = "For Phase 6's deploy.yml to `aws s3 sync` the build to."
  value       = module.frontend.bucket_name
}

output "frontend_distribution_id" {
  description = "For Phase 6's deploy.yml to invalidate after every deploy."
  value       = module.frontend.distribution_id
}

output "frontend_url" {
  description = "Reachable right after apply, even before a custom domain exists."
  value       = "https://${module.frontend.distribution_domain_name}"
}

output "alerts_sns_topic_arn" {
  description = "Where the ALB 5xx, unhealthy-hosts, RDS CPU and budget-threshold alarms all notify. Subscribe a phone number or another email here with an aws_sns_topic_subscription if alarm_email isn't enough."
  value       = module.observability.sns_topic_arn
}
