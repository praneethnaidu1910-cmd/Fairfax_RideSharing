# Fargate cluster running the same two long-running processes
# k8s/base's Deployments already run (api, matcher -- see
# backend/Dockerfile's own comment on why migrations aren't a third).
# web isn't here at all: its build goes to modules/frontend's S3/
# CloudFront (not yet written), not a Fargate task.

data "aws_region" "current" {}

resource "aws_ecs_cluster" "main" {
  name = "${var.name_prefix}-cluster"

  setting {
    name  = "containerInsights"
    value = "enabled"
  }

  tags = {
    Name = "${var.name_prefix}-cluster"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name = aws_ecs_cluster.main.name

  capacity_providers = ["FARGATE"]

  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
  }
}

locals {
  api_image     = "${var.ecr_repository_urls["api"]}:${var.image_tag}"
  matcher_image = "${var.ecr_repository_urls["matcher"]}:${var.image_tag}"

  api_start_command = templatefile("${path.module}/templates/entrypoint.sh.tpl", {
    exec_command = "uvicorn app.main:app --host 0.0.0.0 --port ${var.api_container_port}"
  })

  matcher_start_command = templatefile("${path.module}/templates/entrypoint.sh.tpl", {
    exec_command = "python -m app.matcher_main"
  })

  # Non-secret DB connection pieces every task needs, regardless of
  # which process it runs -- DB_PASSWORD is deliberately not here, see
  # each task definition's own `secrets` block.
  db_environment = [
    { name = "DB_HOST", value = var.rds_address },
    { name = "DB_PORT", value = tostring(var.rds_port) },
    { name = "DB_NAME", value = var.rds_db_name },
    { name = "DB_USER", value = var.rds_master_username },
  ]

  db_secrets = [
    {
      name      = "DB_PASSWORD"
      valueFrom = "${var.rds_master_user_secret_arn}:password::"
    }
  ]
}

# Bare security group, zero rules either direction by default -- same
# shape as modules/rds's and modules/alb's own security groups, for the
# same reason (explicit aws_vpc_security_group_*_rule resources below
# instead of relying on AWS's implicit "allow all outbound").
resource "aws_security_group" "tasks" {
  name_prefix = "${var.name_prefix}-ecs-tasks-"
  description = "Fargate task network access for ${var.name_prefix} (api + matcher)"
  vpc_id      = var.vpc_id

  tags = {
    Name = "${var.name_prefix}-ecs-tasks-sg"
  }

  lifecycle {
    create_before_destroy = true
  }
}

# Only the ALB may reach the api container port -- this is also what
# finally resolves modules/rds's allowed_security_group_id and
# modules/alb's own egress rule from using the whole VPC CIDR as an
# interim stand-in (see environments/staging/main.tf): both now point at
# this security group instead.
resource "aws_vpc_security_group_ingress_rule" "from_alb" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "From the ALB only, to the api container port"
  from_port                    = var.api_container_port
  to_port                      = var.api_container_port
  ip_protocol                  = "tcp"
  referenced_security_group_id = var.alb_security_group_id
}

resource "aws_vpc_security_group_egress_rule" "to_rds" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "To Postgres only"
  from_port                    = var.rds_port
  to_port                      = var.rds_port
  ip_protocol                  = "tcp"
  referenced_security_group_id = var.rds_security_group_id
}

# checkov:skip=CKV_AWS_382: this is 443 only, not "all ports" -- ECR
# image pulls, Secrets Manager and CloudWatch Logs calls, and the
# Nominatim geocode lookups (docs/BUILD_PLAN.md Phase 7's usage-policy
# note) all go out over the public internet since there's no NAT
# Gateway or VPC endpoints (modules/network's own cost note).
resource "aws_vpc_security_group_egress_rule" "to_internet_https" {
  security_group_id = aws_security_group.tasks.id
  description       = "HTTPS egress: ECR, Secrets Manager, CloudWatch Logs, Nominatim"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  cidr_ipv4         = "0.0.0.0/0"
}

# One execution role for both task definitions -- it only ever pulls
# images, reads the one DB secret, and writes logs, none of which
# differs between api and matcher. Neither task definition sets a
# separate task_role_arn: the app itself calls no AWS API (Nominatim is
# a plain HTTPS call, not a signed AWS request), so there's no runtime
# permission to grant beyond what pulling the image and writing logs
# already needs.
data "aws_iam_policy_document" "execution_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${var.name_prefix}-ecs-execution"
  assume_role_policy = data.aws_iam_policy_document.execution_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_managed" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  statement {
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.rds_master_user_secret_arn]
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  name   = "${var.name_prefix}-ecs-execution-secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_secrets.json
}

resource "aws_cloudwatch_log_group" "api" {
  # checkov:skip=CKV_AWS_158: AWS-managed encryption, same AES256-only
  # choice modules/ecr and modules/rds already make -- these logs hold
  # request paths and SQL statement text (modules/rds's query logging),
  # not secrets, so a customer-managed CMK's extra cost/rotation
  # overhead isn't worth it here.
  # checkov:skip=CKV_AWS_338: 30 days (var.log_retention_days) is for
  # debugging a staging app, not an audit trail -- same short-on-purpose
  # choice modules/network's flow_log_retention_days already makes.
  name              = "/ecs/${var.name_prefix}/api"
  retention_in_days = var.log_retention_days

  tags = {
    Name = "${var.name_prefix}-api-logs"
  }
}

