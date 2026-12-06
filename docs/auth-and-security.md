---
title: Auth & security
summary: Sign-in, the session cookie and edge gate, API request checks, agent tickets, response headers, CI permissions and privacy rules.
order: 2
---

Auth and security are one section because they interlock: the session key that signs cookies
also gates `/app/*` at the edge and signs agent tickets, and the API's CSRF defence depends on the
cookie's `SameSite` and the CSP.

## Threat model in one paragraph

The family apps hold a household's inventory, shopping list and (briefly) photos. The things to
prevent are: strangers reading or changing that data, a family member's session being stolen or
ridden (XSS, CSRF), bypassing CloudFront/WAF to hit the API or buckets directly, and leaking
secrets or personal data through this **public** repo or its **public** CI logs. Availability
attacks are bounded by WAF and API Gateway throttling plus budget alerts, not engineered against.

## Sign-in (Cognito)

`terraform/auth.tf`. See [ADR 0004](./adr/0004-passkeys-and-email-codes.md).

- User pool on the **Essentials** tier (needed for passkeys and passwordless email codes),
  managed login at `auth.<domain>`.
- Members sign in with a **passkey** (`user_verification = "required"`, relying party
  `auth.<domain>`) or an **emailed one-time code** sent through SES. No passwords in use, MFA off
  (a user-verified passkey is already two factors).
- **No self sign-up** (`allow_admin_create_user_only`). Accounts come from
  `scripts/add-family-member.sh`, which also adds them to the `family` group. The API refuses
  anyone not in that group, even with a valid Cognito login.
- SES is in sandbox, so it only emails verified addresses; the script triggers verification.
- App client: authorization code flow only, scopes `openid email profile`, one callback URL
  (`https://<domain>/api/auth/callback`), ID/access tokens valid 60 min, refresh 1 day. The tokens
  are only used once, in the callback, so these lifetimes don't affect sessions.
