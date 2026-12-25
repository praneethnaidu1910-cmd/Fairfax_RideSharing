output "github_actions_plan_role_arn" {
  description = "Set this as the `role-to-assume` input of aws-actions/configure-aws-credentials in terraform.yml, once that workflow exists."
  value       = aws_iam_role.github_actions_plan.arn
}

output "github_actions_deploy_role_arn" {
  description = "Set this as the `role-to-assume` input of aws-actions/configure-aws-credentials in Phase 6's deploy.yml -- only assumable from a push to main (see the role's trust policy), so a PR build can never pick it up by accident."
  value       = aws_iam_role.github_actions_deploy.arn
}
