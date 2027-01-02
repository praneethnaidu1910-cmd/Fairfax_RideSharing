variable "name_prefix" {
  type = string
}

variable "alb_arn_suffix" {
  description = "modules/alb's aws_lb.main.arn_suffix -- the short-form id AWS/ApplicationELB CloudWatch metrics key on as their LoadBalancer dimension, not the full ARN."
  type        = string
}

variable "target_group_arn_suffix" {
  description = "modules/alb's aws_lb_target_group.api.arn_suffix -- UnHealthyHostCount's TargetGroup dimension, paired with alb_arn_suffix above since that metric needs both."
  type        = string
}

variable "rds_instance_id" {
  description = "modules/rds's aws_db_instance.main.identifier -- CPUUtilization's DBInstanceIdentifier dimension."
  type        = string
}

variable "alarm_email" {
  description = "Email to subscribe to the alerts SNS topic (ALB 5xx, unhealthy hosts, RDS CPU, budget thresholds). AWS emails this address a subscription-confirmation link that only a person can click -- Terraform can create the subscription but can't confirm it. No default on purpose: alarms still fire and show up in the CloudWatch console either way, they just won't reach an inbox until this is set and the confirmation link is clicked."
  type        = string
  default     = null
}

variable "budget_amount_usd" {
  description = "Monthly AWS Budgets limit, in USD. No default on purpose -- docs/BUILD_PLAN.md Phase 5 asks for \"an AWS Budgets alarm at a dollar amount I choose,\" and a made-up figure here would be a guess at someone else's spending comfort, not an infrastructure decision. Set this once a real number is picked."
  type        = string
}

variable "budget_actual_threshold_percentages" {
  description = "ACTUAL-spend percentages of budget_amount_usd that trigger a notification. A FORECASTED-spend notification at 100% always fires too, below."
  type        = list(number)
  default     = [80, 100]
}

variable "alb_5xx_threshold" {
  description = "Target-generated 5xx responses within alb_5xx_period_seconds that trip the alarm."
  type        = number
  default     = 5
}

variable "alb_5xx_period_seconds" {
  type    = number
  default = 300
}

variable "unhealthy_host_evaluation_periods" {
  description = "Consecutive 1-minute periods with at least 1 unhealthy target before the alarm fires -- more than 1 so a deploy's brief draining window (modules/alb's deregistration_delay_seconds) doesn't trip it on its own."
  type        = number
  default     = 3
}

variable "rds_cpu_threshold_percent" {
  type    = number
  default = 80
}

variable "rds_cpu_evaluation_periods" {
  description = "Consecutive 5-minute periods above rds_cpu_threshold_percent before the alarm fires."
  type        = number
  default     = 3
}
