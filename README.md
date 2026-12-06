# zacharycorbishley.com

Personal site and notebook. Astro builds the site from Markdown; it's served from a private S3 bucket through one CloudFront distribution. Terraform manages the infrastructure.

Developer documentation (architecture, auth & security, build & deployment, API reference and
architecture decision records) is in [`docs/`](docs/README.md).

```
docs/        developer docs and ADRs (also served at /app/docs/)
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
aws sso login
cd terraform && terraform init && terraform plan
```

State: `s3://zc-portfolio-app-tf-state/portfolio-blog/terraform.tfstate` (versioned, native S3 locking).

The distribution is on the CloudFront flat-rate **Free** plan. That plan only allows managed cache/origin-request policies, so security headers are set in `terraform/cf-functions/viewer-response.js`. It also allows at most 5 WAF rules and requires a WAF web ACL.

## Deploys

Merging to `main` deploys everything:
- `deploy-site` publishes the site.
- `terraform` plans infrastructure, agent and API changes, then applies them **after you approve** the `production` deployment in GitHub Actions.

PRs run tests, a site build and Terraform validation, with no AWS access.

## Deploy manually

```sh
scripts/deploy-site.sh
```

CI uses the Actions secrets `AWS_DEPLOY_ROLE_ARN`, `SITE_BUCKET` and `DISTRIBUTION_ID` (values from `terraform output`). They're secrets rather than variables so GitHub masks them in the public logs.

## Family apps (`/app`)

Private tools for the household, starting with the kitchen inventory at `/app/kitchen/`.

```
browser ── /app/* ──> CloudFront Function checks the signed session cookie ──> S3 (static pages)
        ── /api/* ──> CloudFront (WAF) ──> API Gateway ──> Lambda (api/) ──> DynamoDB
                                   sign-in: Cognito managed login at auth.zacharycorbishley.com
```

- **Sign-in**: Cognito (Essentials tier). Members sign in with a passkey, or with an emailed code that SES sends. There's no self sign-up.
- **Sessions**: the Lambda exchanges the OAuth code server-side (PKCE plus the client secret), then sets an HMAC-signed `__Host-session` cookie (HttpOnly, 14 days). Tokens never reach browser JS. The same key lets a CloudFront Function gate `/app/*` at the edge for free.
- **API hardening**:
  - Every request must carry CloudFront's secret origin header.
  - Writes must come from our own Origin.
  - Request bodies are JSON only.
  - API Gateway throttles each route.
- **Sign everyone out**: `terraform apply -replace=random_password.session_key`.

### Household assistant (`/app/assistant/`)

Talk or type to an agent that manages the kitchen inventory (chores next).

- **Voice:** Amazon Nova Sonic via Strands `BidiAgent`, on AgentCore Runtime (`agent/`).
- **Reasoning and tools:** a Claude "household manager" on Bedrock.
- **Connection:** the browser gets a 60-second pre-signed WebSocket URL from `POST /api/assistant/connect` and talks to AgentCore directly, so no AWS credentials or tokens ever reach the page.

```sh
scripts/build-agent.sh && (cd terraform && terraform apply)   # deploy agent code changes
cd agent && uv run pytest                                     # unit tests
cd agent && uv run python scripts/e2e_deployed.py q.wav       # live end-to-end test (16 kHz mono WAV)
```

### Add a family member

```sh
scripts/add-family-member.sh someone@example.com "First Name"
```

SES is in sandbox mode, so the person first gets a one-time AWS email asking them to verify their address. After they click it:

1. They go to `/app/` and sign in with an emailed code.
2. On each device, they use **add a passkey**.

### API development

```sh
cd api && uv run --group dev pytest   # or: python -m venv .venv && .venv/bin/pip install pytest && .venv/bin/pytest
```

`tests/test_edge_compat.py` runs the real CloudFront function in Node, to prove the edge and the API agree on the cookie format. Lambda code deploys with `terraform apply`.
