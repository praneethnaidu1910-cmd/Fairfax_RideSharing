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
  description = "For modules/ecs's api aws_ecs_service load_balancer block, once that module exists."
  value       = module.alb.api_target_group_arn
}
