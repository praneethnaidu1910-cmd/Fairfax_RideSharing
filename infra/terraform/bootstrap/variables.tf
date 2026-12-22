variable "aws_region" {
  description = "AWS region for the state bucket and lock table. us-east-1 (N. Virginia) matches where the app itself runs -- see environments/staging."
  type        = string
  default     = "us-east-1"
}

variable "state_bucket_name" {
  description = "Globally-unique S3 bucket name for Terraform remote state. No default on purpose -- S3 bucket names are global, so pick one (e.g. fairfax-ridesharing-tfstate-<random suffix>) and pass it explicitly."
  type        = string
}

variable "lock_table_name" {
  description = "DynamoDB table name used for Terraform state locking."
  type        = string
  default     = "fairfax-ridesharing-terraform-locks"
}
