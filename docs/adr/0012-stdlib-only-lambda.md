---
title: The API Lambda uses only the standard library and boto3
summary: familyapi has no third-party runtime dependencies, so the Lambda deploys as a zip of the source with nothing to package.
status: Accepted
date: 2026-12-05
---

## Context

The API is a dozen routes doing JSON validation, DynamoDB calls, an OAuth exchange and SigV4
signing. Frameworks and HTTP clients would need packaging, layers and dependency updates.

## Decision

`api/src/familyapi` imports only the Python standard library and what the Lambda runtime ships
(boto3/botocore). Terraform zips `api/src` directly. Routing (`handler.py`), request/response helpers
(`web.py`), the OAuth flow (`urllib`) and SigV4 signing (`botocore.auth`) are hand-written and small.
Dev tools (pytest, ruff) are a uv dependency group.

## Consequences

- Deploys are trivial and cold starts small; no supply-chain surface in the runtime.
- The same package is bundled into the agent zip, so the agent and API share `KitchenStore` code.
- Hand-rolled code must be tested well (the security checks in `dispatch()` especially). Anything
  that would need a third-party library is a signal to reconsider this ADR.

## Alternatives considered

- **Powertools / FastAPI + Mangum:** nicer ergonomics, but packaging and a larger surface.
