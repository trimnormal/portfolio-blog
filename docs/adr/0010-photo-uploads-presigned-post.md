---
title: Photo uploads go straight to S3 with a pinned pre-signed POST
summary: The browser uploads re-encoded JPEGs directly to a private bucket under a key the API chooses; the agent re-checks and strips metadata.
status: Accepted
date: 2026-12-05
---

## Context

Family members share photos of groceries or the fridge for the assistant to read. CloudFront's
managed WAF rules block request bodies over 8 KB, so photos can't go through `/api/*`. Phone
photos also carry GPS coordinates.

## Decision

- `POST /api/assistant/upload-url` returns an S3 **pre-signed POST** whose policy pins the exact
  key `uploads/<session>/<32 hex>.jpg`, `Content-Type: image/jpeg` and 1 B to 4 MB, valid 120 s.
- The browser re-encodes through a canvas (max 1600 px, drops EXIF), then POSTs to the bucket.
  Bucket CORS allows only our origin; objects expire after 7 days.
- Up to 5 photos per message. The API and the agent accept only keys under the caller's own session.
- The agent (`photos.py`) re-checks that the bytes are JPEG and strips APP1 (EXIF/XMP) before the
  model sees them, because nothing forces a client to re-encode.
- The manager only **proposes** changes from photos; they apply once, after confirmation.

## Consequences

- The uploads bucket origin is in `/app/*`'s `connect-src`.
- Photos live at most 7 days and only in a private bucket; Terraform's CI plan role is explicitly denied reading them.
- A proposal's lifetime is the agent session's: if it expires, send the photos again.

## Alternatives considered

- **Raise or exempt the WAF body-size rule:** the Free plan's rule limits make path exceptions impossible.
- **Base64 photos through the WebSocket:** no size control, and the voice path isn't always open.
