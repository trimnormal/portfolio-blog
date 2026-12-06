---
title: Backend-for-Frontend auth with an HMAC session cookie verified at the edge
summary: The Lambda does the OAuth code exchange and issues its own HMAC-signed __Host-session cookie, which a CloudFront Function also verifies for /app/*.
status: Accepted
date: 2026-12-05
---

## Context

The family apps need sign-in in front of both the static pages (`/app/*`, served from S3) and the
API. Options for holding the session in the browser:

- Cognito tokens in JS (`localStorage`): any XSS steals them.
- Cognito JWTs in cookies: verifying RS256 at the edge needs Lambda@Edge (per-request cost, cold
  starts, logs scattered across regions). CloudFront Functions support HMAC but not RS256.

## Decision

Backend-for-Frontend: `api/src/familyapi/auth.py` runs the authorization code + PKCE flow
server-side with the client secret, checks the ID token claims and `family` group, then discards
the tokens and issues **our own** cookie:

```
__Host-session = hex(json{sub, email, name, passkey?, exp}) "." hex(HMAC-SHA256(session_key, hex payload))
                 Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=14 days
```

`terraform/cf-functions/app-gate.js` verifies the same format at the edge for `/app/*`, with the
session key templated in by Terraform. The API re-verifies on every request.

## Consequences

- Browser JS never sees a token; XSS can't exfiltrate a session (still can ride it, hence the CSP).
- Edge gating is free and fast (CloudFront Functions).
- **The format is implemented twice** (Python and JS). `api/tests/test_edge_compat.py` runs the
  real JS in Node against Python-signed cookies; any change must keep both in step.
- Stateless sessions can't be revoked individually. Revocation is all-or-nothing:
  `terraform apply -replace=random_password.session_key`. Accepted for a family-sized user base.
- No refresh: sessions last 14 days, then sign in again (passkeys make that quick).
- The session key also signs agent tickets ([ADR 0008](./0008-browser-to-agentcore-websocket.md)),
  so rotating it signs everyone out everywhere.

## Alternatives considered

- **Amplify JS / tokens in the browser:** simplest, worst XSS exposure.
- **Lambda@Edge verifying Cognito JWTs:** works, but costs more per request and is slower and heavier to deploy than a CloudFront Function.
- **Server-side session table:** revocable, but adds a DynamoDB read to every edge request, which
  CloudFront Functions can't do.
