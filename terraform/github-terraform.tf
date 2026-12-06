# Terraform from GitHub Actions (.github/workflows/terraform.yml), on pushes to main.
#
# Two roles, each trusted only by one GitHub *environment* of this exact repo (immutable owner/repo
# IDs in the subject), so no branch or PR workflow can assume them:
#   terraform-plan -> github-terraform-plan   read-only + state lock; runs `terraform plan`
#   production     -> github-terraform-apply  admin; the environment requires the owner's approval
# Terraform here manages IAM roles, which is admin-equivalent however it's scoped, so the control
# is who can run the apply job (environment approval + main-only), not the role's policy.

locals {
  state_bucket   = "zc-portfolio-app-tf-state"
  state_key      = "portfolio-blog/terraform.tfstate"
  github_subject = "repo:${local.github_owner}@${var.github_owner_id}/${local.github_name}@${var.github_repo_id}"
  terraform_envs = { plan = "terraform-plan", apply = "production" }
}

data "aws_iam_policy_document" "github_terraform_trust" {
  for_each = local.terraform_envs

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${local.github_subject}:environment:${each.value}"]
    }
  }
}

resource "aws_iam_role" "github_terraform" {
  for_each = local.terraform_envs

  name                 = "github-terraform-${each.key}"
  description          = "Terraform ${each.key} from GitHub Actions environment '${each.value}'"
  assume_role_policy   = data.aws_iam_policy_document.github_terraform_trust[each.key].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "github_terraform_plan_readonly" {
  role       = aws_iam_role.github_terraform["plan"].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

data "aws_iam_policy_document" "github_terraform_plan" {
  statement {
    sid       = "StateRead"
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${local.state_bucket}/${local.state_key}"]
  }
  statement {
    sid       = "StateLock" # native S3 locking (use_lockfile) writes and removes a .tflock object
    actions   = ["s3:PutObject", "s3:DeleteObject", "s3:GetObject"]
    resources = ["arn:aws:s3:::${local.state_bucket}/${local.state_key}.tflock"]
  }
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${local.state_bucket}"]
  }
  statement {
    sid       = "AgentCoreRead" # newer than the ReadOnlyAccess managed policy
    actions   = ["bedrock-agentcore:Get*", "bedrock-agentcore:List*"]
    resources = ["*"]
  }
  statement {
    sid       = "SecureStringRefresh" # plan refreshes the SSM SecureString (AWS-managed aws/ssm key)
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.us-east-1.amazonaws.com"]
    }
  }
}

# ReadOnlyAccess would also let plan read the household's *data*; plan only needs configuration.
data "aws_iam_policy_document" "github_terraform_plan_no_family_data" {
  statement {
    sid       = "NoPhotos"
    effect    = "Deny"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.uploads.arn}/*"]
  }
  statement {
    sid    = "NoHouseholdItems"
    effect = "Deny"
    actions = [
      "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
      "dynamodb:ExportTableToPointInTime", "dynamodb:GetRecords",
    ]
    resources = [aws_dynamodb_table.family.arn, "${aws_dynamodb_table.family.arn}/*"]
  }
  statement {
    sid       = "NoFamilyAccounts" # user records hold family members' emails
    effect    = "Deny"
    actions   = ["cognito-idp:ListUsers", "cognito-idp:AdminGetUser", "cognito-idp:ListUsersInGroup"]
    resources = [aws_cognito_user_pool.family.arn]
  }
}

resource "aws_iam_role_policy" "github_terraform_plan_no_family_data" {
  name   = "no-family-data"
  role   = aws_iam_role.github_terraform["plan"].id
  policy = data.aws_iam_policy_document.github_terraform_plan_no_family_data.json
}

resource "aws_iam_role_policy" "github_terraform_plan" {
  name   = "terraform-plan"
  role   = aws_iam_role.github_terraform["plan"].id
  policy = data.aws_iam_policy_document.github_terraform_plan.json
}

resource "aws_iam_role_policy_attachment" "github_terraform_apply_admin" {
  #checkov:skip=CKV_AWS_274:Terraform manages IAM roles here (admin-equivalent anyway); access is gated by the GitHub 'production' environment approval and main-only trust.
  role       = aws_iam_role.github_terraform["apply"].name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

output "github_terraform_role_arns" {
  value = { for k, r in aws_iam_role.github_terraform : k => r.arn }
}
