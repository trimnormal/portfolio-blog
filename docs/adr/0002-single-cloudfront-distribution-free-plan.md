---
title: One CloudFront distribution on the flat-rate Free plan
summary: Serve the site, the private apps and the API from one distribution with a private S3 origin, on CloudFront's $0 flat-rate plan.
status: Accepted
date: 2026-12-05
---

## Context

Site v1 used a public S3 website endpoint (HTTP only, bypassable), a second bucket and
distribution just to redirect the apex, legacy `forwarded_values` settings and unmanaged
resources. It cost about $0.52 a month, mostly the Route 53 hosted zone. The family apps then
needed an API and a sign-in gate on the same domain, so cookies stay first-party.

## Decision

- One distribution for apex and `www`, with three behaviors: `/api/*` → API Gateway,
  `/app/*` → S3 with the `app-gate` function, `/*` → S3.
- Private bucket with all Block Public Access on, read through Origin Access Control.
- CloudFront Functions for `www` → apex, index rewrites and security headers.
- The **flat-rate Free plan**: CloudFront, WAF, the hosted zone and its DNS queries at $0, with no overage.

## Consequences

The plan's limits shape a lot of the design:

- **Managed cache and origin-request policies only.** `/api/*` uses `Managed-CachingDisabled`
  and `Managed-AllViewerExceptHostHeader`.
- **No custom response-headers policy**, so headers are set in `viewer-response.js`
  ([ADR 0005](./0005-strict-csp-no-inline.md)).
- **At most 5 cache behaviors**, and **at most 5 WAF rules with no byte-match, regex or header
  statements.** A path-scoped WAF rule for `/api/*` made the console refuse the plan, so API
  throttling lives in the API Gateway stage (10 rps, burst 20).
- **No access logs or WAF logs** on Free (Checkov skips document this).
- **`custom_error_response` is distribution-wide.** `404 → /404.html` also rewrites API 404s, so
  the API uses 400 for malformed IDs and 409 for deleted items. A 403 mapping must never be added.
- One origin for everything keeps the session cookie `__Host-` scoped and avoids CORS for the API.

## Alternatives considered

- **Pay-as-you-go CloudFront:** removes the limits, but adds a monthly bill for a family-sized workload.
- **Separate API domain (`api.<domain>`):** needs CORS and cross-site cookies, weakening the CSRF story.
- **Amplify Hosting:** less control over headers, edge auth and the private-bucket setup.
