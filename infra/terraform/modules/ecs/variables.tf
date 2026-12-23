variable "name_prefix" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  description = "From modules/network -- api/matcher tasks run here, same as the ALB, since there's no NAT Gateway for a private-subnet task to route outbound through."
  type        = list(string)
}

variable "alb_security_group_id" {
  description = "From modules/alb -- the only thing allowed to reach the api task's container port."
  type        = string
}

variable "api_target_group_arn" {
  description = "From modules/alb -- the api service registers its tasks here."
  type        = string
}

variable "rds_security_group_id" {
  description = "From modules/rds -- the only thing this module's tasks are allowed to reach on 5432."
  type        = string
}

variable "rds_address" {
  description = "From modules/rds -- hostname only (not host:port), for DB_HOST."
  type        = string
}

variable "rds_port" {
  type    = number
  default = 5432
}

variable "rds_db_name" {
  description = "From modules/rds."
  type        = string
}

variable "rds_master_username" {
  description = "From modules/rds -- not a secret itself (it's a fixed, non-random app username), unlike the password."
  type        = string
}

variable "rds_master_user_secret_arn" {
  description = "From modules/rds's manage_master_user_password -- this module's execution role reads the `password` key out of it at task start (see templates/entrypoint.sh.tpl), it never passes through Terraform state."
  type        = string
}

variable "ecr_repository_urls" {
  description = "From modules/ecr -- map of api/matcher/web to full repository URL. Only api and matcher are run here; web's build goes to modules/frontend (S3/CloudFront) instead."
  type        = map(string)
}

variable "image_tag" {
  description = "Tag to deploy for both services. \"latest\" here is a placeholder for manual applies before Phase 6's deploy.yml exists -- once it does, every real deploy passes the git SHA it just pushed instead (see docs/BUILD_PLAN.md Phase 6), since modules/ecr's repositories are IMMUTABLE and can't just re-push \"latest\" on every build."
  type        = string
  default     = "latest"
}

variable "allowed_origins" {
  description = "ALLOWED_ORIGINS for the api container (backend/app/main.py's parse_allowed_origins) -- comma-separated. Empty until there's a real domain (Phase 5's MANUAL cert/domain step): with nothing set, the app still works same-origin through the ALB, it just can't be called cross-origin from a browser yet."
  type        = string
  default     = ""
}

variable "api_container_port" {
  type    = number
  default = 8000
}

variable "api_cpu" {
  description = "Fargate task-level vCPU units (256 = 0.25 vCPU) -- BUILD_PLAN.md asks for a Fargate cluster, not a sizing target; this is the smallest Fargate size, sized up later if real traffic needs it."
  type        = number
  default     = 256
}

variable "api_memory" {
  type    = number
  default = 512
}

variable "api_desired_count" {
  description = "2, matching k8s/base/api-deployment.yaml's replicas -- the same \"live matching across several replicas\" (Phase 3's LISTEN/NOTIFY fan-out) this app already runs under Kubernetes."
  type        = number
  default     = 2
}

variable "matcher_cpu" {
  type    = number
  default = 256
}

variable "matcher_memory" {
  type    = number
  default = 512
}

variable "matcher_desired_count" {
  description = "Must stay 1 -- two matcher processes would race each other against the same unmatched-request pool (see app/matcher_main.py's own docstring, and k8s/base/matcher-deployment.yaml's identical constraint)."
  type        = number
  default     = 1

  validation {
    condition     = var.matcher_desired_count <= 1
    error_message = "Only one matcher may run at a time -- see this variable's own description."
  }
}

variable "health_check_grace_period_seconds" {
  description = "How long the api service ignores ALB health-check failures right after a task starts, so a slow cold start doesn't get killed before it's had a chance to pass /healthz."
  type        = number
  default     = 30
}

variable "log_retention_days" {
  type    = number
  default = 30
}
