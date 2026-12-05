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
