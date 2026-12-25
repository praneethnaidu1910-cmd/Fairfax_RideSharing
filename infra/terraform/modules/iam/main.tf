# GitHub Actions OIDC: CI gets temporary AWS credentials per workflow
# run instead of a long-lived access key sitting in a repo secret
# forever. Two roles live here: a read-only "plan" role for Phase 5's
# own terraform.yml (fmt/validate/tflint/checkov/plan on every PR,
# touches no real infrastructure), and a write-capable "deploy" role
# for Phase 6's deploy.yml, scoped to exactly the ECR repos, ECS
# cluster/services, execution role and frontend bucket/distribution
# the ecr/ecs/frontend modules create -- it was deferred until those
# modules existed for the same reason: least-privilege for resources
# that don't exist yet just means "*", which isn't least-privilege at
# all. See that role's own policy document further down for what it
# can and can't do.

# The thumbprint list is a required argument on this resource, but AWS
# has not actually validated it against GitHub's OIDC token since 2023
# (AWS trusts the provider's own TLS chain via its public CA trust store
# now) -- these are GitHub's documented, stable intermediate CA
# thumbprints, not fetched at apply time, so a first real apply doesn't
# depend on a `tls_certificate` data source (one more network call that
# could fail) just to populate a field AWS no longer checks. Confirm
# against GitHub's own OIDC docs before the first real apply if this
# value is ever in doubt.
data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

resource "aws_iam_openid_connect_provider" "github_actions" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

data "aws_iam_policy_document" "github_actions_plan_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github_actions.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    # Any branch, any PR, any workflow in this one repo -- but nothing
    # outside it. Phase 6's deploy role will narrow this further (e.g.
    # to ref:refs/heads/main) once it exists, since only merges to main
    # should ever get write access.
    condition {
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository}:*"]
    }
  }
}

resource "aws_iam_role" "github_actions_plan" {
  name               = "${var.name_prefix}-github-actions-plan"
  assume_role_policy = data.aws_iam_policy_document.github_actions_plan_assume.json
}

# Read-only: Describe/List/Get across exactly the AWS services this
# project's modules use so far, plus the two the Terraform backend
# itself needs (S3 + DynamoDB, scoped to the state bucket/lock table
# only -- everything else here is a List/Describe action AWS doesn't
# support resource-level restriction on at all).
data "aws_iam_policy_document" "github_actions_plan" {
  statement {
    sid    = "ReadOnlyDescribeAndList"
    effect = "Allow"
    actions = [
      "ec2:Describe*",
      "ecr:Describe*",
      "ecr:GetRepositoryPolicy",
      "ecr:ListTagsForResource",
      "elasticloadbalancing:Describe*",
      "ecs:Describe*",
      "ecs:List*",
      "rds:Describe*",
      "rds:ListTagsForResource",
      "logs:Describe*",
      "logs:ListTagsForResource",
      "cloudfront:Get*",
      "cloudfront:List*",
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:GetOpenIDConnectProvider",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "budgets:ViewBudget",
      "sts:GetCallerIdentity",
    ]
    # checkov:skip=CKV_AWS_111: none of these actions (Describe*/List*/
    # Get* read calls) support resource-level restriction in AWS's own
    # IAM policy language -- this is the standard shape of a read-only
    # policy, not a shortcut around scoping it.
    # checkov:skip=CKV_AWS_356: same reason -- AWS requires "*" here,
    # there's no ARN to restrict to for a Describe/List call.
    resources = ["*"]
  }

  statement {
    sid    = "TerraformStateRead"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:ListBucket",
    ]
    resources = [
      "arn:aws:s3:::${var.terraform_state_bucket_name}",
      "arn:aws:s3:::${var.terraform_state_bucket_name}/*",
    ]
  }

  statement {
    sid    = "TerraformLockRead"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:DescribeTable",
    ]
    resources = [
      "arn:aws:dynamodb:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:table/${var.terraform_lock_table_name}",
    ]
  }
}

resource "aws_iam_role_policy" "github_actions_plan" {
  name   = "${var.name_prefix}-github-actions-plan"
  role   = aws_iam_role.github_actions_plan.id
  policy = data.aws_iam_policy_document.github_actions_plan.json
}

# The write-capable role Phase 6's deploy.yml needs. Unlike the plan
# role above, this one can actually change things, so its trust policy
# is narrowed to the one ref that should ever be able to assume it: a
# push to main. deploy.yml has no reason to ever run on a PR branch --
# GitHub Actions sets this claim from the workflow's own trigger, not
# from anything a PR author controls, so this is a real restriction,
# not a cosmetic one.
data "aws_iam_policy_document" "github_actions_deploy_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github_actions.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "github_actions_deploy" {
  name               = "${var.name_prefix}-github-actions-deploy"
  assume_role_policy = data.aws_iam_policy_document.github_actions_deploy_assume.json
}

