# Postgres 16, private-subnet-only, password managed by AWS in Secrets
# Manager (manage_master_user_password below) rather than generated and
# stored by this module -- BUILD_PLAN.md's Phase 5 asks for "its
# password in Secrets Manager," and letting RDS own that secret (create,
# rotate-ready, IAM-scoped access to it) is less code and less to get
# wrong than a hand-rolled random_password + aws_secretsmanager_secret
# pair that duplicates what this flag already does.

resource "aws_db_subnet_group" "main" {
  name       = "${var.name_prefix}-rds"
  subnet_ids = var.private_subnet_ids

  tags = {
    Name = "${var.name_prefix}-rds-subnet-group"
  }
}

# No inline ingress/egress blocks -- see aws_vpc_security_group_ingress_rule
# below. A bare aws_security_group like this starts with zero rules in
# either direction (not AWS's usual "allow all outbound" default),
# which is exactly right for a database that only ever responds to
# connections, never initiates its own.
resource "aws_security_group" "rds" {
  name_prefix = "${var.name_prefix}-rds-"
  description = "Postgres access for ${var.name_prefix}"
  vpc_id      = var.vpc_id

  tags = {
    Name = "${var.name_prefix}-rds-sg"
  }

  lifecycle {
    create_before_destroy = true
  }
}

# checkov:skip=CKV_AWS_260: this is port 5432 (Postgres), not 80/443 --
# the rule this check actually guards against (a world-open web port)
# doesn't apply; see allowed_security_group_id's own description for
# why this is scoped to exactly one security group, not a CIDR.
resource "aws_vpc_security_group_ingress_rule" "postgres" {
  security_group_id            = aws_security_group.rds.id
  description                  = "Postgres from the ecs module's own tasks' security group only"
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  referenced_security_group_id = var.allowed_security_group_id
}

# Logging-only parameter group (CKV2_AWS_30 wants query logging on) --
# `log_statement = all` plus `log_min_duration_statement = 0` so every
# statement lands in the postgresql CloudWatch export above, not a
# sample; fine at this app's traffic size, revisit if that log volume
# ever gets noisy/expensive at real scale.
resource "aws_db_parameter_group" "main" {
  name_prefix = "${var.name_prefix}-postgres-"
  family      = "postgres16"

  parameter {
    name  = "log_statement"
    value = "all"
  }

  parameter {
    name  = "log_min_duration_statement"
    value = "0"
  }

  # Reject any client connection that doesn't negotiate SSL -- whatever
  # sets DATABASE_URL at deploy time (Phase 5's ecs module, not yet
  # written) needs `sslmode=require` or equivalent once this is in
  # place, same way psycopg2 already takes it as a connection param.
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_db_instance" "main" {
  identifier     = "${var.name_prefix}-postgres"
  engine         = "postgres"
  engine_version = var.engine_version
  instance_class = var.instance_class

  allocated_storage     = var.allocated_storage_gb
  max_allocated_storage = var.max_allocated_storage_gb
  storage_type          = "gp3"
  storage_encrypted     = true

  db_name  = var.db_name
  username = var.master_username
  # checkov:skip=CKV_AWS_161: IAM database authentication is a separate,
  # more involved mechanism (the app would need to mint a short-lived
  # auth token per connection instead of reading one DATABASE_URL) that
  # BUILD_PLAN.md's Phase 5 doesn't ask for -- it asks for "its password
  # in Secrets Manager," which manage_master_user_password below gives
  # directly.
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.main.name
  parameter_group_name   = aws_db_parameter_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = false

  # checkov:skip=CKV_AWS_157: Multi-AZ doubles RDS cost for a staging
  # instance that already gets 7-day backups; BUILD_PLAN.md asks for "a
  # small instance," not HA, and docs/SCOPE.md isn't promising an SLA at
  # this stage. var.multi_az exists to flip this on later without a
  # module change.
  multi_az = var.multi_az

  # checkov:skip=CKV_AWS_354: AWS-managed encryption (the default when
  # no KMS key is given) is enough for performance metrics, which hold
  # query shapes and timings, not secrets; a customer-managed CMK adds
  # cost and rotation overhead this budget instance doesn't need.
  performance_insights_enabled = true

  backup_retention_period   = 7
  copy_tags_to_snapshot     = true
  skip_final_snapshot       = var.skip_final_snapshot
  final_snapshot_identifier = var.skip_final_snapshot ? null : "${var.name_prefix}-postgres-final"
  deletion_protection       = var.deletion_protection

  apply_immediately          = false
  auto_minor_version_upgrade = true

  # checkov:skip=CKV_AWS_118: enhanced monitoring (a per-second metrics
  # stream via a dedicated IAM role) is extra cost this budget-staging
  # instance doesn't need -- the CloudWatch logs exported below already
  # cover what matters for debugging.
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]

  tags = {
    Name = "${var.name_prefix}-postgres"
  }
}
