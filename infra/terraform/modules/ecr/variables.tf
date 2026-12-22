variable "name_prefix" {
  description = "Prefix for repository names, e.g. \"fairfax-staging\"."
  type        = string
}

variable "repository_names" {
  description = "Short names, one per image. Matches docker-compose.yml's service names (api, matcher, web)."
  type        = list(string)
  default     = ["api", "matcher", "web"]
}

variable "keep_tagged_count" {
  description = "How many tagged images to keep per repository before the oldest start expiring."
  type        = number
  default     = 10
}
