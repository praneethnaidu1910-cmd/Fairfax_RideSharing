terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }

  # Values (bucket/key/region/dynamodb_table) come from backend.hcl,
  # which is gitignored -- see backend.hcl.example and bootstrap/'s
  # outputs. `terraform init -backend-config=backend.hcl`.
  backend "s3" {}
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "fairfax-ridesharing"
      Environment = "staging"
      ManagedBy   = "terraform"
    }
  }
}
