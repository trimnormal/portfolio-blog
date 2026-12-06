---
title: One DynamoDB table, one household partition, shared domain stores
summary: All household data lives in one on-demand table under pk=HOUSEHOLD#family, accessed only through KitchenStore and ShoppingStore.
status: Accepted
date: 2026-12-05
---

## Context

The data is small (hundreds of items), shared by the whole household, and read as whole lists.
It's written by two different front doors: the HTTP API and the household agent's tools.

## Decision

- Table `family-apps`, on-demand billing, point-in-time recovery, deletion protection.
- Keys: `pk = HOUSEHOLD#family`; `sk = KITCHEN#<uuid>` for kitchen items, `SHOP#<uuid>` for
  shopping entries. New entity types get a new `sk` prefix.
- Reads are a `Query` on the partition with `begins_with(sk, prefix)`; sorting happens in Python.
- Writes are conditional (`attribute_not_exists(sk)` / `attribute_exists(sk)`); a failed condition
  becomes HTTP 409 ("deleted by someone else").
- All access goes through `KitchenStore` / `ShoppingStore` (`api/src/familyapi/`). HTTP handlers and
  agent tools are thin wrappers, so validation and side effects (e.g. restock on check-off) are identical.

## Consequences

- No GSIs, no migrations; adding a field is a code change.
- Whole-partition reads are fine at this size. If one list grew into the thousands, it would need
  pagination in the API (the stores already page through `LastEvaluatedKey`).
- A second household would be a new `pk`, but the code hard-codes `HOUSEHOLD#family` today.
- `get()` scans the list rather than doing `GetItem`; trivial now, worth revisiting with growth.

## Alternatives considered

- **Table per entity:** more Terraform and IAM for no benefit at this scale.
- **Aurora / DSQL:** relational features aren't needed; costs more at idle.
