variable "name_prefix" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  description = "From modules/network -- the ALB and the Fargate tasks share these; no private subnets involved since there's no NAT Gateway for a private-subnet ALB to route through anyway."
  type        = list(string)
}

variable "certificate_arn" {
  description = "ACM certificate ARN for the HTTPS listener. Validating a cert means owning a domain and proving it in DNS, which is a manual step (see docs/BUILD_PLAN.md Phase 5's \"validate the certificate and domain\") -- this module only consumes the ARN once that exists."
  type        = string
}

variable "allowed_egress_cidr_block" {
  description = "Where the ALB may send traffic toward the api tasks. Scoped to the VPC for now, same interim choice modules/rds's allowed_cidr_block makes -- the real intent is the ecs module's own task security group once that exists, not every subnet in the VPC."
  type        = string
}

variable "api_container_port" {
  description = "Port the api ECS service listens on -- matches k8s/base/api-deployment.yaml's containerPort so the same app image needs no change to run behind either."
  type        = number
  default     = 8000
}

variable "health_check_path" {
  description = "backend/app/main.py's /healthz, same path k8s's own readiness/liveness probes already use."
  type        = string
  default     = "/healthz"
}

variable "idle_timeout_seconds" {
  description = "ALB default is 60s, which would cut the long-lived /matches WebSocket (frontend/src/api/client.ts) after a minute of no new bytes. 3600s matches k8s/base/ingress.yaml's proxy-read-timeout/proxy-send-timeout annotations for the same connection one hop further out."
  type        = number
  default     = 3600
}

variable "deregistration_delay_seconds" {
  description = "AWS defaults this to 300s, which makes every ECS rolling deploy wait 5 minutes per task just to drain connections. 30s is enough to let in-flight HTTP requests finish; the long-lived WebSocket case is handled by the app's own reconnect-with-backoff (docs/ARCHITECTURE.md), not by a long drain window."
  type        = number
  default     = 30
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "access_logs_bucket" {
  description = "S3 bucket name for ALB access logs. Left unset (null) for now -- turning this on means a second bucket with the exact AWS-managed-account log-delivery policy ALB requires, which belongs with modules/observability (not yet written) rather than duplicated here. See the checkov:skip on aws_lb.main for the tracking note."
  type        = string
  default     = null
}
