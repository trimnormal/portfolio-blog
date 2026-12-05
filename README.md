# zacharycorbishley.com

Personal site and notebook. Astro builds the site from Markdown; it's served from a private S3 bucket through one CloudFront distribution. Terraform manages the infrastructure.

```
site/        Astro site (posts in site/src/content/posts/*.md)
terraform/   S3 + OAC, CloudFront (+ Functions, WAF), Route 53, ACM, GitHub OIDC deploy role
scripts/     deploy-site.sh (build -> s3 sync -> invalidate)
```

## Write a post

1. Copy `site/src/content/posts/_template.md.txt` to `site/src/content/posts/<slug>.md`.
2. Fill in the frontmatter (`title`, `summary`, `date`, `tags`) and set `draft: false`.
3. `cd site && npm run dev` to preview at http://localhost:4321.
4. Push to `main`. GitHub Actions builds the site, rebuilds the search index and deploys.

The blog index, tag pages, RSS, sitemap and search pick up the post automatically.

## Infrastructure

```sh
aws sso login --profile Admin
export AWS_PROFILE=Admin
cd terraform && terraform init && terraform plan
```

State: `s3://zc-portfolio-app-tf-state/portfolio-blog/terraform.tfstate` (versioned, native S3 locking).

The distribution is on the CloudFront flat-rate **Free** plan. That plan only allows managed cache/origin-request policies, so security headers are set in `terraform/cf-functions/viewer-response.js`. It also allows at most 5 WAF rules and requires a WAF web ACL.

## Deploy manually

```sh
AWS_PROFILE=Admin scripts/deploy-site.sh
```

CI uses the repo variables `AWS_DEPLOY_ROLE_ARN`, `SITE_BUCKET` and `DISTRIBUTION_ID` (see `terraform output`).
