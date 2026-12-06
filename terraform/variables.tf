variable "domain_name" {
  type        = string
  description = "Apex domain for the site. www redirects here."
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to deploy via GitHub OIDC."
}

variable "github_owner_id" {
  type        = number
  description = "Immutable GitHub user/org ID of the repo owner (gh api repos/OWNER/REPO -q .owner.id)."
}

variable "github_repo_id" {
  type        = number
  description = "Immutable GitHub repository ID (gh api repos/OWNER/REPO -q .id). Changes if the repo is recreated."
}

variable "geo_allowed_countries" {
  type        = list(string)
  description = "ISO 3166-1 alpha-2 codes allowed to reach the CloudFront distribution; everyone else gets 403."
  default = [
    "GB", "US", "CA", "MX", "NZ",
    # EU member states
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE",
    "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
  ]

  validation {
    condition     = length(var.geo_allowed_countries) > 0 && alltrue([for c in var.geo_allowed_countries : can(regex("^[A-Z]{2}$", c))])
    error_message = "Use one or more upper-case ISO 3166-1 alpha-2 codes, e.g. [\"GB\", \"US\"]."
  }
}
