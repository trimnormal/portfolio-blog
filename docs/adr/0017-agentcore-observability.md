---
title: Trace the household agent with ADOT and AgentCore Observability
summary: The agent runs under the AWS Distro for OpenTelemetry, with runtime traces and logs delivered through Terraform and spans kept for 14 days in the agent's own log group.
status: Proposed
date: 2026-12-06
---

## Context

Debugging the assistant meant reading stdout in the runtime log group. AgentCore Observability
(CloudWatch GenAI Observability) shows sessions, traces, model calls, tool calls and token use,
but needs four things: CloudWatch Transaction Search on for the account, ADOT in the agent,
the runtime's own trace and log deliveries, and execution-role permissions. Spans carry
prompts and tool results, which here means household inventory and family members' names.

## Decision

- Add `aws-opentelemetry-distro` to the agent and start it with
  `entry_point = ["opentelemetry-instrument", "agent_main.py"]`. AgentCore injects the
  `OTEL_*` variables; we set none except `UNIFIED_TRACES_DESTINATION_ENABLED=true`.
- `scripts/build-agent.sh` still drops `bin/`, except the `opentelemetry-instrument` launcher,
  whose shebang it rewrites to `/usr/bin/env python3` so the zip stays reproducible.
- [`terraform/observability.tf`](../../terraform/observability.tf) creates the runtime's
  vended `TRACES` → X-Ray delivery (the console's "Enable tracing") and `APPLICATION_LOGS` →
  `/aws/vendedlogs/…` delivery. It also imports the log group AgentCore creates for the runtime
  so its retention is 14 days rather than "never expire".
- Spans go to that per-runtime log group, not the shared `aws/spans`, so retention and access
  are scoped to the agent. The execution role gets `logs:PutResourcePolicy` on
  `household_agent-*` groups for this, plus `xray:GetSampling*` and `logs:DescribeLogGroups`.
- Transaction Search stays a manual, one-time console setting (account-wide, shared with
  anything else in the account).

## Consequences

- The zip grows about 9 MB (38 → 47 MB zipped).
- Household data now sits in CloudWatch Logs for 14 days (spans, `otel-rt-logs`, application
  logs with the typed request payload). The CI plan role's `ReadOnlyAccess` can read log events;
  its explicit denies cover DynamoDB items, photos and Cognito users, not logs.
- The managed log group's name includes the runtime ID. If the runtime is ever replaced, the
  group is renamed, and Terraform's create can race AgentCore's own; if it does, re-import the
  new group (`terraform import`) and apply again.
- Transaction Search indexes 1% of spans by default (X-Ray indexing rule); every span is still
  stored in the log group.
- Python's `logging.basicConfig` in `agent_main.py` becomes a no-op under ADOT, which installs its
  own root handlers at INFO first; logs still reach stdout, now with trace IDs.

## Alternatives considered

- **Codify Transaction Search** (`aws_xray_trace_segment_destination`, a logs resource policy):
  it is account-wide and was already switched on in the console, so Terraform would fight the
  console-created `XRayToLogsIngestion_*` policy.
- **Shared `aws/spans` log group:** default for older runtimes, but account-wide retention and
  access, and it mixes the agent's data with everything else.
- **Programmatic `auto_instrumentation.initialize()` in `agent_main.py`:** avoids keeping a
  console script, but the documented AgentCore path is the `opentelemetry-instrument` entry point.
