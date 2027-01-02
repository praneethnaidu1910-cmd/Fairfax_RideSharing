output "alb_arn" {
  value = aws_lb.main.arn
}

output "alb_arn_suffix" {
  description = "Short form (e.g. app/name/id) that AWS/ApplicationELB CloudWatch metrics key on as their LoadBalancer dimension -- the full ARN above doesn't match. For modules/observability."
  value       = aws_lb.main.arn_suffix
}

output "api_target_group_arn_suffix" {
  description = "Same short-form id, for UnHealthyHostCount's TargetGroup dimension -- modules/observability pairs this with alb_arn_suffix above since that metric needs both."
  value       = aws_lb_target_group.api.arn_suffix
}

output "alb_dns_name" {
  value = aws_lb.main.dns_name
}

output "alb_zone_id" {
  description = "For an ACM DNS validation record or a Route 53 alias to this ALB."
  value       = aws_lb.main.zone_id
}

output "security_group_id" {
  value = aws_security_group.alb.id
}

output "api_target_group_arn" {
  description = "For modules/ecs's api aws_ecs_service load_balancer block, once that module exists."
  value       = aws_lb_target_group.api.arn
}
