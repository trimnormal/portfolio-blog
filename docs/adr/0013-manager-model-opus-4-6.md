---
title: The household manager runs on Claude Opus 4.6 until newer models have quota
summary: Use us.anthropic.claude-opus-4-6-v1 with adaptive thinking and effort low, switchable through MANAGER_MODEL_ID in terraform/agent.tf.
status: Accepted
date: 2026-12-05
---

## Context

The manager needs strong tool use and vision (photos). This account's Bedrock quota is **0 for
Claude models newer than 4.6** until an AWS support case raises it. Voice turns also need low latency.

## Decision

- `MANAGER_MODEL_ID = us.anthropic.claude-opus-4-6-v1` (cross-region inference profile), set in
  `terraform/agent.tf` (`local.manager_model_id`). IAM already allows `claude-opus-5-5` too.
- Opus 4.6 needs `thinking: {type: "adaptive"}` sent explicitly. `MANAGER_EFFORT = low`
  keeps spoken turns quick.
- Voice uses Amazon Nova Sonic (`amazon.nova-2-5-sonic`), with the manager as its only tool.

## Consequences

- Moving to a newer model is a one-line Terraform change once quota exists; supersede this ADR then.
- `low` effort trades some reasoning depth for latency; raise it if answers lag in quality.

## Alternatives considered

- **A smaller Claude model for speed:** possible; revisit if voice latency becomes the problem rather than quality.
- **Nova Sonic for everything:** it's tuned for speech and turn-taking; keeping it as the voice layer and delegating the data work to a separate manager kept each prompt simple.