resource "aws_cloudwatch_log_group" "matcher" {
  # checkov:skip=CKV_AWS_158: same reasoning as aws_cloudwatch_log_group.api above.
  # checkov:skip=CKV_AWS_338: same reasoning as aws_cloudwatch_log_group.api above.
  name              = "/ecs/${var.name_prefix}/matcher"
  retention_in_days = var.log_retention_days

  tags = {
    Name = "${var.name_prefix}-matcher-logs"
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name_prefix}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.api_cpu
  memory                   = var.api_memory
  execution_role_arn       = aws_iam_role.execution.arn

  container_definitions = jsonencode([
    {
      name      = "api"
      image     = local.api_image
      essential = true
      command   = ["sh", "-c", local.api_start_command]

      portMappings = [
        {
          containerPort = var.api_container_port
          protocol      = "tcp"
        }
      ]

      environment = concat(local.db_environment, [
        { name = "ALLOWED_ORIGINS", value = var.allowed_origins },
        # Every api replica relays matches over Postgres LISTEN/NOTIFY
        # instead of matching in-process, same reason
        # k8s/base/configmap.yaml sets this -- two-plus replicas behind
        # one ALB need it, a single `docker compose up` replica doesn't.
        { name = "MATCHER_MODE", value = "external" },
      ])

      secrets = local.db_secrets

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.api.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "api"
        }
      }
    }
  ])

  tags = {
    Name = "${var.name_prefix}-api"
  }
}

resource "aws_ecs_task_definition" "matcher" {
  family                   = "${var.name_prefix}-matcher"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.matcher_cpu
  memory                   = var.matcher_memory
  execution_role_arn       = aws_iam_role.execution.arn

  container_definitions = jsonencode([
    {
      name      = "matcher"
      image     = local.matcher_image
      essential = true
      command   = ["sh", "-c", local.matcher_start_command]

      environment = local.db_environment
      secrets     = local.db_secrets

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.matcher.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "matcher"
        }
      }
    }
  ])

  tags = {
    Name = "${var.name_prefix}-matcher"
  }
}

# A migration task definition only -- not a service. BUILD_PLAN.md's
# Phase 5 asks for exactly that; actually running it once before each
# deploy (same "migrate, then roll the services" order
# k8s.yml's CI already follows for the Kubernetes Job) is Phase 6's
# deploy.yml, via `aws ecs run-task` with this family, not something
# this module runs itself.
resource "aws_ecs_task_definition" "migrate" {
  family                   = "${var.name_prefix}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.api_cpu
  memory                   = var.api_memory
  execution_role_arn       = aws_iam_role.execution.arn

  container_definitions = jsonencode([
    {
      name      = "migrate"
      image     = local.api_image
      essential = true
      command = ["sh", "-c", templatefile("${path.module}/templates/entrypoint.sh.tpl", {
        exec_command = "alembic upgrade head"
      })]

      environment = local.db_environment
      secrets     = local.db_secrets

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.api.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "migrate"
        }
      }
    }
  ])

  tags = {
    Name = "${var.name_prefix}-migrate"
  }
}

resource "aws_ecs_service" "api" {
  # checkov:skip=CKV_AWS_333: assign_public_ip below is required -- these
  # tasks run in modules/network's public subnets (the ALB's own
  # subnets), not private ones, because there's no NAT Gateway for a
  # private-subnet task to reach the internet through (ECR, Secrets
  # Manager, Nominatim); see modules/network's own cost note. Inbound
  # access is still locked down to the ALB only (aws_security_group.tasks).
  name            = "${var.name_prefix}-api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.api.arn
  desired_count   = var.api_desired_count
  launch_type     = "FARGATE"

  health_check_grace_period_seconds = var.health_check_grace_period_seconds

  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = var.api_target_group_arn
    container_name   = "api"
    container_port   = var.api_container_port
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  # Phase 6's deploy.yml rolls a new image by registering a new task
  # definition revision and calling ecs update-service itself -- not by
  # a `terraform apply`. Ignoring drift here keeps the two from fighting
  # over which revision is "right"; this module still owns everything
  # else about the service.
  lifecycle {
    ignore_changes = [task_definition]
  }

  tags = {
    Name = "${var.name_prefix}-api"
  }
}

resource "aws_ecs_service" "matcher" {
  # checkov:skip=CKV_AWS_333: same reasoning as aws_ecs_service.api above.
  name            = "${var.name_prefix}-matcher"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.matcher.arn
  desired_count   = var.matcher_desired_count
  launch_type     = "FARGATE"

  # Stop the old task before starting the new one on every deploy,
  # instead of the default rolling overlap -- exactly
  # k8s/base/matcher-deployment.yaml's `strategy: Recreate`, for the
  # same reason (two matcher processes would race each other against
  # the same pool). A few seconds with no matcher running is fine: the
  # reconciliation sweep in app/matcher_main.py catches up on anything
  # posted in that gap.
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  lifecycle {
    ignore_changes = [task_definition]
  }

  tags = {
    Name = "${var.name_prefix}-matcher"
  }
}
