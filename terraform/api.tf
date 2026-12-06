# Family apps API: CloudFront /api/* -> API Gateway HTTP API -> Lambda (Python) -> DynamoDB.

# Secrets shared by CloudFront and the Lambda. Rotating session_key signs everyone out:
#   terraform apply -replace=random_password.session_key
resource "random_password" "session_key" {
  length  = 64
  special = false
}

resource "random_password" "origin_verify" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "api_secrets" {
  #checkov:skip=CKV_AWS_337:AWS-managed aws/ssm key is sufficient here.
  name        = "/family-apps/api-secrets"
  description = "Session signing key, Cognito client secret, CloudFront origin secret"
  type        = "SecureString"
  value = jsonencode({
    session_key   = random_password.session_key.result
    client_secret = aws_cognito_user_pool_client.web.client_secret
    origin_verify = random_password.origin_verify.result
  })
}

resource "aws_dynamodb_table" "family" {
  #checkov:skip=CKV_AWS_119:AWS-owned key encryption is sufficient for this data.
  name                        = "family-apps"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = true

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}

data "archive_file" "api" {
  type        = "zip"
  source_dir  = "${path.module}/../api/src"
  output_path = "${path.module}/../build/api.zip"
  excludes    = ["**/__pycache__/**"]
}

resource "aws_cloudwatch_log_group" "api" {
  #checkov:skip=CKV_AWS_158:Default encryption is sufficient; logs contain no secrets.
  #checkov:skip=CKV_AWS_338:14 days is plenty for a family app and keeps cost near zero.
  name              = "/aws/lambda/family-api"
  retention_in_days = 14
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "api" {
  name               = "family-api"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "api" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.api.arn}:*"]
  }
  statement {
    sid       = "Secrets"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.api_secrets.arn]
  }
  statement {
    sid     = "Assistant"
    actions = ["bedrock-agentcore:InvokeAgentRuntimeWithWebSocketStream", "bedrock-agentcore:InvokeAgentRuntime"]
    # Signing a pre-signed URL needs the signer to hold the permission it grants.
    resources = [
      aws_bedrockagentcore_agent_runtime.household.agent_runtime_arn,
      "${aws_bedrockagentcore_agent_runtime.household.agent_runtime_arn}/*",
    ]
  }
  statement {
    sid       = "SignPhotoUploads" # pre-signed POST is signed with this role's credentials
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
  }
  statement {
    sid       = "Data"
    actions   = ["dynamodb:Query", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.family.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "family-api"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_lambda_function" "api" {
  #checkov:skip=CKV_AWS_116:No async invocations, so no DLQ needed.
  #checkov:skip=CKV_AWS_117:No VPC resources to reach; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_173:Env vars hold only non-secret settings; secrets come from SSM.
  #checkov:skip=CKV_AWS_272:Code signing is overkill for a personal project.
  #checkov:skip=CKV_AWS_115:Account concurrency is low; API Gateway throttling bounds load instead.
  function_name    = "family-api"
  role             = aws_iam_role.api.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "familyapi.handler.lambda_handler"
  filename         = data.archive_file.api.output_path
  source_code_hash = data.archive_file.api.output_base64sha256
  memory_size      = 256
  timeout          = 29 # text chat waits on the household manager (cold session + Claude turn)

  environment {
    variables = {
      DOMAIN            = var.domain_name
      AUTH_DOMAIN       = local.auth_domain
      USER_POOL_ID      = aws_cognito_user_pool.family.id
      CLIENT_ID         = aws_cognito_user_pool_client.web.id
      TABLE_NAME        = aws_dynamodb_table.family.name
      AGENT_RUNTIME_ARN = aws_bedrockagentcore_agent_runtime.household.agent_runtime_arn
      UPLOADS_BUCKET    = aws_s3_bucket.uploads.id
      SECRETS_PARAM     = aws_ssm_parameter.api_secrets.name
      SECRETS_CHANGE    = sha256(aws_ssm_parameter.api_secrets.value) # new cold start when secrets rotate
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.api.name
  }

  tracing_config {
    mode = "PassThrough"
  }

  depends_on = [aws_iam_role_policy.api]
}

resource "aws_apigatewayv2_api" "api" {
  name          = "family-api"
  protocol_type = "HTTP"
  # The execute-api URL stays reachable, but the Lambda rejects requests without CloudFront's
  # secret origin header, so WAF and the edge can't be bypassed.
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 29000 # HTTP API maximum; CloudFront's origin timeout (30 s) sits just above
}

resource "aws_apigatewayv2_route" "api" {
  #checkov:skip=CKV_AWS_309:Authorization is enforced in the Lambda (CloudFront origin secret + signed session cookie); a JWT authorizer can't read the HttpOnly cookie.
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "ANY /api/{proxy+}"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_cloudwatch_log_group" "api_access" {
  #checkov:skip=CKV_AWS_158:Default encryption is sufficient.
  #checkov:skip=CKV_AWS_338:14 days is plenty.
  name              = "/aws/apigateway/family-api"
  retention_in_days = 14
}

resource "aws_apigatewayv2_stage" "api" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true

  # Free-plan WAF can't scope rules to /api/*, so throttle here instead.
  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api_access.arn
    format = jsonencode({
      requestId = "$context.requestId"
      ip        = "$context.identity.sourceIp"
      method    = "$context.httpMethod"
      path      = "$context.path"
      status    = "$context.status"
      latency   = "$context.integrationLatency"
    })
  }
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*/api/{proxy+}"
}
