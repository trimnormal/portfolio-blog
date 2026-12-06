---
title: Native app sign-in through a PKCE-bound handoff from the BFF callback
summary: The iOS app reuses the BFF sign-in and gets the same session token through a 60-second handoff it redeems with its own PKCE verifier.
status: Accepted
date: 2026-12-06
---

## Context

The iOS app (`ios/`) should talk to the same API as the web pages. The browser flow
([ADR 0003](./0003-bff-session-cookie.md)) ends with an HttpOnly cookie set in the browser, and
`ASWebAuthenticationSession` keeps its cookies away from the app. The app can't do the code
exchange itself either: the Cognito client is confidential and its PKCE verifier lives in the
server's `__Host-oauth` cookie. The app is installed with free Xcode provisioning, which rules
out associated domains (universal-link callbacks, native passkey APIs).

## Decision

Add two routes to `api/src/familyapi/auth.py`:

- `GET /api/auth/native/login?challenge=` starts the normal flow, storing the **app's** PKCE
  challenge in `__Host-oauth`.
- When that challenge is present, the callback skips the cookie and redirects to
  `familyapps://auth?handoff=…`: a 60 s token holding the user and the challenge, signed with a key
  derived from the session key.
- `POST /api/auth/native/redeem {handoff, verifier}` checks the verifier against the challenge and
  returns the same session token the cookie would hold. The app keeps it in the Keychain and sends
  it as `Cookie: __Host-session=…`.

## Consequences

- No Terraform change: same Cognito client, same https callback URL, same group check. Sign-in
  runs in a Safari context on `auth.<domain>`, so passkeys and email codes both work.
- Stateless, like the rest of auth. Handoffs aren't single-use, but they last 60 s and are bound to
  a verifier only the app holds.
- The derived key keeps handoff tokens from ever passing as sessions; the edge code is unchanged.
- The app has to send `Origin` itself on writes, as the CSRF check expects.

## Alternatives considered

- **A public Cognito app client plus Bearer JWTs:** a second auth path for every route and RS256
  verification in the Lambda.
- **Sign-in in a `WKWebView` and copying its cookie:** WebAuthn in a web view needs associated
  domains for `auth.<domain>`, which Cognito hosts, so passkeys wouldn't work.
- **Token straight in the redirect URL:** another app claiming the scheme would get a 14-day session.
