---
title: Voice goes browser → AgentCore directly, with a pre-signed URL and an HMAC ticket
summary: The API signs a 60-second SigV4 wss:// URL carrying a session-bound HMAC ticket; the browser streams audio straight to AgentCore Runtime.
status: Accepted
date: 2026-12-05
---

## Context

Voice chat is a long-lived, bidirectional audio stream (16 kHz up, 24 kHz down). API Gateway HTTP
APIs and Lambda can't proxy that, and routing audio through our own server would mean running one.
AgentCore Runtime supports WebSockets with SigV4 auth, but browsers mustn't hold AWS credentials or
Cognito tokens ([ADR 0003](./0003-bff-session-cookie.md)).

## Decision

1. `POST /api/assistant/connect` (session-checked like any API call) signs a **SigV4 query-string**
   URL for `InvokeAgentRuntimeWithWebSocketStream`, valid 60 s, using the Lambda's role and only botocore.
2. The URL carries `X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket`: `sign({sub, name, conv}, session_key, 120 s)`.
   SigV4 covers it, and the runtime **allowlists** that one custom header.
3. The agent (`ticket.py`, `main.py`) verifies the HMAC and that `conv` equals the session ID it
   was presented on, or closes with 4401.
4. The browser opens the socket directly; CSP allows that `wss://` origin on `/app/*` only.

## Consequences

- No audio infrastructure of our own; AgentCore scales and isolates each session in a microVM.
- Two independent checks: the SigV4 signature (only our Lambda can mint URLs) and the ticket HMAC
  (only our session key can say who's calling).
- Bypasses CloudFront and WAF for the voice stream; bounded by the 60 s URL, per-session tickets,
  the idle watchdog and AgentCore's lifetime limits.
- Nova Sonic only ends a turn while audio streams, so the agent feeds silence when the browser
  doesn't send mic audio.

## Alternatives considered

- **Cognito identity pool credentials in the browser:** puts AWS credentials in JS.
- **Our own WebSocket relay (API Gateway WebSocket API + Lambda, or a container):** extra hop,
  latency and cost, for no security gain.
