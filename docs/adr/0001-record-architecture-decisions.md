---
title: Record architecture decisions
summary: Keep lightweight ADRs in docs/adr/, next to the code, rendered at /app/docs/adr/.
status: Accepted
date: 2026-12-06
---

## Context

Most of this system's design is shaped by constraints that aren't visible in the code: CloudFront
Free plan limits, Bedrock quotas, browser audio quirks, the repo being public. Until now they lived
in `CLAUDE.md`, commit messages and blog posts. That's enough to *operate* the system but not to
answer "why is it like this, and is it safe to change?".

## Decision

Record significant decisions as Architecture Decision Records (Michael Nygard's format: context,
decision, consequences) in `docs/adr/NNNN-title.md`, with YAML frontmatter (`title`, `summary`,
`status`, `date`). They're served with the rest of the developer docs at `/app/docs/adr/`.

## Consequences

- Decisions are reviewed in the same PR as the change they explain.
- Accepted ADRs are immutable; reversals are new ADRs that supersede old ones, so the history stays readable.
- `CLAUDE.md` stays the short operational brief and links here for the reasoning.

## Alternatives considered

- **Wiki or external docs tool:** drifts from the code and isn't reviewed with it.
- **Only `CLAUDE.md`:** good for constraints, too terse for trade-offs.
