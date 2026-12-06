---
title: Allow only viewers from a country allowlist at the edge
summary: The CloudFront distribution uses its built-in geo restriction as an allowlist (GB, US, CA, MX, NZ, EU); other countries get 403.
status: Proposed
date: 2026-12-06
---

## Context

The site and family apps are used from the UK and the US, with travel and readers in Canada,
Mexico, New Zealand and the EU. Traffic from elsewhere is almost all
scanners and bots, which cost WAF evaluations, Lambda invocations and log noise. The Free plan
allows at most 5 WAF rules ([ADR 0002](./0002-single-cloudfront-distribution-free-plan.md)), and
3 are already used.

## Decision

`restrictions.geo_restriction` on the distribution (`terraform/cdn.tf`) with
`restriction_type = "whitelist"` and `locations = var.geo_allowed_countries`, default
GB, US, CA, MX, NZ and the 27 EU member states. Checkov's `CKV_AWS_374` skip is removed.

## Consequences

- Requests from other countries are refused with CloudFront's 403 before WAF, the CloudFront
  Functions or the API run. The 403 is CloudFront's own page; there is still no 403 error mapping.
- **Travelling outside the allowed countries blocks the site, `/app` and the iOS app's API calls.** Add the country
  to `geo_allowed_countries` (a PR, then the approved apply) or use a VPN.
- Country is from CloudFront's IP database, so VPN and proxy users appear in their exit country,
  and a few IPs are misclassified.
- Not covered: `auth.<domain>` (Cognito managed login has its own CloudFront), the browser's
  WebSocket to AgentCore, and pre-signed POSTs to S3. Each needs a session or ticket issued by the
  gated site.

## Alternatives considered

- **WAF `geo_match_statement`:** same effect, but uses a scarce rule slot and still pays for WAF
  evaluation.
- **Blocklist of abuse-heavy countries:** leaves most of the world open and needs upkeep.
- **Gate in a CloudFront Function via `CloudFront-Viewer-Country`:** could scope to `/app/*` only,
  but needs the header in a policy and more edge code to keep in sync.
