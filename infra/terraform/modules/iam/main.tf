# GitHub Actions OIDC: CI gets temporary AWS credentials per workflow
# run instead of a long-lived access key sitting in a repo secret
# forever. Only the "plan" role lives here -- it's the one Phase 5's own
# terraform.yml needs (read-only: fmt/validate/tflint/checkov/plan on
# every PR touches no real infrastructure). Phase 6's deploy.yml needs a
# second, write-capable role to actually push images and roll services;
# that role is deliberately deferred until the ecs/alb/rds modules it
# would scope permissions against actually exist -- least-privilege for
# resources that don't exist yet just means "*", which isn't
# least-privilege at all.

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
