# AgentCore Observability for the household agent (GenAI Observability in CloudWatch).
#
# Prerequisite, one-time per account and Region and not managed here: CloudWatch Transaction Search
# (X-Ray trace segments -> CloudWatch Logs). Enabled in the console; see docs/architecture.md.
#
# Three sources of telemetry:
#   1. The agent's own spans and logs: ADOT (aws-opentelemetry-distro, entry point
#      `opentelemetry-instrument`) -> the runtime log group below (`spans`, `otel-rt-logs` streams).
#   2. Runtime-level spans (AgentCore.Runtime.Invoke, the root of each trace): vended TRACES -> X-Ray.
#   3. Runtime application logs (one record per invocation, with session and trace IDs and the
#      request payload): vended APPLICATION_LOGS -> a /aws/vendedlogs/ group.
#
# Spans and logs carry household data (prompts, inventory, names), so keep retention short.

locals {
  agent_runtime_id = aws_bedrockagentcore_agent_runtime.household.agent_runtime_id
}

# AgentCore creates this group itself (stdout, ADOT logs, and spans with
# UNIFIED_TRACES_DESTINATION_ENABLED); adopt it to set retention, which defaults to never expire.
import {
  to = aws_cloudwatch_log_group.agent_runtime
  id = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.household.agent_runtime_id}-DEFAULT"
}

resource "aws_cloudwatch_log_group" "agent_runtime" {
  #checkov:skip=CKV_AWS_158:Default encryption is sufficient.
  #checkov:skip=CKV_AWS_338:14 days is plenty for a family app and limits how long household data is kept.
  name              = "/aws/bedrock-agentcore/runtimes/${local.agent_runtime_id}-DEFAULT"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "agent_application" {
  #checkov:skip=CKV_AWS_158:Default encryption is sufficient.
  #checkov:skip=CKV_AWS_338:14 days is plenty for a family app and limits how long household data is kept.
  # Under /aws/vendedlogs/ so the log-delivery service can write without a log group resource policy.
  name              = "/aws/vendedlogs/bedrock-agentcore/runtimes/${local.agent_runtime_id}"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_delivery_source" "agent_logs" {
  name         = "${local.agent_runtime_id}-logs"
  log_type     = "APPLICATION_LOGS"
  resource_arn = aws_bedrockagentcore_agent_runtime.household.agent_runtime_arn
}

resource "aws_cloudwatch_log_delivery_destination" "agent_logs" {
  name = "${local.agent_runtime_id}-logs"
  delivery_destination_configuration {
    destination_resource_arn = aws_cloudwatch_log_group.agent_application.arn
  }
}

resource "aws_cloudwatch_log_delivery" "agent_logs" {
  delivery_source_name     = aws_cloudwatch_log_delivery_source.agent_logs.name
  delivery_destination_arn = aws_cloudwatch_log_delivery_destination.agent_logs.arn
}

# The console's "Enable tracing" toggle on the runtime is exactly this.
resource "aws_cloudwatch_log_delivery_source" "agent_traces" {
  name         = "${local.agent_runtime_id}-traces"
  log_type     = "TRACES"
  resource_arn = aws_bedrockagentcore_agent_runtime.household.agent_runtime_arn
}

resource "aws_cloudwatch_log_delivery_destination" "agent_traces" {
  name                      = "${local.agent_runtime_id}-traces"
  delivery_destination_type = "XRAY"
}

resource "aws_cloudwatch_log_delivery" "agent_traces" {
  delivery_source_name     = aws_cloudwatch_log_delivery_source.agent_traces.name
  delivery_destination_arn = aws_cloudwatch_log_delivery_destination.agent_traces.arn
}
