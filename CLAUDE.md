# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Personal site (zacharycorbishley.com) plus private family apps under `/app`. **This repo is public.**

Developer docs live in `docs/` (architecture, auth & security, build & deployment, HTTP API reference, ADRs in `docs/adr/`) and render behind sign-in at `/app/docs/`. This file is the short operational brief; the docs hold the detail and the reasoning.
- **Adding or changing an API route:** update `docs/api.md` too. `api/tests/test_docs.py` fails if its route headings and `handler.py`'s `ROUTES` disagree.
- **Significant design decision** (would surprise a future reader, constrains later work, or was expensive to discover): add an ADR from `docs/adr/_template.md`. Never rewrite an accepted ADR; supersede it.
- Docs link with repo-relative paths (`./api.md#kitchen`, `../api/src/familyapi/handler.py`); `site/src/lib/doc-links.mjs` rewrites them for the site.

## Commands

```sh
# Site (Astro): build = astro build + Pagefind search index
cd site && npm run dev            # http://localhost:4321 (drafts visible)
cd site && npm run build
node site/scripts/og-card.mjs     # regenerate the share card, then commit the PNG

# API (Python Lambda): stdlib + boto3 only, nothing to package
cd api && uv run --group dev pytest
cd api && uv run --group dev ruff check --fix . && uv run --group dev ruff format .   # lint + format (config: ruff.toml; same in agent/ with plain `uv run`)
cd api && uv run --group dev pytest tests/test_kitchen.py::test_crud_flow   # single test

# iOS app (ios/README.md): FamilyKit = all non-UI logic, testable without Xcode
cd ios/FamilyKit && swift test
cd ios && xcodegen && open FamilyApps.xcodeproj   # needs ios/Local.xcconfig (gitignored) for device signing

# Household agent (Strands BidiAgent on AgentCore Runtime)
cd agent && uv run pytest
cd agent && SESSION_KEY=dev uv run python -m household_agent.main          # local ws://localhost:8080/ws
cd agent && SESSION_KEY=dev uv run python scripts/local_client.py --text "What's in the fridge?"
cd agent && uv run python scripts/e2e_deployed.py question.wav              # 16 kHz mono WAV, via the live site

# Infra (AWS creds come from the SSO `default` profile: `aws sso login`)
scripts/build-agent.sh            # REQUIRED before terraform: produces build/agent.zip (deterministic)
cd terraform && terraform plan
uvx checkov -d terraform --framework terraform --quiet --compact   # CI fails on any finding

# Deploys: normally just merge to main (see CI below)
scripts/deploy-site.sh            # manual site deploy: build + s3 sync --delete + CloudFront invalidation
cd terraform && terraform apply   # bootstrap/emergency only; CI applies Terraform from main
scripts/add-family-member.sh email "Name"   # Cognito user + SES recipient verification
```

CI (`.github/workflows/`):
- **Lockfiles are committed** (`api/uv.lock`, `agent/uv.lock`, `site/package-lock.json`, `terraform/.terraform.lock.hcl`): update and commit them with any dependency change. CI fails on a stale one (`UV_LOCKED=1`, `npm ci`, `init -lockfile=readonly`).
- **`ci.yml`** runs on every PR and on `main`: API and agent ruff lint/format checks and tests, a site build with an inline-CSP check, and `terraform fmt`/`validate`. It has **no AWS credentials**; PR code must never get them, because the state holds secrets and the logs are public.
- **`terraform.yml`** runs on `main` for `terraform/`, `agent/`, `api/` and `scripts/build-agent.sh`:
  - The **plan** job runs in environment `terraform-plan` with role `github-terraform-plan`: `ReadOnlyAccess` plus the state lock, and **explicit denies on household data** (photos, DynamoDB items, Cognito users).
  - If the plan has changes, the **apply** job waits for **your approval** in environment `production`, then applies with `github-terraform-apply` (admin).
  - Both roles trust only `repo:<owner>@<id>/<repo>@<id>:environment:<name>`.
  - The account ID is masked in the logs, and plans are never uploaded as artifacts.
- **`deploy-site.yml`** runs after every successful `release` on `main` (`ci` green → CalVer tag → deploy), so only commits that passed CI get deployed. The footer's "Last built … from vYYYY.MM.DD" links to that release (`site/src/lib/build-info.ts`, fed `SITE_RELEASE`/`SITE_COMMIT`). **`checkov.yml`** runs on `terraform/**`.
- **`release.yml`** runs after each green `ci` run from a push to `main`: it tags the commit with a CalVer tag (`vYYYY.MM.DD`, then `.2`, `.3`… the same day) and creates a GitHub release with generated notes.
- **`main` is protected, admins included:**
  - Changes land through PRs only (0 approvals needed).
  - The `ci` checks `api`, `agent`, `site` and `terraform` must pass, and the branch must be up to date with `main`.
  - No force-pushes or deletion.
  - Push to a branch and open a PR. Never push to `main`.
