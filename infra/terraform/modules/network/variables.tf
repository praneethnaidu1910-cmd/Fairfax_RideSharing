variable "name_prefix" {
  description = "Prefix for resource Name tags, e.g. \"fairfax-staging\"."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "az_count" {
  description = "Number of availability zones to spread subnets across. BUILD_PLAN.md Phase 5 asks for 2."
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2
    error_message = "Spread across at least 2 AZs for the ALB/RDS to actually be highly available."
  }
}

variable "flow_log_retention_days" {
  description = "How long to keep VPC flow logs in CloudWatch. Short on purpose -- this is for debugging connectivity, not an audit trail."
  type        = number
  default     = 14
}
