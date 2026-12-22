output "alb_arn" {
  value = aws_lb.main.arn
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