- Role ARNs and other deploy settings are Actions **secrets** (`TF_PLAN_ROLE_ARN`, `TF_APPLY_ROLE_ARN`, …), so they're masked in logs.

## Architecture

One CloudFront distribution serves everything, on the **flat-rate Free plan**:

- `/*` → private S3 bucket (OAC). The `viewer-request` function handles the www→apex 301 and directory index rewrites. The `viewer-response` function sets security headers (HSTS, strict CSP).
- `/app/*` → the same bucket. The `app-gate` CloudFront Function requires a valid session cookie, otherwise it 302s to `/api/auth/login`.
- `/api/*` → API Gateway HTTP API → `api/src/familyapi` Lambda → DynamoDB single table (`pk=HOUSEHOLD#family`, `sk=KITCHEN#<uuid>` for kitchen items, `SHOP#<uuid>` for shopping list entries).
- `/app/assistant/` has two modes over one shared transcript and **one AgentCore session per page**, `<sub>-chat-<chatId>`. AgentCore routes a session ID to the same microVM, so typing and voice share one `HouseholdManager` (`session_manager` in `main.py`). Its history is shared, and requests are tagged `[typed]` or `[spoken]`. A lock serializes the two modes.
  - **Typed messages** go to `POST /api/assistant/message`. The Lambda relays them with SigV4 to the runtime's HTTP entrypoint (`handle_text`), and the reply comes back as text.
  - The page sends `{"warm": true}` on load, when it becomes visible again, and every 4 minutes for up to 20 minutes after the last activity. The session is therefore warm before the first message, and **Start voice chat connects in about 0.6 s instead of about 5 s**.
  - When voice starts, Nova gets the session's recent typed exchanges as history (`recent_exchanges`). Its prompt tells it to pass follow-ups to the manager.
  - **Photos (`uploads.tf`):** uploads can't go through CloudFront, because the managed WAF rules block bodies over 8 KB.
    - `POST /api/assistant/upload-url` returns an S3 **pre-signed POST** whose policy pins the key `uploads/<session>/<hex>.jpg`, `Content-Type: image/jpeg` and 4 MB.
    - The browser re-encodes photos through a canvas (max 1600 px; drops EXIF/GPS), then POSTs straight to the bucket (CORS allows our origin only; objects expire after 7 days).
    - The agent accepts only keys under the caller's session, checks the bytes are really JPEG (S3 can't), and strips APP1/EXIF (`photos.py`).
    - Up to **5 photos per message** (`imageKeys`; the older single `imageKey` still works). They're uploaded in parallel and sent to the manager in one turn.
    - **Proposals (`proposals.py`, [ADR 0019](docs/adr/0019-one-open-draft-per-session.md)):** the manager never writes straight from a photo.
      - Each session has **one open draft**. `propose_changes` adds rows of add / increase / decrease / remove, checked against the inventory; rows matching one already there merge (quantities add). Photos, typing and voice all feed the same draft; `revise_proposal` edits or drops rows.
      - Typed replies carry the draft, and spoken changes push a `proposal` WebSocket frame. The page renders it as a card with a checkbox and editable fields per row, replacing the previous card and keeping the person's edits by `rowId`. Every change bumps `revision`; Apply sends the revision it showed and is refused if the draft changed since.
      - **Apply/Dismiss** goes to `POST /api/assistant/apply`, which the agent runs through `KitchenStore` with **no model call**. It's recorded in the shared conversation, so follow-ups and voice know about it.
      - A confirmation in words ("yes, skip the pickles"), typed or spoken, goes through `apply_proposal`.
      - **Each proposal applies once** (`status` is set before writing), so the card and words can't double-count. The draft lives in the agent session: an expired session means sending the photos again.
    - `view_latest_photo` lets voice requests use the last shared photos.
  - Tickets carry the session ID they were issued for and are refused on any other session, over HTTP (`context.session_id`) and WebSocket (`x-amzn-bedrock-agentcore-runtime-session-id`) alike.
  - **Voice chat** is described below. The browser opens a WebSocket **directly to AgentCore Runtime** (`agent/`, zip-deployed). Flow:
  1. `POST /api/assistant/connect` (`familyapi/assistant.py`) signs a 60 s SigV4 query-string `wss://` URL with botocore. It carries `X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket`, an HMAC ticket made with the session key and covered by the SigV4 signature; the runtime allowlists that header.
  2. `household_agent/main.py` verifies the ticket and runs a Strands `BidiAgent` on Nova Sonic.
  3. Nova's single tool, `household_manager`, delegates to a Claude agent (`manager.py`, Bedrock, effort `low`). Its kitchen tools wrap `familyapi.kitchen.KitchenStore`, the same code the HTTP API uses.
- `auth.<domain>` → Cognito managed login: passkeys plus email OTP sent through SES, no self sign-up, `family` group required.

### Auth (Backend-for-Frontend pattern)

