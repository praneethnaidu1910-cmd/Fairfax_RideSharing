variable "aws_region" {
  description = "us-east-1 (N. Virginia) -- same region the app's real users are near."
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  type    = string
  default = "fairfax-staging"
}

variable "terraform_state_bucket_name" {
  description = "Must match bootstrap/'s state_bucket_name and this environment's own backend.hcl -- the iam module's plan role needs the bucket's ARN to scope read access to Terraform state."
  type        = string
}

variable "terraform_lock_table_name" {
  description = "Must match bootstrap/'s lock_table_name and backend.hcl's dynamodb_table."
  type        = string
  default     = "fairfax-ridesharing-terraform-locks"
}

variable "certificate_arn" {
  description = "ACM certificate ARN for the ALB's HTTPS listener. No default -- validating a cert means owning a domain and proving it in DNS, which is the manual step docs/BUILD_PLAN.md Phase 5 lists under MANUAL. Set this once that cert exists."
  type        = string
}

variable "image_tag" {
  description = "Image tag for the api/matcher ECS tasks -- see modules/ecs's own image_tag variable for why \"latest\" is only a placeholder until Phase 6's deploy.yml exists."
  type        = string
  default     = "latest"
}

variable "allowed_origins" {
  description = "ALLOWED_ORIGINS for the api container -- see modules/ecs's own variable for why this is empty until there's a real domain."
  type        = string
  default     = ""
}

variable "frontend_domain_name" {
  description = "Custom domain for the CloudFront distribution -- see modules/frontend's own domain_name variable for why this can stay null until the manual domain/ACM step."
  type        = string
  default     = null
}

variable "frontend_certificate_arn" {
  description = "ACM certificate for frontend_domain_name -- must be issued in us-east-1 (a CloudFront requirement), which happens to already be this environment's own region."
  type        = string
  default     = null
}
