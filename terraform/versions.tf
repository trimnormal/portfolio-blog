terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6"
    }
    archive = {
      source  = "hashicorp/archive"
      version = ">= 2.7"
    }
  }

  # Credentials come from the environment (e.g. AWS_PROFILE=Admin locally, OIDC in CI).
  backend "s3" {
    bucket       = "zc-portfolio-app-tf-state"
    key          = "portfolio-blog/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

# Everything lives in us-east-1: CloudFront certs, WAF (CLOUDFRONT scope) and Lambda@Edge-free functions.
provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      project    = "portfolio-blog"
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}
