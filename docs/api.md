---
title: HTTP API reference
summary: Every /api/* route with its request, response and errors, plus the household agent's HTTP and WebSocket protocols.
order: 4
---

Base URL: `https://zacharycorbishley.com`. All routes are served by one Lambda
(`api/src/familyapi/handler.py`, `ROUTES`). Route headings below are checked against `ROUTES` by
`api/tests/test_docs.py`, so this list is complete.

## Conventions

**Requests**

- Only reachable through CloudFront, which adds `X-Origin-Verify`. Direct calls get `403`.
- A trailing slash is ignored (`/api/me/` is `/api/me`).
- **Auth:** routes marked *session* need a valid `__Host-session` cookie (set by the sign-in flow).
  Browsers send it automatically; `fetch` needs nothing extra on the same origin.
- **Writes** (anything but GET/HEAD/OPTIONS) must send `Origin: https://zacharycorbishley.com`.
- **Bodies** are JSON with `Content-Type: application/json`. Routes that read a body reject other
  types with `415`. Unknown fields are ignored.
- IDs are UUIDs (kitchen items and shopping entries); a malformed one is `400`.

**Responses**

- JSON, `Cache-Control: no-store`. Numbers come back as JSON numbers (integers when whole).
- Errors: `{"error": "human-readable message"}`. The message is safe to show to the user.

| Status | Meaning |
| --- | --- |
| `400` | Validation failed, malformed ID or invalid JSON |
| `401` | No valid session |
| `403` | Missing `X-Origin-Verify`, or cross-origin write |
| `404` | Unknown route. **CloudFront rewrites it to the HTML 404 page**, so don't rely on a JSON body. Missing items are never 404. |
| `405` | Route exists, method doesn't |
| `409` | The item was deleted by someone else / no longer exists / proposal already used |
| `415` | Body isn't `application/json` |
| `429` | Throttled (API Gateway: 10 rps, burst 20; WAF: 1000 / 5 min / IP) |
| `500` | Unhandled error (plain API Gateway body, not JSON) |
| `502` | The assistant didn't answer |
| `503` | Assistant or uploads not configured in this environment |

## Auth

These routes are navigated to by the browser (not `fetch`) and answer with redirects or small
HTML error pages, except `POST /api/auth/native/redeem`, which is JSON. See [Auth & security](./auth-and-security.md#backend-for-frontend-session).

### `GET /api/auth/login`

No session. Starts sign-in.

| Query | |
| --- | --- |
| `return_to` | Optional. Where to land afterwards. Must match `^/app/[A-Za-z0-9/_-]*$` with no `//`, otherwise `/app/`. |

`302` to `https://auth.<domain>/oauth2/authorize` (code flow, PKCE S256, scopes
`openid email profile`), setting `__Host-oauth` (10 min) with the state, verifier and `return_to`.

### `GET /api/auth/passkey`

No session needed (the page link is only shown when signed in). Same as login, but redirects to
Cognito's `/passkeys/add` so the current device can register a passkey. Returns through the callback.

### `GET /api/auth/callback`

No session. Cognito's redirect target.

| Case | Response |
| --- | --- |
| `?code&state` valid | `302` to `return_to`; sets `__Host-session` (14 days), clears `__Host-oauth` |
| `?error=…` | `400` HTML "Sign-in cancelled" |
| no `code` and no `state` (back from passkey registration) | `302` to `return_to`, no new session |
| state mismatch / expired `__Host-oauth` | `400` HTML "Sign-in expired" |
| token exchange or claim check fails | `401` HTML "Sign-in failed" |
| user not in the `family` group | `403` HTML "Not authorized" |

### `POST /api/auth/logout`

No session needed; `Origin` must match. No body (the app bar uses a plain HTML form). `303` to
Cognito's `/logout` (which returns to `/`) and clears `__Host-session`.

### `GET /api/auth/native/login`

No session. Starts sign-in for the iOS app (`ios/`), opened in an `ASWebAuthenticationSession`.
See [ADR 0016](./adr/0016-native-app-sign-in-handoff.md).

| Query | |
| --- | --- |
| `challenge` | Required. The app's own PKCE challenge: `base64url(sha256(verifier))`, 43 characters, unpadded. Anything else is `400`. |

Same as login otherwise: the app's challenge is stored in `__Host-oauth` with the server's own
state and verifier. When it's present, a successful callback **doesn't set `__Host-session`**. It
answers `302 familyapps://auth?handoff=<token>` instead, where the token lasts 60 s and is signed
with a key derived from the session key, so it can't be used as a session. Callback errors are the
same HTML pages as for the web.

### `POST /api/auth/native/redeem`

No session; `Origin` must match. The app exchanges the handoff for a session token.

```json
{"handoff": "<from the callback URL>", "verifier": "<the app's PKCE verifier, 43-128 chars>"}
```

`200` with `{"session": "<token>", "expiresAt": 1767225600}` (Unix seconds, 14 days). The token
is the same value `__Host-session` carries; the app sends it as `Cookie: __Host-session=<token>`.
`400` for a malformed body, `401` if the handoff is expired or forged or the verifier doesn't
match the challenge.

### `GET /api/me`

Session. The signed-in member.

```json
{"sub": "…", "email": "a@example.com", "name": "Alex", "passkey": true}
```

`passkey`: whether this session signed in with a passkey; `null` if unknown (older sessions, or no
`amr` claim).

## Kitchen

Kitchen item:

| Field | Type | Rules |
| --- | --- | --- |
| `id` | UUID | Read-only |
| `name` | string | Required, ≤ 100 chars |
| `quantity` | number | 0–100000, default `1` |
| `unit` | string | ≤ 20 chars, `""` if none |
| `location` | string | `pantry` (default), `fridge`, `freezer`, `spices`, `other` |
| `expires` | string | `YYYY-MM-DD` or `""` |
| `notes` | string | ≤ 500 chars |
| `keepAtLeast` | number or `""` | Keep-stocked level, 0–100000; `""` = not tracked. Below it, the item shows as *low* in `/api/shopping/needs`. |
| `remaining` | number or `""` | Percent left in the open container, 0–100 (a half-used jar of cumin is `50`); `""` = not tracked. The last container (`quantity` ≤ 1) at 25% or less counts as *low*. |
| `updatedAt` | string | Read-only, ISO 8601 UTC (seconds) |
| `updatedBy` | string | Read-only, member's name (or email/sub) |

### `GET /api/kitchen/items`

Session. `{"items": [Item, …]}` sorted by location (pantry, fridge, freezer, spices, other) then name.

### `POST /api/kitchen/items`

Session. Body: item fields. `201` with the new item.

```json
{"name": "Milk", "quantity": 2, "unit": "L", "location": "fridge", "expires": "2026-12-12", "keepAtLeast": 1}
```

### `PUT /api/kitchen/items/{id}`

Session. **Full replace**: every field is validated and missing ones take their defaults (send the
whole item). One exception: if `remaining` is left out, the stored value is kept, so clients that
predate the field can't wipe it. Send `"remaining": ""` to clear it. `200` with the updated item; `400` bad ID; `409` if the item was deleted meanwhile.

### `DELETE /api/kitchen/items/{id}`

Session. `204`. Idempotent: deleting a missing item also returns `204`. `400` for a malformed ID.

## Shopping

Shopping entry:

| Field | Type | Rules |
| --- | --- | --- |
| `id` | UUID | Read-only |
| `name` | string | Required, ≤ 100 chars |
| `quantity` | number or `""` | Optional amount, 0–100000 |
| `unit` | string | ≤ 20 chars |
| `notes` | string | ≤ 500 chars |
| `itemId` | UUID or `""` | Linked kitchen item, for restocking |
| `checked` | boolean | Bought / ticked off |
| `addedBy`, `addedAt`, `updatedBy`, `updatedAt` | string | Read-only; timestamps ISO 8601 UTC (microseconds) |

### `GET /api/shopping/items`

Session. `{"items": [Entry, …]}`: unchecked first in the order added, then checked ones.

### `POST /api/shopping/items`

Session. Body: `name` (required), `quantity`, `unit`, `notes`, `itemId`.

- `201` with the new entry.
- `200` with the **existing** entry plus `"alreadyOnList": true` if an unchecked entry with the same
  name is already on the list. Nothing is added.

Names match ignoring case, extra spaces and a plural last word: "Apples" = "apple", "tomatoes" =
"tomato", "berries" = "berry". The other words must be the same, so "apple juice" ≠ "apples".

### `PUT /api/shopping/items/{id}`

Session. **Partial update**: send only what changes.

| Field | |
| --- | --- |
| `name`, `quantity`, `unit`, `notes`, `itemId` | As above |
| `checked` | boolean |
| `restock` | boolean. Only acts when the entry goes from unchecked to checked. |

`200` with the entry. With `restock: true` on check-off, the response also has:

- `restocked`: the kitchen item it updated or created.
- `restockedNew`: `true` if no kitchen item matched (by `itemId`, then by name), so one was created
  in the **pantry** with the entry's `name`, `unit` and `quantity` (`1` if the entry has none).

A matched item's quantity goes up by the entry's `quantity` if set, else up to the item's
`keepAtLeast`, else by 1 (capped at 100000). If it was at 0, its `remaining` is cleared, since the
container in use is now a new one. `409` if the entry was removed.

```json
{"checked": true, "restock": true}
```

### `DELETE /api/shopping/items/{id}`

Session. `204`, idempotent.

### `POST /api/shopping/clear-checked`

Session. No body needed. Deletes every checked entry. `{"removed": 3}`.

### `GET /api/shopping/needs`

Session. Everything that answers "what do we need?":

```json
{
  "out": [Item + {"onList": bool}],
  "low": [...],
  "expired": [...],
  "expiringSoon": [...],
  "onList": [Entry, …]
}
```

Each kitchen item appears in at most one bucket, the first that fits: `out` (quantity 0), `low`
(below `keepAtLeast`, or `remaining` ≤ 25 with `quantity` ≤ 1), `expired` (before today), `expiringSoon` (within 3 days). `onList` on an
item says whether an unchecked entry links to it or shares its name; the top-level `onList` is
the unchecked shopping list.

## Assistant

All assistant routes are *session* routes and take a `chatId`: a UUID the page generates once per
page load. The agent session is `<sub>-chat-<chatId hex>` (see
[Architecture](./architecture.md#household-assistant)). An invalid `chatId` is `400`.

### `POST /api/assistant/message`

Typed chat, relayed to the agent's HTTP entrypoint (25 s timeout).

| Body | |
| --- | --- |
| `chatId` | UUID, required |
| `warm` | `true` to start the agent session without a model call. Other fields are ignored. |
| `text` | ≤ 2000 chars. Required unless photos are attached (then it may be `""`). |
| `imageKeys` | Up to 5 distinct `key`s from `/api/assistant/upload-url` for **this** chat. (`imageKey`, a single key, is still accepted.) |

Responses:

- Warm-up: `{"warm": true}`.
- Message: `{"reply": "plain text"}`, plus `"proposal"` when this message changed the session's open
  draft (photos, or items mentioned while unpacking). It's also returned once the draft was applied
  or dismissed in words (`status` not `pending`), so the page can close its card:

```json
{
  "reply": "I can see milk and eggs. Add them?",
  "proposal": {
    "id": "<32 hex>",
    "status": "pending",
    "revision": 2,
    "rows": [
      {"index": 0, "rowId": "<12 hex>", "action": "add", "name": "Eggs", "quantity": 12, "unit": "", "location": "fridge", "expires": "", "note": ""},
      {"index": 1, "rowId": "<12 hex>", "action": "increase", "itemId": "<uuid>", "name": "Milk", "quantity": 1, "unit": "L", "location": "fridge", "current": 1, "note": ""}
    ]
  }
}
```

Row `action`s: `add` (new item, `quantity` = starting amount), `increase` / `decrease` (existing
item, `quantity` = change, never below 0), `remove` (delete the item; no `quantity`).

The session has one open draft ([ADR 0019](./adr/0019-one-open-draft-per-session.md)): the same `id`
comes back as it grows, with a higher `revision`. `index` is the row's position in this revision;
`rowId` stays the same for a row across revisions.

Errors: `400` validation; `502` if the agent errored or didn't answer (the message says why when it can).

### `POST /api/assistant/apply`

Apply or dismiss a proposal from its card. Runs in the agent session through `KitchenStore`
with **no model call**, and is recorded in the conversation.

| Body | |
| --- | --- |
| `chatId` | UUID |
| `proposalId` | The proposal's `id` (32 hex chars) |
| `revision` | Optional: the `revision` the card showed. If the draft changed since, nothing is applied (`409`, "changed since you opened it"). |
| `rows` | Rows to apply (≤ 50): `[{"index": 0, ...edits}]`. Rows left out are skipped. Editable: `name`, `quantity`, `unit`, `location` for `add`; `quantity` for `increase` / `decrease`. |
| `dismiss` | `true` to apply nothing |

```json
{"applied": ["added Eggs (12, fridge)", "Milk: 1 L → 2 L"], "failed": [], "skipped": []}
```

Each proposal applies **once**. `409` if it was already applied or dismissed, it changed since
`revision`, or the agent session expired ("Send the photos or items again").

### `POST /api/assistant/upload-url`

Body: `{"chatId": "<uuid>"}`. Returns an S3 pre-signed POST for one photo:

```json
{"url": "https://<uploads bucket>.s3.amazonaws.com/", "fields": {"key": "…", "Content-Type": "image/jpeg", "…": "…"}, "key": "uploads/<session>/<32 hex>.jpg", "maxBytes": 4194304}
```

POST `multipart/form-data` to `url` with every `fields` entry, then the file as `file` (last).
Valid 120 s; JPEG only, 1 B to 4 MB. The browser re-encodes to JPEG (max 1600 px) first. Then pass
`key` in `imageKeys`. `503` if uploads aren't configured.

### `POST /api/assistant/connect`

Body: `{"chatId": "<uuid>", "voice"?: "amy"}`. `voice` is a Nova 2 Sonic voice ID from `VOICES` in
`familyapi/assistant.py` (`400` for any other); omit it for the agent's default (`VOICE_ID`). Returns a
WebSocket URL for voice chat:

```json
{"url": "wss://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/…/ws?…X-Amz-Signature=…", "expiresIn": 60}
```

Open it within 60 s. It's SigV4 pre-signed and carries the session ID and a 120 s ticket; see the
[WebSocket protocol](#agent-websocket-protocol). `503` if the agent isn't configured.

## Agent HTTP entrypoint

Not public: only the API Lambda calls it, via `InvokeAgentRuntime`
(`POST https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/<arn>/invocations?qualifier=DEFAULT`,
SigV4). `handle_text` in `agent/src/household_agent/main.py`.

| Header | |
| --- | --- |
| `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id` | `<sub>-chat-<chatId hex>` |
| `X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket` | `sign({sub, name, conv, voice?}, session_key, 120 s)`; `conv` must equal the session ID; `voice` only matters for voice chat |

| Payload | Result |
| --- | --- |
| `{"warm": true}` | `{"warm": true}` |
| `{"text": "…", "imageKeys": [...]}` | `{"reply": "…", "proposal"?: {...}}` |
| `{"apply": {"proposalId", "rows", "dismiss", "revision"?}}` | `{"applied": {"applied": [], "failed": [], "skipped": []}}` |
| anything invalid | `{"error": "…"}` (`"unauthorized"` for a bad ticket or someone else's photo) |

## Agent WebSocket protocol

`wss://…/ws` from `/api/assistant/connect`. JSON text frames
(`agent/src/household_agent/protocol.py`). If the ticket is missing, invalid or for another
session, the server closes with code **`4401`** before accepting.

**Client → agent**

| Frame | |
| --- | --- |
| `{"type": "audio", "data": "<base64>"}` | PCM16 mono 16 kHz. Even byte length, ≤ 64 KB; the page sends 640-sample (40 ms) frames. |
| `{"type": "text", "text": "…"}` | Typed into the voice conversation, ≤ 2000 chars |
| `{"type": "stop"}` | End the conversation |

**Agent → client**

| Frame | |
| --- | --- |
| `{"type": "audio", "data": "<base64>", "rate": 24000}` | PCM16 speech to play |
| `{"type": "transcript", "role": "user"\|"assistant", "id": "…", "text": "…", "final": bool}` | Partial (`final: false`) and final transcripts; same `id` = same utterance |
| `{"type": "tool", "names": ["household_manager"]}` | The voice model is calling the manager |
| `{"type": "proposal", "proposal": {...}}` | A spoken request changed the open draft; same shape as `POST /api/assistant/message`'s `proposal` |
| `{"type": "interrupted"}` | Barge-in: drop queued playback |
| `{"type": "status", "text": "…"}` | E.g. `"reconnecting voice"`, `"ended after a quiet spell"` |
| `{"type": "error", "text": "…"}` | A bad client frame; the connection stays open |

The server ends the call after `IDLE_TIMEOUT_S` (120 s) with nobody speaking or typing.
