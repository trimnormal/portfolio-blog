---
title: Block a short list of countries at the edge
summary: The CloudFront distribution uses its built-in geo restriction to refuse Russia, Iran and North Korea; everyone else is served.
status: Accepted
date: 2026-12-06
---

## Context

The site is public and meant to be readable from anywhere. The family apps behind `/app` are
protected by sign-in, the session cookie and WAF. Geo-blocking adds a cheap outer layer that cuts
some automated scanning from countries whose state-sponsored threat groups are prominent in
government security advisories. The Free plan allows at most 5 WAF rules
([ADR 0002](./0002-single-cloudfront-distribution-free-plan.md)), and 3 are already used.

## Decision

`restrictions.geo_restriction` on the distribution (`terraform/cdn.tf`) with
`restriction_type = "blacklist"` and `locations = var.geo_blocked_countries`, default
`["RU", "IR", "KP"]`. Checkov's `CKV_AWS_374` skip is removed.

The list stays short, and each entry is justified by threat, not region. Add a country only
with a reason, ideally evidence from WAF logs.

## Consequences

- Requests from those countries get CloudFront's own 403 before WAF, the CloudFront Functions or
  the API run. There is still no 403 error mapping.
- Ordinary readers in those countries are blocked too.
- It's not a security boundary: VPNs, proxies and foreign cloud hosts get around it, and
  CloudFront's IP-to-country data misclassifies some addresses.
- It covers the whole distribution only. `auth.<domain>` (Cognito's own CloudFront), the
  AgentCore WebSocket and pre-signed S3 POSTs aren't covered, but each needs a session or ticket
  from the site.

## Alternatives considered

- **Allowlist (e.g. GB, US, EU):** blocks most of the world from a public portfolio, which shuts
  out legitimate readers and reads as exclusionary.
- **Allowlist on `/app` and `/api` only, in a CloudFront Function via `CloudFront-Viewer-Country`:**
  stronger for the family apps, but needs that header in a policy and more edge code.
- **WAF `geo_match_statement`:** same effect, but uses a scarce rule slot.
