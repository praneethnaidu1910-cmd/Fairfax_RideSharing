# One-time setup, applied by hand (see "Needs you" in TASKS.md #91) before
# anything in environments/ can use an S3 backend. Deliberately kept on
# *local* state itself -- it creates the bucket and lock table that
# everything else then points its own backend at, so it can't point at
# itself. Losing this local state file just means re-importing these two
# resources; it holds no application data.

terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

resource "aws_s3_bucket" "state" {
  # All these skips are about this one bucket only ever holding Terraform
  # state, not application or user data -- checkov attributes every
  # bucket-level check (encryption, logging, replication, lifecycle,
  # event notifications) to this aws_s3_bucket resource, regardless of
  # which sibling resource (versioning/SSE/public-access-block below)
  # actually configures it. Checkov only honors a skip comment that's
  # inside the resource block it applies to, not one above it.
  # checkov:skip=CKV_AWS_144: a single-region staging bucket doesn't need
  # cross-region replication; this is a budget project, not a
  # multi-region one (SCOPE.md says the app itself isn't either).
  # checkov:skip=CKV_AWS_18: access logging would double the bucket count
  # for a bucket that only ever holds Terraform state.
  # checkov:skip=CKV_AWS_145: SSE-S3 (AES256, configured below) is
  # enough -- this bucket holds Terraform state, not application secrets
  # (those live in Secrets Manager, Phase 5's rds/ecs modules); a
  # customer-managed KMS key would add cost and rotation overhead this
  # project doesn't need.
  # checkov:skip=CKV2_AWS_62: no one needs to be notified when Terraform
  # state itself changes -- that's what state locking and versioning
  # (both already on) are for.
  # checkov:skip=CKV2_AWS_61: a handful of state files for one small
  # project doesn't need a lifecycle policy; nothing here grows
  # unbounded.
  bucket = var.state_bucket_name

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket = aws_s3_bucket.state.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_dynamodb_table" "lock" {
  # checkov:skip=CKV_AWS_119: DynamoDB encrypts at rest with an
  # AWS-owned key by default; a customer-managed CMK is extra cost and
  # rotation overhead this lock table (it holds nothing but a lease ID)
  # doesn't need.
  name         = var.lock_table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "LockID"

  attribute {
    name = "LockID"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}
