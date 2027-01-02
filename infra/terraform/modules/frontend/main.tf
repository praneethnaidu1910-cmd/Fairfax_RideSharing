# The React build's real counterpart to `web` in docker-compose.yml/
# k8s/base/web-deployment.yaml -- except there's no nginx container
# here at all. The bucket stays entirely private (no website hosting,
# no public ACL); CloudFront is the only thing allowed to read from it,
# via Origin Access Control, not the older Origin Access Identity.
# Uploading the actual build and invalidating the distribution's cache
# is Phase 6's deploy.yml job, not this module -- this only creates the
# infrastructure that upload lands on.

data "aws_caller_identity" "current" {}

locals {
  origin_id = "${var.name_prefix}-web-s3"
}

resource "aws_s3_bucket" "web" {
  # Account ID suffix for global uniqueness -- S3 bucket names are
  # global across all of AWS, unlike every other resource this project
  # names with just name_prefix, so this can't collide with some other
  # account's "fairfax-staging-web" the way modules/ecr's repository
  # names never have to worry about.
  bucket = "${var.name_prefix}-web-${data.aws_caller_identity.current.account_id}"

  # Same four skips as bootstrap/main.tf's state bucket, same reasoning
  # adapted to this bucket: it holds a built SPA (public-by-design
  # static assets served through CloudFront), not application secrets
  # or Terraform state.
  # checkov:skip=CKV_AWS_144: a single-region staging bucket doesn't
  # need cross-region replication -- this is a budget project, not a
  # multi-region one (SCOPE.md says the app itself isn't either).
  # checkov:skip=CKV_AWS_18: access logging belongs with
  # modules/observability (not yet written), same as modules/alb's own
  # access_logs_bucket note -- not duplicated here.
  # checkov:skip=CKV_AWS_145: SSE-S3 (AES256, configured below) is
  # enough for a bucket of public static assets; a customer-managed KMS
  # key adds cost and rotation overhead for data that isn't a secret.
  # checkov:skip=CKV2_AWS_62: no one needs to be notified when a static
  # build lands in this bucket -- Phase 6's deploy.yml already knows it
  # just uploaded one.
  # checkov:skip=CKV2_AWS_61: a handful of SPA builds, each replacing
  # the last, doesn't need a lifecycle policy -- nothing here grows
  # unbounded the way, say, modules/ecr's untagged images would without
  # one.
  tags = {
    Name = "${var.name_prefix}-web"
  }
}

resource "aws_s3_bucket_versioning" "web" {
  bucket = aws_s3_bucket.web.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "web" {
  bucket = aws_s3_bucket.web.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "web" {
  bucket = aws_s3_bucket.web.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_cloudfront_origin_access_control" "web" {
  name                              = "${var.name_prefix}-web-oac"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_distribution" "web" {
  # checkov:skip=CKV_AWS_86: access logging belongs with
  # modules/observability (not yet written), same note as the bucket
  # above and modules/alb's own access_logs_bucket.
  # checkov:skip=CKV2_AWS_32: a response-headers policy (security
  # headers: HSTS, CSP, etc.) is docs/BUILD_PLAN.md Phase 7's job
  # ("add security headers and strict CORS"), not Phase 5's.
  # checkov:skip=CKV2_AWS_47: no AWS Managed Rules / vulnerability scan
  # association -- same WAF-cost reasoning as modules/alb's own
  # CKV2_AWS_28 skip; this app's scale doesn't call for it yet.
  # checkov:skip=CKV2_AWS_42: a custom domain means owning one and
  # proving it in DNS, which is docs/BUILD_PLAN.md Phase 5's own MANUAL
  # step (var.domain_name/var.certificate_arn) -- this distribution
  # still works over its own *.cloudfront.net domain without it.
  # checkov:skip=CKV_AWS_68: a WAF ACL is extra monthly cost
  # BUILD_PLAN.md doesn't ask for at this app's scale -- same reasoning
  # as modules/alb's own CKV2_AWS_28 skip.
  # checkov:skip=CKV_AWS_310: an origin failover group needs a second
  # origin to fail over to; this distribution only ever has the one S3
  # bucket -- a standby origin bucket in a second region is real cost
  # and complexity this budget-sized, single-region app
  # (docs/SCOPE.md) doesn't call for.
  enabled             = true
  is_ipv6_enabled     = true
  default_root_object = var.default_root_object
  price_class         = var.price_class
  aliases             = var.domain_name == null ? [] : [var.domain_name]

  origin {
    domain_name              = aws_s3_bucket.web.bucket_regional_domain_name
    origin_id                = local.origin_id
    origin_access_control_id = aws_cloudfront_origin_access_control.web.id
  }

  default_cache_behavior {
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    target_origin_id       = local.origin_id
    viewer_protocol_policy = "redirect-to-https"
    compress               = true

    # AWS's own managed "CachingOptimized" policy id -- a fixed,
    # documented constant (not a resource this account owns), same
    # "don't re-invent what AWS already manages" choice
    # modules/rds's manage_master_user_password and modules/ecs's
    # AmazonECSTaskExecutionRolePolicy attachment already make.
    cache_policy_id = "658327ea-f89d-4fba-a63d-7e88639e58f6"
  }

  # SPA fallback: react-router's own client-side routes (e.g. /browse,
  # /post) have no matching object in the bucket. A private bucket with
  # no ListBucket permission answers a missing key with 403, not 404 --
  # CloudFront rewrites both to index.html, 200, so client-side routing
  # takes it from there. Same intent as frontend/nginx.conf's `try_files
  # $uri $uri/ /index.html` and k8s/base/ingress.yaml's single-backend
  # routing, just with no server here to do it -- CloudFront's the only
  # thing left in the request path that can.
  custom_error_response {
    error_code         = 403
    response_code      = 200
    response_page_path = "/index.html"
  }

  custom_error_response {
    error_code         = 404
    response_code      = 200
    response_page_path = "/index.html"
  }

  # docs/SCOPE.md's whole audience is one Fairfax/Northern Virginia
  # WhatsApp community -- a US-only whitelist isn't just satisfying a
  # checkov check, it's the actual expected audience, and it costs
  # nothing real (CloudFront's edge network already spans the US).
  restrictions {
    geo_restriction {
      restriction_type = "whitelist"
      locations        = ["US"]
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = var.domain_name == null ? true : null
    acm_certificate_arn            = var.domain_name == null ? null : var.certificate_arn
    ssl_support_method             = var.domain_name == null ? null : "sni-only"
    minimum_protocol_version       = var.domain_name == null ? null : "TLSv1.2_2021"
  }

  tags = {
    Name = "${var.name_prefix}-web"
  }
}

data "aws_iam_policy_document" "web_oac" {
  statement {
    sid    = "AllowCloudFrontServicePrincipalReadOnly"
    effect = "Allow"

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web.arn}/*"]

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "web" {
  bucket = aws_s3_bucket.web.id
  policy = data.aws_iam_policy_document.web_oac.json
}
