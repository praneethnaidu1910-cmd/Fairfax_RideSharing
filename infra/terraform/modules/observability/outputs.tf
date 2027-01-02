output "sns_topic_arn" {
  description = "For an alarm or a Budgets notification outside this module to attach to, if one's ever added -- none do yet."
  value       = aws_sns_topic.alerts.arn
}
