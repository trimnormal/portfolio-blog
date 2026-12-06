---
title: Strict CSP with no inline scripts or styles, set in a CloudFront Function
summary: script-src and style-src are 'self' only; all JS and CSS are files, enforced by a CI check, with headers set at the edge.
status: Accepted
date: 2026-12-05
---

## Context

The session cookie is HttpOnly ([ADR 0003](./0003-bff-session-cookie.md)), but XSS could still
make authenticated requests. The Free plan has no custom response-headers policy.

## Decision

- `terraform/cf-functions/viewer-response.js` sets the CSP and other headers on every response.
  `script-src 'self' 'wasm-unsafe-eval'` (Pagefind's WebAssembly) and `style-src 'self'`, no
  nonces or hashes needed because nothing is inline.
- Per-path additions: only `/app/*` gets `connect-src` for AgentCore's `wss://` endpoint and the
  uploads bucket, `img-src blob:`, and `microphone=(self)`.
- Site rules: JS lives in `site/public/js/` (loaded with `<script is:inline src>`), Astro uses
  `inlineStylesheets: 'never'`, Markdown syntax highlighting is off (Shiki emits `style=`), and user
  text goes in via `textContent`, never `innerHTML`.
- CI fails the build if any HTML in `dist/` has an inline script, a `<style>` element or a `style` attribute (see the `site` job in `.github/workflows/ci.yml`).

## Consequences

- No syntax-highlighted code blocks; plain monospace fits the 1998 look anyway.
- Every UI tweak that would be an inline style needs a class in `web1.css`; `[hidden]` must win
  over `display:flex` (`!important` in CSS).
- Third-party embeds and analytics are effectively ruled out. Intended.

## Alternatives considered

- **Nonce-based CSP:** needs per-request HTML rewriting; impossible for static files from S3.
- **Hash-based CSP:** brittle with a build that changes inline output.
