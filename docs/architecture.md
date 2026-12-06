---
title: Architecture
summary: Request paths, components, the data model and how the household assistant fits together.
order: 1
---

## Overview

Everything is in one AWS account (`us-east-1`), managed by Terraform, behind **one CloudFront
distribution** on the flat-rate Free plan ([ADR 0002](./adr/0002-single-cloudfront-distribution-free-plan.md)).

```
                         ┌───────────────────────── CloudFront (WAF, TLS 1.3, CloudFront Functions) ─────────────────────────┐
browser ──https──>       │  /*      viewer-request (www→apex, index rewrite) ──OAC──> S3 site bucket (private)             │
                         │  /app/*  app-gate (session cookie or 302 to sign-in) ──OAC──> S3 site bucket                    │
                         │  /api/*  + X-Origin-Verify ──> API Gateway HTTP API ──> Lambda familyapi ──> DynamoDB family-apps│
                         └────────────────────────────── viewer-response: security headers + CSP ────────────────────────────┘

browser ──https──> auth.<domain>      Cognito managed login (passkeys, email codes via SES)
browser ──wss────> bedrock-agentcore  AgentCore Runtime (voice), pre-signed URL from /api/assistant/connect
browser ──https──> uploads bucket     photo uploads, pre-signed POST from /api/assistant/upload-url
```

## Components

| Component | Code | Infra | Notes |
| --- | --- | --- | --- |
| Static site | `site/` (Astro) | `terraform/site.tf`, `cdn.tf` | Blog, resume, search (Pagefind, client-side). Built to `dist/` and synced to S3. |
| Family app pages | `site/src/pages/app/`, `site/public/js/app/` | same bucket, `/app/*` behavior | Plain HTML + vanilla JS modules, no framework. |
| Edge functions | `terraform/cf-functions/*.js` | `cdn.tf` | `viewer-request`, `viewer-response`, `app-gate`. CloudFront Functions JS 2.0. |
| WAF | | `waf.tf` | AWS common + known-bad-inputs rule groups, 1000 req / 5 min / IP. |
| Geo restriction | | `cdn.tf` | CloudFront blocklist, `geo_blocked_countries` (RU, IR, KP); they get 403 ([ADR 0018](./adr/0018-geo-blocklist.md)). |
| HTTP API | `api/src/familyapi/` | `api.tf` | Python 3.13 Lambda behind API Gateway HTTP API (`ANY /api/{proxy+}`). Stdlib + boto3 only ([ADR 0012](./adr/0012-stdlib-only-lambda.md)). |
| Data | `familyapi/kitchen.py`, `shopping.py` | `api.tf` | DynamoDB `family-apps`, on-demand, PITR, deletion protection. |
| Sign-in | `familyapi/auth.py`, `session.py` | `auth.tf`, `ses.tf` | Cognito user pool (Essentials), managed login at `auth.<domain>`. |
| Household agent | `agent/src/household_agent/` | `agent.tf` | AgentCore Runtime, zip deploy (Python 3.13, arm64). Nova Sonic voice + Claude manager. |
| Photo uploads | `familyapi/assistant.py`, `agent/.../photos.py` | `uploads.tf` | Private bucket, 7-day expiry. |
| CI/CD | `.github/workflows/` | `github-oidc.tf`, `github-terraform.tf` | GitHub OIDC roles, no stored keys. |
| Cost guardrails | | `budgets.tf` | Monthly AWS Budgets alerts. |

## Request paths

### Public pages (`/*`)

1. `viewer-request` 301s `www.` to the apex, maps `/x/` to `/x/index.html` and 301s `/x` to `/x/`
   (S3 REST origins have no index documents).
2. CloudFront fetches from the private bucket with OAC (SigV4). The bucket policy only allows the
   CloudFront service principal for this distribution.
