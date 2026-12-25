variable "name_prefix" {
  type = string
}

variable "github_repository" {
  description = "owner/repo this OIDC role trusts -- no other repo can assume it."
  type        = string
  default     = "praneethnaidu1910-cmd/Fairfax_RideSharing"
}

variable "terraform_state_bucket_name" {
  description = "Must match bootstrap/'s state_bucket_name so CI can read the same state the plan runs against."
  type        = string
}

variable "terraform_lock_table_name" {
  description = "Must match bootstrap/'s lock_table_name -- this module derives the ARN itself (see data.aws_caller_identity/aws_region below)."
  type        = string
}

# The deploy role's own inputs -- all from modules/ecr, modules/ecs and
# modules/frontend, which is why this module only gets wired up as
# downstream of those three in environments/staging/main.tf, unlike the
# plan role above which needs nothing but the state bucket/lock table
# names. deploy.yml calls the AWS CLI directly (push images, run the
# migrate task, register a new task definition revision with the pushed
# image, update the two services, sync the frontend build, invalidate
# CloudFront) -- it never runs `terraform apply`, so this role carries
# no Terraform state permissions at all, unlike the plan role.
variable "ecr_repository_arns" {
  description = "modules/ecr's repository_arns, so the deploy role's push permissions are scoped to exactly these three repos, not every ECR repo in the account."
  type        = map(string)
}

variable "ecs_cluster_arn" {
  type = string
}

variable "ecs_cluster_name" {
  description = "For building the api/matcher aws_ecs_service ARNs (arn:...:service/<cluster_name>/<service_name>) -- ecs:UpdateService does support resource-level scoping, unlike RegisterTaskDefinition below."
  type        = string
}

variable "ecs_api_service_name" {
  type = string
}

variable "ecs_matcher_service_name" {
  type = string
}

variable "ecs_execution_role_arn" {
  description = "The one role (no separate task role -- see modules/ecs's own comment on why) the deploy role must be able to iam:PassRole when it re-registers a task definition, scoped with an iam:PassedToService condition so it's only usable for an ECS task, not handed to anything else."
  type        = string
}

variable "frontend_bucket_arn" {
  type = string
}

variable "frontend_distribution_arn" {
  type = string
}
