---
title: One AgentCore session per page, shared by typing and voice, warmed on load
summary: The page's chatId defines one AgentCore session; typed and spoken requests share one HouseholdManager and its history, and the page keeps it warm.
status: Accepted
date: 2026-12-05
---

## Context

The assistant page first had separate text and voice conversations. Follow-ups across modes
("and the eggs?" after typing about milk) didn't work, and starting voice took about 5 s while
AgentCore started a microVM.

## Decision

- The page generates a `chatId`; the AgentCore session ID is `<sub>-chat-<chatId hex>` for both
  `POST /api/assistant/message` (HTTP entrypoint) and the voice WebSocket.
- AgentCore routes a session ID to the same microVM, where `session_manager()` keeps **one**
  `HouseholdManager` per session (at most 50, 30 min TTL in memory). Requests are tagged
  `[typed]` or `[spoken]`; a lock serializes them.
- When voice starts, Nova gets the recent typed exchanges as history (`recent_exchanges`).
- The page sends `{"warm": true}` on load, on becoming visible, and every 4 minutes for up to
  20 minutes after the last activity. Voice now connects in about 0.6 s.

## Consequences

- Conversation state lives only in the microVM's memory. When AgentCore reclaims the session
  (300 s idle, 1 h max) the history and any pending photo proposals are gone.
- Warm-ups cost a little runtime time while a tab is open; capped at 20 minutes of inactivity.
- Session IDs embed the user's `sub`, and tickets are bound to one session, so sessions can't be shared or hijacked across users.

## Alternatives considered

- **Persist history (AgentCore Memory or DynamoDB):** more moving parts than a page-scoped chat needs.
- **Separate sessions per mode:** the original design; broke cross-mode follow-ups.