3. `viewer-response` adds HSTS, CSP and the other headers ([Auth & security](./auth-and-security.md#response-headers)).

Cache: `_astro/*` is immutable for a year (fingerprinted); everything else gets `max-age=300` and
an invalidation on every deploy.

### Family app pages (`/app/*`)

`app-gate` runs instead of `viewer-request` on this behavior. It verifies the `__Host-session`
cookie's HMAC and expiry at the edge and 302s to `/api/auth/login?return_to=<path>` if it's missing
or invalid. App pages are synced with `Cache-Control: private, no-cache`, so every load is
re-checked. Pages contain no data; it all comes from `/api/*`, which checks the cookie again.

### API (`/api/*`)

CloudFront forwards with `Managed-CachingDisabled` and `Managed-AllViewerExceptHostHeader` and
adds the secret `X-Origin-Verify` header. API Gateway throttles (10 rps, burst 20) and proxies
everything to one Lambda, whose router (`handler.py`'s `ROUTES`) runs the origin, CSRF and
session checks before any handler. See the [API reference](./api.md).

> **404s are rewritten.** `custom_error_response` maps 404 to `/404.html` for the whole
> distribution, API included. The API never returns 404 for a missing *item*: it uses 400 for a
> malformed ID and 409 for an item someone else deleted. Unknown *routes* do 404 (and come back
> as HTML). Never add a 403 mapping, or the API's 403s become HTML too.

## Data model

One DynamoDB table, `family-apps`, single-table design ([ADR 0007](./adr/0007-dynamodb-single-table.md)):

| `pk` | `sk` | Item |
| --- | --- | --- |
| `HOUSEHOLD#family` | `KITCHEN#<uuid>` | Kitchen item: `name`, `quantity`, `unit`, `location`, `expires`, `notes`, `keepAtLeast`, `remaining`, `updatedAt`, `updatedBy` |
| `HOUSEHOLD#family` | `SHOP#<uuid>` | Shopping list entry: `name`, `quantity`, `unit`, `notes`, `itemId` (linked kitchen item), `checked`, `addedBy`, `addedAt`, `updatedBy`, `updatedAt` |

Lists are a `Query` on `pk` with `begins_with(sk, ...)`. Writes are conditional
(`attribute_not_exists(sk)` on create, `attribute_exists(sk)` on update) so a concurrent delete
surfaces as 409 instead of resurrecting the item.

Domain logic lives in `KitchenStore` and `ShoppingStore`. The HTTP handlers and the agent's tools
are both thin wrappers over them, so validation and behaviour are identical by construction.

## Household assistant

`/app/assistant/` lets a family member type or talk to an agent that reads and updates the
household data. See [ADR 0008](./adr/0008-browser-to-agentcore-websocket.md) and
[ADR 0009](./adr/0009-one-agent-session-per-page.md).

```
typed:  browser ─POST /api/assistant/message─> Lambda ─SigV4 InvokeAgentRuntime─> AgentCore (handle_text)
voice:  browser ─POST /api/assistant/connect─> Lambda: pre-signed wss:// URL (60 s) + HMAC ticket
        browser ═══════════ WebSocket ═══════════════════════════════════════> AgentCore (/ws)
                                                                                  │
         one microVM per session id <sub>-chat-<chatId>:                          ▼
           Nova Sonic (BidiAgent, speech in/out) ──household_manager tool──> HouseholdManager (Claude, Bedrock)
           typed requests ──────────────────────────────────────────────────>   └─ tools ─> KitchenStore / ShoppingStore ─> DynamoDB
```

- **One AgentCore session per page.** The page makes a random `chatId`; the session ID is
  `<sub>-chat-<chatId hex>`. AgentCore pins a session ID to one microVM, so typed and spoken
  requests reach the same `HouseholdManager` (`session_manager` in `main.py`) and share its
  history. Requests are tagged `[typed]` or `[spoken]`; a lock serializes them.
- **Warm-up.** The page sends `{"warm": true}` on load, on becoming visible, and every 4 minutes
  for up to 20 minutes after the last activity. Voice then connects in about 0.6 s instead of 5 s.
- **Voice.** Nova Sonic (`amazon.nova-2-5-sonic`) handles speech and turn-taking, with one tool,
  `household_manager`, that delegates to the Claude manager. Nova only ends a turn while audio is
  streaming, so the agent feeds silence whenever the browser isn't sending mic audio. A watchdog
  ends the call after `IDLE_TIMEOUT_S` (120 s) of quiet so forgotten tabs stop billing.
- **Manager.** A Strands `Agent` on Claude via Bedrock (`MANAGER_MODEL_ID`, currently
  `us.anthropic.claude-opus-4-6-v1`, effort `low`; see [ADR 0013](./adr/0013-manager-model-opus-4-6.md)).
  Tools: kitchen list/add/update/remove, shopping list/add/check-off/remove, `kitchen_out_of`,
  `what_do_we_need`, `view_latest_photo`, `propose_changes`, `revise_proposal`, `apply_proposal`.
  Deletes need `confirmed=true` on a second request.
- **Photos.** Up to 5 per message. The browser re-encodes each through a canvas (max 1600 px,
  which drops EXIF) and POSTs it straight to the uploads bucket with a pre-signed POST
  ([ADR 0010](./adr/0010-photo-uploads-presigned-post.md)). The manager never writes straight from a
  photo: it builds a **proposal** (add / increase / decrease / remove rows checked against the
  inventory), the page renders it as an editable card, and `POST /api/assistant/apply` applies it
  once through `KitchenStore` with no model call. A session has **one open draft** that photos,
  typing and voice all add to, merging repeated items; the card follows it as it grows
  ([ADR 0019](./adr/0019-one-open-draft-per-session.md)).
- **Runtime lifecycle.** AgentCore reclaims a session after 300 s without requests and caps one at
  3600 s. Session state (history, proposals) lives in the microVM's memory only: an expired session
  means starting over (and re-sending photos).
- **Observability.** The agent runs under ADOT (`aws-opentelemetry-distro`, entry point
  `opentelemetry-instrument agent_main.py`), which traces Strands, Bedrock and DynamoDB calls into
  CloudWatch's GenAI Observability view; AgentCore injects the `OTEL_*` settings. Runtime spans
  and per-invocation application logs are vended deliveries in
  [`observability.tf`](../terraform/observability.tf). Spans land in the runtime's own log group
  (`UNIFIED_TRACES_DESTINATION_ENABLED`), not the account-wide `aws/spans`. It depends on
  **CloudWatch Transaction Search**, a one-time account setting made in the console and not in
  Terraform. See [ADR 0017](./adr/0017-agentcore-observability.md).

## Repository layout

```
site/        Astro site; app pages under src/pages/app/, browser JS in public/js/
api/         familyapi Lambda (stdlib + boto3) and its tests
agent/       household_agent for AgentCore Runtime (uv project; bundles api/src/familyapi)
terraform/   all infrastructure; cf-functions/ holds the CloudFront Functions
scripts/     build-agent.sh, deploy-site.sh, add-family-member.sh
docs/        this documentation and the ADRs
```