The Lambda does the OAuth code + PKCE exchange server-side, using the client secret. It then issues its own `__Host-session` cookie: `hex(json).hex(hmac_sha256)`. Browser JS never sees tokens.

- **The cookie format is implemented twice**: `api/src/familyapi/session.py` and `terraform/cf-functions/app-gate.js` (CloudFront Functions can do HMAC but not RS256). Keep them in sync. `api/tests/test_edge_compat.py` runs the real JS in Node against Python-signed cookies.
- Shared secrets (session key, Cognito client secret, CloudFront origin-verify header value) are generated by Terraform. They're stored in the SSM SecureString `/family-apps/api-secrets`, and the session key is also templated into `app-gate.js`. To sign everyone out: `terraform apply -replace=random_password.session_key`.
- Every API request must carry CloudFront's `X-Origin-Verify` header. Non-GET requests must have `Origin` equal to the site origin and a JSON body. Routes are declared in `handler.py`'s `ROUTES`.

## Constraints that aren't obvious from the code

- **CloudFront Free plan limits:**
  - Managed cache and origin-request policies only.
  - No custom response-headers policy, which is why headers are set in a CloudFront Function.
  - At most 5 cache behaviors.
  - At most 5 WAF rules, with no byte-match, regex or header statements. The console refused the plan until a path-scoped rule was removed, so API throttling lives in the API Gateway stage instead.
- **`custom_error_response` is distribution-wide**: `404 → /404.html` also rewrites API 404s. The API therefore uses 400 for bad IDs and 409 for deleted items. Never add a 403 mapping, or the API's 403s become HTML.
- **Strict CSP**: `script-src 'self'` and `style-src 'self'`.
  - No inline scripts or styles anywhere. JS lives in `site/public/js/` and is loaded with `<script is:inline src=...>`.
  - Markdown syntax highlighting is off, because Shiki emits `style=` attributes.
  - Astro is set to `inlineStylesheets: 'never'`.
  - Build user-provided text with `textContent`, never `innerHTML`.
- **TLS 1.3 only** (`TLSv1.3_2025`), so connections get hybrid post-quantum key exchange.
- **`deploy-site.sh` mirrors `dist/` with `--delete`**. It refuses to deploy if key outputs are missing. Deploying a branch without `/app` pages deletes them from the live site.
- **In Astro layouts, read files with `process.cwd()`**, not `import.meta.url`. The latter points into the bundle at build time and once broke a deploy.
- **Terraform state is shared** (`s3://zc-portfolio-app-tf-state/portfolio-blog/terraform.tfstate`). Planning from a branch that lacks resources shows them as destroys. CI applies only from `main`. Locally, plan from up-to-date `main`, and don't apply from feature branches.
- **GitHub OIDC trust is pinned to immutable IDs** (`github_owner_id` / `github_repo_id` in `terraform.tfvars`). Recreating the repo changes the repo ID.
- **SES is in sandbox mode**: Cognito can only email verified addresses. `add-family-member.sh` triggers that verification.
- **Nova Sonic only ends a turn while audio is streaming.** The agent feeds it silence whenever the browser isn't sending mic audio, which is what makes typed input work. An idle watchdog ends quiet conversations (`IDLE_TIMEOUT_S`) so open tabs stop billing.
- **Bedrock IAM:** `InvokeModelWithBidirectionalStream` is authorized by `bedrock:InvokeModel` (there is no separate action).
- **This account's Bedrock quota is 0 for Claude models newer than 4.6** (needs an AWS support case). The manager uses `us.anthropic.claude-opus-4-6-v1`; switch with `MANAGER_MODEL_ID` in `terraform/agent.tf`. Opus 4.6 needs `thinking: {type: "adaptive"}` sent explicitly.
- **CSP is per path:** only `/app/*` gets `connect-src … wss://bedrock-agentcore.us-east-1.amazonaws.com` and `microphone=(self)`, set in `viewer-response.js` by request URI.
- **Browser audio:** capture runs at the native rate and the worklet resamples to 16 kHz PCM16 in 640-sample frames. Playback runs in its own 24 kHz `AudioContext`, because Firefox can't connect nodes across sample rates. The mic is gated while the assistant speaks unless "headphones" is checked.
- **Passkeys are per ecosystem**: iCloud Keychain vs Google Password Manager. Each device registers its own via `/api/auth/passkey`.

## Privacy (public repo)

- Commit as `110256975+trimnormal@users.noreply.github.com`. Never commit personal email addresses, family members' emails, or AWS account IDs. Terraform reads the account ID from `data.aws_caller_identity`.
- Strip EXIF metadata from images before committing. Phone photos carry GPS coordinates. `sharp` drops metadata by default; use `.rotate()` to bake in the orientation.
- Workflow logs are public. Deploy settings are Actions **secrets** (masked), not variables. Don't echo AWS identifiers in scripts.
- Accepted Checkov findings are documented inline as `#checkov:skip=<ID>:<reason>`.
