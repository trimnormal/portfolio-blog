variable "domain_name" {
  type        = string
  description = "Apex domain for the site. www redirects here."
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to deploy via GitHub OIDC."
}

variable "cutover" {
  type        = bool
  default     = false
  description = <<-EOT
    false: new distribution serves only its *.cloudfront.net domain (safe to test).
    true:  attach apex + www aliases and point DNS at the new distribution.
    Remove the aliases from the old distributions before applying with true.
  EOT
}
