---
title: No AWS credentials for PR code; plan and apply split by GitHub environments
summary: CI on PRs has no AWS access; Terraform runs only from main, with a read-only plan role that can't read household data and an admin apply role behind manual approval.
status: Accepted
date: 2026-12-05
---

## Context

The repo and its Actions logs are public. Terraform state holds secrets (session key, client
secret, origin secret). Any workflow that runs PR code with AWS credentials could exfiltrate them.

## Decision

- `ci.yml` (PRs and `main`) has `contents: read` only and no AWS credentials.
- `terraform.yml` runs on `main` only:
  - **plan** in environment `terraform-plan` with `github-terraform-plan`: `ReadOnlyAccess` plus
    state read/lock, with explicit **denies** on uploaded photos, DynamoDB item reads and Cognito
    user listing (read-only shouldn't mean "can read the family's data").
  - **apply** in environment `production`, which requires the owner's approval, with
    `github-terraform-apply` (`AdministratorAccess`; managing IAM is admin-equivalent anyway, so
    the control is the approval gate).
- OIDC trust pins immutable owner and repo IDs plus the environment (or `refs/heads/main` for the
  site deploy role).
- Account ID masked in logs; plans never uploaded as artifacts; deploy settings are Actions secrets.
- `main` is protected for admins too: PRs only, required checks, up-to-date branch, no force-push.

## Consequences

- Infrastructure changes can't be previewed on a PR; the plan appears after merge, and the apply
  waits for approval. `terraform validate` and Checkov on the PR catch most mistakes earlier.
- Local `terraform apply` remains possible for bootstrap and emergencies, from up-to-date `main` only.

## Alternatives considered

- **Plan on PRs with a read-only role:** a PR could modify the workflow or Terraform providers to
  exfiltrate state. Not worth it in a public repo.
