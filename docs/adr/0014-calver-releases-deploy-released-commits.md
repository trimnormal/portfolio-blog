---
title: CalVer releases on green main; the site deploys only released commits
summary: Every green ci run on main is tagged vYYYY.MM.DD[.N] with a GitHub release, and the site deploy is triggered by that release.
status: Accepted
date: 2026-12-05
---

## Context

The site deployed on every push to `main`, before CI finished, so a broken commit could go live.
The footer also had no reliable way to say which version was running.

## Decision

`ci` green on a push to `main` → `release.yml` tags the commit `vYYYY.MM.DD` (then `.2`, `.3`… the
same day) and creates a GitHub release with generated notes → `deploy.yml` (workflow `deploy-site`)
builds and deploys that exact SHA. The footer links to the release via `SITE_RELEASE`/`SITE_COMMIT`.

## Consequences

- Only commits that passed CI reach the site, and each deploy maps to a release with notes.
- Deploys wait for CI (a few minutes).
- Terraform (API, agent, infra) still runs from the push, separately, gated by approval
  ([ADR 0011](./0011-ci-no-credentials-on-prs.md)).

## Alternatives considered

- **SemVer:** no meaningful API compatibility to signal for a website.
