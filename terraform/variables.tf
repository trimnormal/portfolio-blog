variable "domain_name" {
  type        = string
  description = "Apex domain for the site. www redirects here."
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to deploy via GitHub OIDC."
}
