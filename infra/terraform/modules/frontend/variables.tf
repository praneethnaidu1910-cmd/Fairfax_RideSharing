variable "name_prefix" {
  type = string
}

variable "domain_name" {
  description = "Custom domain for the CloudFront alias (e.g. app.example.com). Null until the manual domain/ACM step (docs/BUILD_PLAN.md Phase 5) happens -- without it, the distribution still works over its own *.cloudfront.net domain, with CloudFront's own default certificate, so this module doesn't block on that manual step the way modules/alb's certificate_arn does."
  type        = string
  default     = null
}

variable "certificate_arn" {
  description = "ACM certificate for domain_name. Must be issued in us-east-1 regardless of this environment's own region -- that's a CloudFront-specific requirement, not this project's own choice. Required (and ignored otherwise) only once domain_name is set."
  type        = string
  default     = null

  validation {
    condition     = var.certificate_arn == null || var.domain_name != null
    error_message = "certificate_arn only makes sense with domain_name also set."
  }
}

variable "price_class" {
  description = "PriceClass_100 (North America + Europe only) is the cheapest tier that still covers this app's real users (docs/SCOPE.md: Fairfax/Northern Virginia). No reason to pay for edge locations nobody here would ever hit."
  type        = string
  default     = "PriceClass_100"
}

variable "default_root_object" {
  type    = string
  default = "index.html"
}
