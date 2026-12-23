# Internet-facing ALB in front of the api ECS service (modules/ecs, not
# yet written). The web/matcher split from docker-compose.yml and
# k8s/base/ingress.yaml doesn't carry over 1:1 here -- `web`'s nginx
# exists only to proxy requests to `api` and serve the built React
# assets from the same origin; on AWS the React build goes to
# modules/frontend's S3/CloudFront instead, so this ALB only ever needs
# one target group, for `api`. `matcher` has no listener of its own in
# any environment -- it never takes inbound traffic, only Postgres
# LISTEN/NOTIFY (docs/ARCHITECTURE.md).

resource "aws_security_group" "alb" {
  name_prefix = "${var.name_prefix}-alb-"
  description = "Public HTTP/HTTPS ingress for ${var.name_prefix}'s ALB"
  vpc_id      = var.vpc_id

  tags = {
    Name = "${var.name_prefix}-alb-sg"
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  # checkov:skip=CKV_AWS_260: this IS the public HTTP listener an
  # internet-facing ALB exists to serve -- immediately redirected to 443
  # below, nothing is ever served over plain HTTP.
  security_group_id = aws_security_group.alb.id
  description       = "HTTP from the internet, redirected straight to HTTPS"
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTPS from the internet -- this is the app's one public entry point"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_egress_rule" "to_api_tasks" {
  security_group_id            = aws_security_group.alb.id
  description                  = "To the api tasks' container port only, on the ecs module's own tasks security group"
  from_port                    = var.api_container_port
  to_port                      = var.api_container_port
  ip_protocol                  = "tcp"
  referenced_security_group_id = var.ecs_tasks_security_group_id
}

# No checkov:skip needed below -- CKV_AWS_91 (access logging) and
# CKV_AWS_150 (deletion protection) both pass as-is: deletion
# protection defaults to on (var.deletion_protection), and checkov's
# static analysis accepts the conditional access_logs block even
# though it only actually attaches a bucket once var.access_logs_bucket
# is set. Turning access logging on for real needs a second S3 bucket
# with the AWS-managed ALB log-delivery account's exact bucket policy --
# that belongs with modules/observability (not yet written), not
# duplicated here. Tracked in docs/ARCHITECTURE.md's Phase 5 "still to
# come" list.
resource "aws_lb" "main" {
  # checkov:skip=CKV2_AWS_28: a WAF ACL is extra monthly cost BUILD_PLAN.md
  # doesn't ask for on a demo/staging-scale app (docs/SCOPE.md's hosting
  # budget note); rate limiting happens at the app layer instead
  # (docs/BUILD_PLAN.md Phase 7: "Rate-limit POST /requests ... per IP").
  name               = "${var.name_prefix}-alb"
  load_balancer_type = "application"
  internal           = false
  subnets            = var.public_subnet_ids
  security_groups    = [aws_security_group.alb.id]

  idle_timeout               = var.idle_timeout_seconds
  enable_deletion_protection = var.deletion_protection
  drop_invalid_header_fields = true

  dynamic "access_logs" {
    for_each = var.access_logs_bucket == null ? [] : [var.access_logs_bucket]
    content {
      bucket  = access_logs.value
      enabled = true
    }
  }

  tags = {
    Name = "${var.name_prefix}-alb"
  }
}

resource "aws_lb_target_group" "api" {
  name        = "${var.name_prefix}-api"
  port        = var.api_container_port
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "ip" # Fargate awsvpc networking -- targets are task ENIs, not instances

  deregistration_delay = var.deregistration_delay_seconds

  health_check {
    path                = var.health_check_path
    protocol            = "HTTP"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 3
    unhealthy_threshold = 3
  }

  # Fargate tasks come and go on every deploy -- nothing to pin a client
  # to a specific one, and the app has no server-side session state for
  # stickiness to preserve anyway.
  stickiness {
    type    = "lb_cookie"
    enabled = false
  }

  tags = {
    Name = "${var.name_prefix}-api-tg"
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "redirect"

    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}
