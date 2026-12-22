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
