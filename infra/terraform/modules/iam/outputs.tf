output "github_actions_plan_role_arn" {
  description = "Set this as the `role-to-assume` input of aws-actions/configure-aws-credentials in terraform.yml, once that workflow exists."
  value       = aws_iam_role.github_actions_plan.arn
}
