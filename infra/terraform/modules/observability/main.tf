# CloudWatch alarms for the three signals docs/BUILD_PLAN.md Phase 5
# names -- ALB 5xx, unhealthy targets, RDS CPU -- plus the AWS Budgets
# alarm it also asks for. All four notify the same one SNS topic, not a
# topic apiece: this is a one-person staging environment, not a team
# with per-signal on-call routing to build.
#
# Per-service CloudWatch log groups with retention already exist in
# modules/ecs (aws_cloudwatch_log_group.api/matcher) and modules/network
# (VPC Flow Logs) -- this module is alarms and the budget only, not a
# third place log groups get defined.

data "aws_caller_identity" "current" {}

resource "aws_sns_topic" "alerts" {
  # No checkov:skip needed below -- CKV_AWS_26 (SNS encryption) passes
  # as-is once kms_master_key_id is set, even to the free AWS-managed
  # key rather than a customer-managed CMK: a CMK would add cost/rotation
  # this alert topic (alarm state changes and budget thresholds, not
  # secrets) doesn't need, and the check doesn't require one.
  name              = "${var.name_prefix}-alerts"
  kms_master_key_id = "alias/aws/sns"

  tags = {
    Name = "${var.name_prefix}-alerts"
  }
}

resource "aws_sns_topic_subscription" "alerts_email" {
  count = var.alarm_email == null ? 0 : 1

  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# AWS Budgets publishes to SNS as its own service principal
# (budgets.amazonaws.com), not as this account's own IAM identity --
# without this policy the aws_budgets_budget resource below applies
# cleanly but its notifications silently never arrive. Confirmed against
# AWS's documented Budgets-to-SNS requirement, not assumed; this
# sandbox can't apply either resource to check directly.
data "aws_iam_policy_document" "budgets_publish" {
  statement {
    sid     = "AWSBudgetsSNSPublishPolicy"
    effect  = "Allow"
    actions = ["sns:Publish"]

    resources = [aws_sns_topic.alerts.arn]

    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.budgets_publish.json
}

resource "aws_cloudwatch_metric_alarm" "alb_5xx" {
  alarm_name          = "${var.name_prefix}-alb-5xx"
  alarm_description   = "The api service (behind modules/alb) returned ${var.alb_5xx_threshold}+ 5xx responses in ${var.alb_5xx_period_seconds}s. HTTPCode_Target_5XX_Count is the app's own 5xxs, not the ELB's (HTTPCode_ELB_5XX_Count would also catch things like an oversized request header, which isn't an app bug)."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "HTTPCode_Target_5XX_Count"
  namespace           = "AWS/ApplicationELB"
  period              = var.alb_5xx_period_seconds
  statistic           = "Sum"
  threshold           = var.alb_5xx_threshold
  treat_missing_data  = "notBreaching"

  dimensions = {
    LoadBalancer = var.alb_arn_suffix
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "${var.name_prefix}-alb-5xx"
  }
}

resource "aws_cloudwatch_metric_alarm" "unhealthy_hosts" {
  alarm_name          = "${var.name_prefix}-unhealthy-hosts"
  alarm_description   = "The api target group has had at least 1 unhealthy target for ${var.unhealthy_host_evaluation_periods} straight 1-minute checks -- long enough that a routine rolling deploy's brief draining window doesn't trip it on its own."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = var.unhealthy_host_evaluation_periods
  metric_name         = "UnHealthyHostCount"
  namespace           = "AWS/ApplicationELB"
  period              = 60
  statistic           = "Maximum"
  threshold           = 1
  treat_missing_data  = "notBreaching"

  dimensions = {
    LoadBalancer = var.alb_arn_suffix
    TargetGroup  = var.target_group_arn_suffix
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "${var.name_prefix}-unhealthy-hosts"
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu" {
  alarm_name          = "${var.name_prefix}-rds-cpu"
  alarm_description   = "RDS CPUUtilization above ${var.rds_cpu_threshold_percent}% for ${var.rds_cpu_evaluation_periods} straight 5-minute periods."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = var.rds_cpu_evaluation_periods
  metric_name         = "CPUUtilization"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = var.rds_cpu_threshold_percent
  treat_missing_data  = "notBreaching"

  dimensions = {
    DBInstanceIdentifier = var.rds_instance_id
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "${var.name_prefix}-rds-cpu"
  }
}

resource "aws_budgets_budget" "monthly" {
  name         = "${var.name_prefix}-monthly"
  budget_type  = "COST"
  limit_amount = var.budget_amount_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = var.budget_actual_threshold_percentages
    content {
      comparison_operator       = "GREATER_THAN"
      threshold                 = notification.value
      threshold_type            = "PERCENTAGE"
      notification_type         = "ACTUAL"
      subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
    }
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  # Ensure the SNS topic actually accepts Budgets' publishes before the
  # budget that relies on it exists -- not load-bearing for a successful
  # apply either way, but it's the correct order if the policy attach
  # ever needs to be recreated.
  depends_on = [aws_sns_topic_policy.alerts]
}