# The migrate task definition's family name follows modules/ecs's own
# "${name_prefix}-migrate" convention -- read from a variable here
# rather than a new ecs module output, since it's a plain string, not a
# value Terraform computes (no new cross-module edge for one literal).
# ecs:RunTask needs a task-definition resource ARN; the trailing ":*"
# covers every revision deploy.yml ever registers under this family,
# since run-task's own call (by family, not a pinned revision) always
# targets whatever is ACTIVE at deploy time.
locals {
  migrate_task_definition_family_arn = "arn:aws:ecs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:task-definition/${var.name_prefix}-migrate:*"
  api_service_arn                    = "arn:aws:ecs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:service/${var.ecs_cluster_name}/${var.ecs_api_service_name}"
  matcher_service_arn                = "arn:aws:ecs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:service/${var.ecs_cluster_name}/${var.ecs_matcher_service_name}"
}

data "aws_iam_policy_document" "github_actions_deploy" {
  statement {
    sid    = "EcrAuth"
    effect = "Allow"
    # GetAuthorizationToken (the `docker login` step) is account-wide by
    # design -- AWS doesn't support scoping it to specific repositories.
    actions = ["ecr:GetAuthorizationToken"]
    # checkov:skip=CKV_AWS_111: GetAuthorizationToken has no
    # resource-level permissions in AWS's own IAM reference.
    # checkov:skip=CKV_AWS_356: same reason -- "*" is the only valid
    # resource for this action.
    resources = ["*"]
  }

  statement {
    sid    = "EcrPush"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:InitiateLayerUpload",
      "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload",
      "ecr:PutImage",
    ]
    resources = values(var.ecr_repository_arns)
  }

  statement {
    sid    = "EcsTaskDefinitions"
    effect = "Allow"
    # Registering and reading task definitions isn't scoped to a
    # cluster or family in AWS's IAM model at all -- neither action
    # takes a resource ARN or a condition key, so "*" is the only
    # option. deploy.yml reads the current api/matcher/migrate task
    # definitions to copy their settings forward with just the image
    # URI swapped, then registers the result as a new revision.
    actions = [
      "ecs:DescribeTaskDefinition",
      "ecs:RegisterTaskDefinition",
    ]
    # checkov:skip=CKV_AWS_111: DescribeTaskDefinition/
    # RegisterTaskDefinition support no resource-level restriction.
    # checkov:skip=CKV_AWS_356: same -- "*" is the only valid resource.
    resources = ["*"]
  }

  statement {
    sid    = "EcsRunMigration"
    effect = "Allow"
    actions = [
      "ecs:RunTask",
      "ecs:DescribeTasks",
    ]
    resources = [local.migrate_task_definition_family_arn]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [var.ecs_cluster_arn]
    }
  }

  statement {
    sid    = "EcsRollServices"
    effect = "Allow"
    actions = [
      "ecs:UpdateService",
      "ecs:DescribeServices",
    ]
    resources = [local.api_service_arn, local.matcher_service_arn]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [var.ecs_cluster_arn]
    }
  }

  # ecs:RunTask (to launch the migrate task) and ecs:RegisterTaskDefinition
  # (to roll api/matcher onto a new image) both require the caller to be
  # allowed to hand the task's execution role to ECS -- without this,
  # AWS refuses both calls with an "ECS is not authorized to assume the
  # role" error, not an IAM-side one, which is why PassRole is easy to
  # forget until the first real deploy fails on it. Scoped to the one
  # execution role modules/ecs creates, and only when ECS itself is the
  # service it's being passed to -- this grant is useless for passing
  # that role to anything else.
  statement {
    sid       = "PassEcsExecutionRole"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [var.ecs_execution_role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid    = "FrontendUpload"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:PutObject",
      "s3:DeleteObject",
    ]
    resources = [var.frontend_bucket_arn, "${var.frontend_bucket_arn}/*"]
  }

  statement {
    sid    = "FrontendInvalidate"
    effect = "Allow"
    actions = [
      "cloudfront:CreateInvalidation",
      "cloudfront:GetInvalidation",
    ]
    resources = [var.frontend_distribution_arn]
  }
}

resource "aws_iam_role_policy" "github_actions_deploy" {
  name   = "${var.name_prefix}-github-actions-deploy"
  role   = aws_iam_role.github_actions_deploy.id
  policy = data.aws_iam_policy_document.github_actions_deploy.json
}
