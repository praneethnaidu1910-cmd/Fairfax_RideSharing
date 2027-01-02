output "cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "cluster_arn" {
  value = aws_ecs_cluster.main.arn
}

output "tasks_security_group_id" {
  description = "For modules/rds's allowed_security_group_id."
  value       = aws_security_group.tasks.id
}

output "api_service_name" {
  value = aws_ecs_service.api.name
}

output "matcher_service_name" {
  value = aws_ecs_service.matcher.name
}

output "migrate_task_definition_arn" {
  description = "For Phase 6's deploy.yml to `aws ecs run-task` with, before rolling api/matcher."
  value       = aws_ecs_task_definition.migrate.arn
}

output "migrate_task_definition_family" {
  description = "For Phase 6's deploy.yml to `aws ecs describe-task-definition`/`register-task-definition` against -- migrate runs the same backend image as api, so its task definition needs the new image swapped in too, same as api/matcher's, before `run-task`."
  value       = aws_ecs_task_definition.migrate.family
}

output "api_task_definition_family" {
  description = "For Phase 6's deploy.yml to `aws ecs describe-task-definition`/`register-task-definition` against when rolling api onto a new image."
  value       = aws_ecs_task_definition.api.family
}

output "matcher_task_definition_family" {
  description = "For Phase 6's deploy.yml to `aws ecs describe-task-definition`/`register-task-definition` against when rolling matcher onto a new image."
  value       = aws_ecs_task_definition.matcher.family
}

output "execution_role_arn" {
  value = aws_iam_role.execution.arn
}