- Passkeys are per ecosystem (iCloud Keychain vs Google Password Manager); each device adds its own
  through `/api/auth/passkey`. `/api/me` reports whether this session signed in with one (from the
  ID token's `amr` claim: `swk`/`hwk`), and the app bar shows it.

## Backend-for-Frontend session

`api/src/familyapi/auth.py`, `session.py`. See [ADR 0003](./adr/0003-bff-session-cookie.md).

```
GET /app/kitchen/ ── app-gate: no cookie ──> 302 /api/auth/login?return_to=/app/kitchen/
GET /api/auth/login ──> 302 auth.<domain>/oauth2/authorize?…&state&code_challenge(S256)
                        Set-Cookie: __Host-oauth = sign({state, verifier, return_to}, 10 min)
   … passkey or email code at Cognito …
GET /api/auth/callback?code&state
   1. verify __Host-oauth, constant-time compare state
   2. POST /oauth2/token with code + PKCE verifier + client secret (Basic auth), server-side
   3. check ID token iss / aud / token_use / exp, require cognito:groups ∋ "family"
   4. Set-Cookie: __Host-session = sign({sub, email, name, passkey?}, 14 days); clear __Host-oauth
   5. 302 return_to (only /app/… paths: no open redirect)
```

- **Tokens never reach browser JS.** The browser only ever holds our own HttpOnly cookie.
- The ID token's signature isn't verified: it came straight from Cognito's token endpoint over TLS,
  authenticated with our client secret, which OIDC Core 3.1.3.7 allows. The claims are still checked.
- **Cookie format:** `hex(json payload) + "." + hex(HMAC-SHA256(session_key, hex payload))`. The
  payload carries `exp`; JSON is ASCII-only so the edge can hex-decode it byte by byte.
- **Cookie attributes:** `__Host-` prefix (forces `Secure`, `Path=/`, no `Domain`), `HttpOnly`,
  `SameSite=Lax`, `Max-Age` 14 days. There's no server-side session store and no refresh: after
  14 days you sign in again.
- **Logout** (`POST /api/auth/logout`) clears the cookie and 303s to Cognito's `/logout`. A copied
  cookie stays valid until it expires; to revoke **everyone**, rotate the key (below).

### Native app (iOS)

The iOS app (`ios/`) can't read an HttpOnly cookie from a browser sheet, and it can't do the code
exchange itself (the client is confidential). It uses the same flow with a handoff at the end
([ADR 0016](./adr/0016-native-app-sign-in-handoff.md)):

```
app: verifier (random), challenge = b64url(sha256(verifier))
ASWebAuthenticationSession ──> GET /api/auth/native/login?challenge=…
   __Host-oauth = sign({state, verifier, return_to, native_challenge}, 10 min)
   … same Cognito sign-in and callback checks …
GET /api/auth/callback ──> 302 familyapps://auth?handoff=sign({user, challenge}, handoff_key, 60 s)
app: POST /api/auth/native/redeem {handoff, verifier} ──> {session, expiresAt}
app: Keychain; every request sends Cookie: __Host-session=<session> and Origin
```

- `handoff_key = HMAC-SHA256(session_key, "native-handoff")`, so a handoff token never verifies as
  a session, at the API or at the edge.
- A custom URL scheme can be claimed by another app, but a stolen handoff is useless without the
  verifier, which never leaves the app.
- Same 14-day token, same revocation (rotate the session key), same `family` group check.

### The edge gate

`terraform/cf-functions/app-gate.js` verifies the same cookie on every `/app/*` request.
CloudFront Functions can do HMAC but not RS256, which is why the session is our own HMAC cookie
rather than a Cognito JWT. **The format is implemented twice**, in Python and JS:
`api/tests/test_edge_compat.py` runs the real JS in Node against Python-signed cookies, so keep the
two in sync and let that test tell you if they drift.

The gate only protects the page shells. Every API call re-verifies the cookie, so a page leaking
through the CDN would expose no data.

## API request checks

Every request goes through `dispatch()` in `api/src/familyapi/handler.py` before any handler:

| Check | Failure | Why |
| --- | --- | --- |
| `X-Origin-Verify` equals the secret CloudFront adds (constant-time) | 403 | The raw `execute-api` URL can't be used to skip WAF and the edge ([ADR 0006](./adr/0006-origin-verify-header-no-authorizer.md)). |
| Route exists / method allowed | 404 / 405 | |
| Non-GET/HEAD/OPTIONS: `Origin` must equal `https://<domain>` | 403 | CSRF, on top of `SameSite=Lax`. |
| `auth=True` routes: valid `__Host-session` | 401 | |
| Bodies parsed with `req.json()`: `Content-Type: application/json` | 415 | A cross-site HTML form can't send JSON without a CORS preflight. |

Other API behaviour that matters for security:

- Responses carry `Cache-Control: no-store`.
- Errors are `{"error": "..."}`. Unhandled exceptions log only method and path, then re-raise
  (API Gateway returns a bare 500).
- The access log line has method, path, status and user `sub`: never cookies, tokens or bodies.
- Throttling: API Gateway stage 10 rps, burst 20. WAF: 1000 requests per 5 minutes per IP, site-wide.

## Household agent

- **Voice:** the browser gets a SigV4 **query-string pre-signed** `wss://` URL valid for 60 s from
  `POST /api/assistant/connect`, so it never holds AWS credentials. The URL carries
  `X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket`, an HMAC **ticket**
  `sign({sub, name, conv}, session_key, 120 s)`. SigV4 covers it, so it can't be altered, and the
  runtime verifies the HMAC again (`ticket.py`). The runtime allowlists only that custom header.
- **Typed:** the Lambda relays to `InvokeAgentRuntime` with SigV4 and the same kind of ticket.
- **Session binding:** a ticket's `conv` must equal the AgentCore session ID it's presented on
  (`context.session_id` over HTTP, `x-amzn-bedrock-agentcore-runtime-session-id` on the WebSocket).
  Session IDs embed the caller's `sub`, so one member can't drive another's session. A bad ticket
  closes the socket with code `4401`.
- **Photos:** the pre-signed POST pins the exact key `uploads/<session>/<32 hex>.jpg`,
  `Content-Type: image/jpeg`, and 1 B to 4 MB, valid 120 s. The bucket's CORS allows only our
  origin. Both the API and the agent refuse keys outside the caller's session. The agent checks
  the bytes really are JPEG and strips APP1 (EXIF/XMP, including GPS) before the model sees them,
  even though the browser's canvas re-encode already dropped it. Objects expire after 7 days.
- **Writes from photos need a human:** the manager can only *propose* changes from a photo; they
  apply once, after the family member confirms. Deletes need a second, confirmed request.
- **Cost bounds:** idle watchdog (120 s), AgentCore idle session timeout (300 s) and max lifetime (1 h).

## Response headers

Set by `terraform/cf-functions/viewer-response.js` on every response (the Free plan has no custom
response-headers policies). See [ADR 0005](./adr/0005-strict-csp-no-inline.md).

| Header | Value |
| --- | --- |
| `Strict-Transport-Security` | `max-age=63072000; includeSubDomains` |
| `Content-Security-Policy` | `default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; form-action 'self' https://auth.<domain>; frame-ancestors 'none'; base-uri 'self'; object-src 'none'; upgrade-insecure-requests` |
| `/app/*` additions | `img-src … blob:`, `connect-src … wss://bedrock-agentcore.us-east-1.amazonaws.com <uploads bucket origin>` |
| `Permissions-Policy` | `camera=(), microphone=()` (`microphone=(self)` on `/app/*`), `geolocation=(), interest-cohort=()` |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Cross-Origin-Opener-Policy` | `same-origin` |

`'wasm-unsafe-eval'` is for Pagefind's WebAssembly search. Rules that follow from the CSP:

- No inline `<script>` or `<style>`, and no `style=` attributes. JS lives in `site/public/js/` and
  is loaded with `<script is:inline src=...>`; Astro uses `inlineStylesheets: 'never'`; Markdown
  syntax highlighting is off (Shiki emits `style=`). CI greps `dist/` and fails on any of these.
- Put user-provided text in the DOM with `textContent`, never `innerHTML`.

**TLS:** viewers need TLS 1.3 (`TLSv1.3_2025`), which gives hybrid post-quantum key exchange
(X25519MLKEM768) ([ADR 0015](./adr/0015-tls-1-3-only.md)).

**Geo restriction:** the distribution only serves viewers in `geo_allowed_countries` (GB, US, CA,
MX, NZ and the 27 EU member states by default, `terraform/variables.tf`); everyone else gets CloudFront's 403 before WAF or any function
runs ([ADR 0017](./adr/0017-geo-allowlist.md)). It doesn't cover `auth.<domain>`, the AgentCore
WebSocket or pre-signed S3 uploads, which all need a session from the gated site anyway.

## Infrastructure

- Buckets are private with all Block Public Access settings on and `BucketOwnerEnforced`. The site
  bucket is readable only by this distribution through OAC.
- DynamoDB: point-in-time recovery and deletion protection on.
- Least-privilege IAM per workload: the API role and agent role get only their table, their
  `uploads/*` prefix, the one SSM parameter and (agent) the specific Bedrock models.
- **Secrets** (session key, Cognito client secret, origin-verify value) are generated by Terraform
  (`random_password`) and stored in the SSM SecureString `/family-apps/api-secrets`. The session key
  is also templated into `app-gate.js`. They therefore live in Terraform state, which is why CI
  never gives PR code AWS access.
- **Checkov** runs on `terraform/**` and fails on any finding. Accepted findings are skipped inline
  with a reason (`#checkov:skip=<ID>:<reason>`).

## CI and deploy permissions

See [Build & deployment](./build-and-deploy.md) and [ADR 0011](./adr/0011-ci-no-credentials-on-prs.md).

| Role | Trusted by | Can |
| --- | --- | --- |
| *(none)* | `ci.yml` on PRs and `main` | Tests, lint, build, `terraform validate`. No AWS at all. |
| `github-terraform-plan` | environment `terraform-plan` | `ReadOnlyAccess` + state read/lock, with **explicit denies** on photos (`s3:GetObject` on uploads), household items (DynamoDB reads) and family accounts (Cognito user listing). |
| `github-terraform-apply` | environment `production` (needs your approval) | `AdministratorAccess`. The control is the approval gate and main-only trust. |
| `github-deploy-portfolio-blog` (`AWS_DEPLOY_ROLE_ARN`) | `ref:refs/heads/main` (used by `deploy.yml`) | List/get/put/delete in the site bucket, create/get invalidations on the distribution. Nothing else. |

OIDC trust pins the **immutable** owner and repo IDs plus the environment or branch
(`repo:<owner>@<id>/<repo>@<id>:environment:<name>` or `…:ref:refs/heads/main`), so a renamed or recreated repo can't assume
the roles. `main` is protected for admins too: PRs only, required `ci` checks, branch up to date,
no force-push.

## Privacy (public repo)

- Commit as `110256975+trimnormal@users.noreply.github.com`. Never commit personal or family email
  addresses or AWS account IDs; Terraform reads the account from `data.aws_caller_identity`.
- Strip EXIF from committed images (phone photos carry GPS). `sharp` drops metadata by default;
  use `.rotate()` to bake in orientation.
- Workflow logs are public: deploy settings are Actions **secrets** (masked), the account ID is
  masked, plans are never uploaded as artifacts, and scripts don't echo AWS identifiers.

## Runbook

| Task | How |
| --- | --- |
| Sign everyone out (rotate the session key) | `cd terraform && terraform apply -replace=random_password.session_key`. Also invalidates agent tickets. Do it from up-to-date `main`. |
| Remove a family member | Remove them from the `family` group or delete the Cognito user. Their existing cookie stays valid up to 14 days unless you also rotate the session key. |
| Rotate the origin-verify secret | `terraform apply -replace=random_password.origin_verify` (CloudFront and the Lambda update in the same apply; expect a brief window of 403s). |
| See why a sign-in failed | CloudWatch `/aws/lambda/family-api`, `event = auth_callback_failed` (`reason`: `cognito_error`, `state_mismatch`, `missing_or_expired_tx`, `exchange_failed`, `not_in_group`). |
