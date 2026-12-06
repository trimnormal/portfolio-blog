---
title: Build & deployment
summary: Local development, what CI checks, how releases, site deploys and Terraform applies happen, and the manual runbooks.
order: 3
---

## Pipeline at a glance

```
feature branch ── PR ──> ci.yml (api, agent, site, terraform)  ── required checks, no AWS
      │                    checkov.yml (terraform/**)
      ▼ merge (PRs only; main is protected, up-to-date branch required)
main ──> ci.yml green ──> release.yml: tag vYYYY.MM.DD[.N] + GitHub release
                              └──> deploy.yml (workflow "deploy-site"): build site at that commit, s3 sync, invalidate
     └─> terraform.yml (if terraform/, agent/, api/ or build-agent.sh changed)
            plan  (env terraform-plan, read-only role) ── changes? ──> apply (env production: waits for your approval)
```

Only commits that passed CI are released, and only released commits deploy the site
([ADR 0014](./adr/0014-calver-releases-deploy-released-commits.md)). Infrastructure, API and agent
code all ship through Terraform, after you approve.

## Local development

| What | Command |
| --- | --- |
| Site dev server (drafts visible) | `cd site && npm run dev` → http://localhost:4321 |
| Site build (Astro + Pagefind) | `cd site && npm run build` |
| Regenerate the share card | `node site/scripts/og-card.mjs`, then commit the PNG |
| API tests | `cd api && uv run --group dev pytest` |
| One API test | `cd api && uv run --group dev pytest tests/test_kitchen.py::test_crud_flow` |
| API lint + format | `cd api && uv run --group dev ruff check --fix . && uv run --group dev ruff format .` |
| Agent tests / lint | `cd agent && uv run pytest`, `uv run ruff check --fix . && uv run ruff format .` |
| Agent locally | `cd agent && SESSION_KEY=dev uv run python -m household_agent.main` (ws://localhost:8080/ws) |
| Talk to the local agent | `cd agent && SESSION_KEY=dev uv run python scripts/local_client.py --text "What's in the fridge?"` |
| End-to-end against the live site | `cd agent && uv run python scripts/e2e_deployed.py question.wav` (16 kHz mono WAV) |
| Checkov | `uvx checkov -d terraform --framework terraform --quiet --compact` |

`/app/*` pages render in `npm run dev` without the edge gate, but their API calls need a deployed
API and a session, so most app work is tested through the API and agent unit tests.

The agent imports `familyapi` from `api/src` (path dependency), so API changes can break the agent:
run both test suites.

**Lockfiles are committed** for every package manager: `api/uv.lock`, `agent/uv.lock`,
`site/package-lock.json` and `terraform/.terraform.lock.hcl`. After changing dependencies, run
`uv lock` (or `npm install`; for Terraform, `terraform init -upgrade` then
`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64`, so the lock has the CI
runner's checksums too) and commit the lockfile with the change.
CI installs only from them (`UV_LOCKED=1`, `npm ci`, `init -lockfile=readonly`) and fails if one
is stale. `api/uv.lock` pins only dev tools, since the Lambda ships no dependencies.

## CI (`ci.yml`)

Runs on every PR and on `main`, with `permissions: contents: read` and **no AWS credentials**.

| Job | Checks |
| --- | --- |
| `api` | ruff lint, ruff format `--check`, pytest; all through `uv.lock` (`UV_LOCKED=1`) (with Node 24 for `test_edge_compat.py`; `test_docs.py` checks the API reference) |
| `agent` | ruff lint, ruff format `--check`, pytest; through `uv.lock` (`UV_LOCKED=1`) |
| `site` | `npm ci && npm run build`; then fails if any HTML in `dist/` has an inline `<script>`, `<style>` or `style=` |
| `terraform` | `terraform fmt -check -recursive`; `init -backend=false -lockfile=readonly` + `validate` with an empty stand-in `build/agent.zip` |

All four are required status checks on `main`. `checkov.yml` also runs on `terraform/**` changes
and fails on any unskipped finding.

## Releases (`release.yml`)

After each green `ci` run from a push to `main`, tag the commit `vYYYY.MM.DD` (then `.2`, `.3`, …
for later merges that day) and create a GitHub release with generated notes. Tags made with
`GITHUB_TOKEN` don't trigger workflows, so the tag itself never causes a deploy.

## Site deploy (`deploy.yml`, workflow `deploy-site`)

Triggered by a successful `release` run (or manually). It checks out the released SHA, assumes
the deploy role through OIDC and runs `scripts/deploy-site.sh` with `SITE_RELEASE` / `SITE_COMMIT`
set, so the footer's "Last built … from vYYYY.MM.DD" links to the release (`site/src/lib/build-info.ts`).

`scripts/deploy-site.sh`:

1. `npm ci && npm run build` (skip with `SKIP_BUILD=1`).
2. **Refuses to deploy** unless `index.html`, `404.html`, `blog/index.html`, `rss.xml`,
   `app/index.html`, `app/docs/index.html` and `pagefind/pagefind.js` exist in `dist/`.
3. `s3 sync --delete` in three passes:
   - `_astro/` → `public, max-age=31536000, immutable`
   - `app/` → `private, no-cache` (every load re-checked at the edge)
   - everything else → `public, max-age=300`
4. Invalidate `/*`.

> **`--delete` mirrors `dist/` exactly.** Deploying a branch that lacks pages deletes them from the
> live site. Deploy from `main`.

## Infrastructure, API and agent deploys (`terraform.yml`)

Runs on pushes to `main` touching `terraform/**`, `agent/**`, `api/**`, `scripts/build-agent.sh`
or the workflow itself, one run at a time (`concurrency: terraform`).

1. **plan** (environment `terraform-plan`, role `github-terraform-plan`): builds
   `build/agent.zip`, masks the account ID, `terraform plan -detailed-exitcode`. The step summary
   lists changed resources. The plan file is never uploaded (plans contain secrets).
2. **apply** (environment `production`, role `github-terraform-apply`): only if the plan had
   changes, and only after **you approve** the deployment in GitHub. Rebuilds the zip, re-plans
   and applies.

What ships through Terraform:

- **API Lambda:** `archive_file` zips `api/src` (stdlib + boto3, nothing to install).
- **Agent:** `scripts/build-agent.sh` builds `build/agent.zip` for Python 3.13 / linux arm64 from
  `agent/uv.lock`, bundling `household_agent`, `familyapi` and `agent_main.py`. The build is
  **deterministic** (fixed mtimes and permissions, sorted entries, no `RECORD`, and no `bin/`
  except `opentelemetry-instrument` with a portable shebang, which the runtime's entry point
  names), so
  unchanged code means an identical zip, no S3 object change and no runtime update.
  **Run it before any local `terraform plan`**: `agent.tf` hashes the zip.
- **CloudFront Functions:** templated from `terraform/cf-functions/*.js` and published on apply.

### State

`s3://zc-portfolio-app-tf-state/portfolio-blog/terraform.tfstate`, versioned, native S3 locking
(`use_lockfile`). State is shared: planning from a branch that lacks resources shows them as
destroys. Plan locally only from up-to-date `main`; never apply from a feature branch.

## Configuration

| Setting | Where | Notes |
| --- | --- | --- |
| `AWS_DEPLOY_ROLE_ARN`, `SITE_BUCKET`, `DISTRIBUTION_ID` | Actions secrets | Site deploy. Values from `terraform output`. |
| `TF_PLAN_ROLE_ARN`, `TF_APPLY_ROLE_ARN` | Actions secrets | `terraform output github_terraform_role_arns`. |
| `github_owner_id`, `github_repo_id` | `terraform/terraform.tfvars` | Immutable IDs for OIDC trust. Recreating the repo changes the repo ID. |
| Manager model | `local.manager_model_id` in `terraform/agent.tf` | Plus `claude_models` / `claude_profiles` for IAM. |
| Agent env | `environment_variables` in `terraform/agent.tf` | `VOICE_MODEL_ID`, `MANAGER_MODEL_ID`, `MANAGER_EFFORT`, `IDLE_TIMEOUT_S`, … |
| Terraform version | `.terraform-version` and both workflows | Keep the three in sync. |

Secrets are Actions **secrets**, not variables, so GitHub masks them in the public logs.

## Runbooks

| Task | How |
| --- | --- |
| Normal change | Branch, PR, wait for `ci`, merge. Approve the `production` deployment if Terraform has changes. |
| Manual site deploy | `AWS_PROFILE=… scripts/deploy-site.sh` from up-to-date `main` (reads bucket and distribution from `terraform output`). |
| Bootstrap or emergency apply | `aws sso login`, `git switch main && git pull`, `scripts/build-agent.sh`, `cd terraform && terraform plan`, then `terraform apply`. |
| Re-run a deploy | Actions → `deploy-site` or `terraform` → Run workflow (`workflow_dispatch`). |
| Add a family member | `scripts/add-family-member.sh someone@example.com "Name"`; they verify the SES email, sign in with a code, then add a passkey on each device. |
| Switch the manager model | Change `manager_model_id` in `terraform/agent.tf` (the model must be in `claude_models`/`claude_profiles`), PR, approve the apply. |
| Add an API route | Add it to `ROUTES` in `handler.py` and document it in [api.md](./api.md); `test_docs.py` fails until both agree. |
| Record a decision | Copy `docs/adr/_template.md` to the next number and link it from the doc it affects. |
