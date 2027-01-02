# One repository per image this repo already builds in CI -- api, matcher
# and web (docker-compose.yml's three `build:` services; matcher and api
# actually share backend/Dockerfile, but Phase 6's deploy.yml still needs
# to push and roll each as its own ECS service, so each gets its own tag
# history and lifecycle instead of trying to share one repo).

resource "aws_ecr_repository" "repo" {
  for_each = toset(var.repository_names)

  # checkov:skip=CKV_AWS_136: AES256 (below) is AWS-managed and free; a
  # customer-managed KMS key would add cost and rotation overhead for
  # images that aren't holding any secret of their own (those are
  # injected at runtime via Secrets Manager, not baked into the image).
  name                 = "${var.name_prefix}-${each.value}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${var.name_prefix}-${each.value}"
  }
}

# Keep the last N SHA-tagged images (Phase 6 tags every build with the
# git SHA) and expire anything left untagged after a week, so a repo
# doesn't grow without bound between deploys.
resource "aws_ecr_lifecycle_policy" "repo" {
  for_each = aws_ecr_repository.repo

  repository = each.value.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Expire untagged images after 7 days"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 7
        }
        action = {
          type = "expire"
        }
      },
      {
        rulePriority = 2
        description  = "Keep only the most recent ${var.keep_tagged_count} tagged images"
        selection = {
          tagStatus      = "tagged"
          tagPatternList = ["*"]
          countType      = "imageCountMoreThan"
          countNumber    = var.keep_tagged_count
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}
