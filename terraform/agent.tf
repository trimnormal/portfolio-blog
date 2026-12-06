# Household voice assistant: AgentCore Runtime (zip deploy) running agent/ (Strands BidiAgent).
# Build first: scripts/build-agent.sh  ->  build/agent.zip (deterministic, so unchanged code = no redeploy).

locals {
  agent_zip          = "${path.module}/../build/agent.zip"
  voice_model_id     = "amazon.nova-2-5-sonic"
  manager_model_id   = "us.anthropic.claude-opus-4-6-v1" # -> us.anthropic.claude-opus-5-5 once this account's quota allows
  claude_models      = ["anthropic.claude-opus-4-6-v1", "anthropic.claude-opus-5-5"]
  claude_profiles    = ["us.anthropic.claude-opus-4-6-v1", "us.anthropic.claude-opus-5-5"]
  agent_ticket_param = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket"
}

resource "aws_s3_bucket" "agent_artifacts" {
  #checkov:skip=CKV_AWS_18:Access logging not needed for deployment artifacts.
  #checkov:skip=CKV_AWS_144:Cross-region replication not needed; artifacts are rebuilt from git.
  #checkov:skip=CKV_AWS_145:SSE-S3 is sufficient for build artifacts.
  #checkov:skip=CKV2_AWS_62:Event notifications not needed.
  bucket = "${replace(var.domain_name, ".", "-")}-agent-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_public_access_block" "agent_artifacts" {
  bucket                  = aws_s3_bucket.agent_artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "agent_artifacts" {
  bucket = aws_s3_bucket.agent_artifacts.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "agent_artifacts" {
  bucket = aws_s3_bucket.agent_artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "agent_artifacts" {
  bucket = aws_s3_bucket.agent_artifacts.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "agent_artifacts" {
  bucket = aws_s3_bucket.agent_artifacts.id
  rule {
    id     = "expire-old-builds"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

resource "aws_s3_object" "agent_zip" {
  bucket      = aws_s3_bucket.agent_artifacts.id
  key         = "household-agent/agent.zip"
  source      = local.agent_zip
  source_hash = filemd5(local.agent_zip)

  depends_on = [aws_s3_bucket_versioning.agent_artifacts]
}

data "aws_iam_policy_document" "agent_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:bedrock-agentcore:us-east-1:${data.aws_caller_identity.current.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "agent" {
  name               = "household-agent-runtime"
  assume_role_policy = data.aws_iam_policy_document.agent_trust.json
}

data "aws_iam_policy_document" "agent" {
  statement {
    sid = "VoiceModel"
    # InvokeModelWithBidirectionalStream is authorized by bedrock:InvokeModel (no separate action).
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:aws:bedrock:us-east-1::foundation-model/${local.voice_model_id}"]
  }
  statement {
    sid     = "ManagerModel"
    actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = concat(
      [for p in local.claude_profiles : "arn:aws:bedrock:us-east-1:${data.aws_caller_identity.current.account_id}:inference-profile/${p}"],
      # Cross-region profiles route to the foundation model in us-east-1, us-east-2 or us-west-2.
      [for m in local.claude_models : "arn:aws:bedrock:*::foundation-model/${m}"],
    )
  }
  statement {
    sid       = "HouseholdData"
    actions   = ["dynamodb:Query", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.family.arn]
  }
  statement {
    sid       = "ReadPhotoUploads"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
  }
  statement {
    sid       = "SessionKey"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.api_secrets.arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["arn:aws:logs:us-east-1:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*"]
  }
  statement {
    sid       = "DescribeLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["arn:aws:logs:us-east-1:${data.aws_caller_identity.current.account_id}:log-group:*"]
  }
  statement {
    # AgentCore uses this to let X-Ray deliver the agent's spans into its own log group
    # (UNIFIED_TRACES_DESTINATION_ENABLED below) instead of the shared aws/spans group.
    sid       = "SpansLogGroupPolicy"
    actions   = ["logs:PutResourcePolicy"]
    resources = ["arn:aws:logs:us-east-1:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/household_agent-*"]
  }
  statement {
    sid       = "Traces"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"]
  }
  statement {
    sid       = "Metrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["bedrock-agentcore"]
    }
  }
}

resource "aws_iam_role_policy" "agent" {
  name   = "household-agent-runtime"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

resource "aws_bedrockagentcore_agent_runtime" "household" {
  agent_runtime_name = "household_agent"
  description        = "Family household assistant (Nova Sonic voice, Claude household manager)"
  role_arn           = aws_iam_role.agent.arn

  agent_runtime_artifact {
    code_configuration {
      # ADOT auto-instrumentation (aws-opentelemetry-distro); AgentCore injects the OTEL_* settings.
      entry_point = ["opentelemetry-instrument", "agent_main.py"]
      runtime     = "PYTHON_3_13"
      code {
        s3 {
          bucket     = aws_s3_bucket.agent_artifacts.id
          prefix     = aws_s3_object.agent_zip.key
          version_id = aws_s3_object.agent_zip.version_id
        }
      }
    }
  }

  network_configuration {
    network_mode = "PUBLIC"
  }

  protocol_configuration {
    server_protocol = "HTTP"
  }

  request_header_configuration {
    request_header_allowlist = [local.agent_ticket_param]
  }

  lifecycle_configuration {
    idle_runtime_session_timeout = 300  # seconds without messages before the session is reclaimed
    max_lifetime                 = 3600 # hard cap per conversation
  }

  environment_variables = {
    TABLE_NAME       = aws_dynamodb_table.family.name
    SECRETS_PARAM    = aws_ssm_parameter.api_secrets.name
    VOICE_MODEL_ID   = local.voice_model_id
    MANAGER_MODEL_ID = local.manager_model_id
    MANAGER_EFFORT   = "low"
    IDLE_TIMEOUT_S   = "120"
    UPLOADS_BUCKET   = aws_s3_bucket.uploads.id
    # Spans go to the runtime's own log group (retention below) rather than the account-wide
    # aws/spans group. Needs Transaction Search on, ADOT >= 0.18 and the SpansLogGroupPolicy grant.
    UNIFIED_TRACES_DESTINATION_ENABLED = "true"
  }

  depends_on = [aws_iam_role_policy.agent]
}
