variable "name_prefix" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  description = "From modules/network -- RDS-only subnets."
  type        = list(string)
}

variable "allowed_cidr_block" {
  description = "Who may reach Postgres. Defaults to the whole VPC CIDR as an interim scope -- modules/ecs doesn't exist yet to scope this down to just the api/matcher tasks' own security group, which is the real intent once it does."
  type        = string
}

variable "engine_version" {
  type    = string
  default = "16.4"
}

variable "instance_class" {
  description = "db.t4g.micro is the smallest Graviton-based class RDS offers -- cheapest option that still fits \"a small instance\" from BUILD_PLAN.md."
  type        = string
  default     = "db.t4g.micro"
}

variable "allocated_storage_gb" {
  type    = number
  default = 20
}

variable "max_allocated_storage_gb" {
  description = "RDS storage autoscaling ceiling."
  type        = number
  default     = 100
}

variable "db_name" {
  type    = string
  default = "fairfax_ridesharing"
}

variable "master_username" {
  type    = string
  default = "fairfax_app"
}

variable "multi_az" {
  description = "Off by default -- doubles the RDS cost for a staging environment BUILD_PLAN.md doesn't ask to be highly available."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "skip_final_snapshot" {
  description = "Set true only when intentionally tearing the whole environment down for good."
  type        = bool
  default     = false
}
