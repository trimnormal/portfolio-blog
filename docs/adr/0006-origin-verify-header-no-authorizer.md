---
title: Secret origin header and in-Lambda checks instead of an API Gateway authorizer
summary: CloudFront adds X-Origin-Verify; the Lambda router enforces it plus Origin, JSON-only bodies and the session cookie, with no API Gateway authorizer.
status: Accepted
date: 2026-12-05
---

## Context

API Gateway HTTP APIs always have a public `execute-api` URL, which would skip WAF and the edge.
Its JWT authorizer would need Cognito tokens in the browser, which [ADR 0003](./0003-bff-session-cookie.md)
avoids. A Lambda authorizer is an extra invocation per request just to check an HMAC.

## Decision

- CloudFront adds a Terraform-generated secret header `X-Origin-Verify` to `/api/*` origin
  requests. `dispatch()` in `handler.py` rejects anything without it (constant-time compare) with 403.
- The same router then enforces, before any handler: route and method, `Origin` equals the site
  for non-safe methods (CSRF), and the session cookie for `auth=True` routes. Handlers read bodies
  with `req.json()`, which requires `application/json` (415 otherwise).
- The route is `ANY /api/{proxy+}` with no authorizer (Checkov `CKV_AWS_309` skipped with this reason).

## Consequences

- All security checks are in one place, unit-tested (`api/tests/`) and identical for every route.
  New routes are declared in `ROUTES` with `auth=True` by default.
- The origin secret is in Terraform state and the Lambda's SSM parameter; rotate with
  `terraform apply -replace=random_password.origin_verify`.
- Unauthenticated junk still invokes the Lambda (cheap, and throttled at 10 rps).

## Alternatives considered

- **Disable the default `execute-api` endpoint:** CloudFront would then need a custom API domain, which is just as reachable directly, so the header check would still be needed.
- **JWT authorizer:** can't read the HttpOnly session cookie, and would need Cognito tokens in the browser.
- **Lambda authorizer:** doubles invocations for no extra assurance.
