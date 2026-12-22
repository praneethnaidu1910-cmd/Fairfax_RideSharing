variable "aws_region" {
  description = "us-east-1 (N. Virginia) -- same region the app's real users are near."
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  type    = string
  default = "fairfax-staging"
}
