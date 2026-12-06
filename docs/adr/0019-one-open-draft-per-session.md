---
title: Every channel adds to one open draft per session
summary: A session has at most one pending proposal; photos, typing and voice all merge into it, and it applies once at a revision the person has seen.
status: Accepted
date: 2026-12-06
---

## Context

The assistant aims to be as easy and accessible as possible, and the way there is to let a family
member give it as much information as quickly as they can, in whatever mix of ways suits them:
typing, speaking, a photo, a batch of photos, and later a live camera held up to items one at a
time while unpacking. A page shares one agent session across typing and voice
([ADR 0009](./0009-one-agent-session-per-page.md)), and the manager never writes straight from a
photo ([ADR 0010](./0010-photo-uploads-presigned-post.md)).

Until now each turn produced its own proposal. That works for one photo batch, but not for
unpacking a bag of shopping across several photos while saying "also three eggs": each turn left
a separate card to apply, nothing joined them up, the same yogurt seen twice was two rows on two
cards, and voice turns produced no card at all. A camera sending a frame per item would make it
much worse.

## Decision

- **One open draft per session** (`HouseholdManager.draft`). `propose_changes` adds to it, or
  opens one if there isn't one. Once it's applied or dismissed, the next proposal starts a new one.
- **Every channel feeds it**: photos and photo batches, typed requests and spoken requests made
  while unpacking. The future camera mode will feed it too.
- **Additions merge** (`Proposal.merge`). A row matching one already in the draft adds to its
  quantity: an `add` with the same name (case-insensitive), unit, location and expiry, or the same
  action on the same existing item. A different expiry date stays a separate row. The model is told
  to pass only what's new, and corrections go through `revise_proposal` (edit or drop rows).
- **Revisions guard Apply.** Each change bumps `revision`. The card sends the revision it showed;
  if the draft changed since, Apply and Dismiss are refused ("changed since you opened it") and
  nothing is written. Spoken confirmations act on the current draft, which the model has just seen.
- **The card follows the draft.** Typed replies carry it; when a spoken request changes it, the
  agent pushes a `proposal` frame over the voice WebSocket. The page replaces the card, keeping
  each row's tick and any field the person edited (by `rowId`) unless the draft changed that value
  since.
- Unchanged: a proposal applies once (`status` set before writing), through `KitchenStore` with no
  model call, and is recorded in the conversation.

## Consequences

- Unpacking is one list from start to finish, however the items arrive, and voice gets the card.
- A draft holds at most 50 rows (the API's apply limit); past that, the model is told to apply first.
- Merging trusts the model to send only new sightings. A repeated row double-counts, though the
  person sees it on the card before applying.
- Drafts live in the agent session's memory, like the rest of the conversation: an expired session
  loses the draft.
- **Next: camera mode.** Frames are chosen in the browser (the picture held still after movement)
  and uploaded through the existing pre-signed POST path, so ADR 0010's checks apply unchanged. A
  small, fast vision model reads each frame (item, size, expiry) outside the manager's lock, so
  frames don't queue behind conversation turns, and its rows go into this draft. The manager is
  only called for what's said or typed. Frames are deleted once read: the family keeps the facts,
  not the footage. That change gets its own ADR.

## Alternatives considered

- **A separate proposal per turn (before):** fine for one photo, fragmented for unpacking, and
  voice turns had no card.
- **Write each item immediately and offer undo:** fastest, but it breaks the never-write-from-a-photo
  rule and makes misreads land in the inventory.
- **Rows addressed by `rowId` instead of index plus revision:** more robust to concurrent edits,
  but a bigger change to the apply API for a case (two people editing one page's draft) that
  doesn't happen; the revision check covers the race that does (a photo landing mid-review).
