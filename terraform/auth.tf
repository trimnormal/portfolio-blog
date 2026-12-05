# Cognito user pool for the private family apps.
# - Essentials tier: needed for passkeys and passwordless email codes.
# - No self sign-up: accounts are created with scripts/add-family-member.sh.
# - Sign in with a passkey (Face ID / Touch ID / security key) or an emailed one-time code.
#   Cognito always keeps a password factor; members get a random password nobody knows.
# - Managed login (hosted by Cognito) at auth.<domain>; our API never sees credentials.

locals {
  auth_domain = "auth.${var.domain_name}"
}

resource "aws_cognito_user_pool" "family" {
  name                = "family"
  user_pool_tier      = "ESSENTIALS"
  deletion_protection = "ACTIVE"
  mfa_configuration   = "OFF" # passkeys with user verification are already multi-factor

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  username_configuration {
    case_sensitive = false
  }

  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  sign_in_policy {
    allowed_first_auth_factors = ["PASSWORD", "EMAIL_OTP", "WEB_AUTHN"]
  }

  web_authn_configuration {
    relying_party_id  = local.auth_domain
    user_verification = "required"
  }

  password_policy {
    minimum_length                   = 16
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 1
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  email_configuration {
    email_sending_account = "DEVELOPER"
    source_arn            = aws_sesv2_email_identity.domain.arn
    from_email_address    = "Family Apps <no-reply@${var.domain_name}>"
  }

  depends_on = [aws_route53_record.ses_dkim]
}

resource "aws_cognito_user_group" "family" {
  name         = "family"
  user_pool_id = aws_cognito_user_pool.family.id
  description  = "Allowed into /app"
}

resource "aws_cognito_user_pool_domain" "auth" {
  domain                = local.auth_domain
  user_pool_id          = aws_cognito_user_pool.family.id
  certificate_arn       = aws_acm_certificate.cert.arn
  managed_login_version = 2
}

resource "aws_route53_record" "auth" {
  for_each = toset(["A", "AAAA"])

  zone_id = aws_route53_zone.main.zone_id
  name    = local.auth_domain
  type    = each.value

  alias {
    name                   = aws_cognito_user_pool_domain.auth.cloudfront_distribution
    zone_id                = aws_cognito_user_pool_domain.auth.cloudfront_distribution_zone_id
    evaluate_target_health = false
  }
}

# Confidential client: the API exchanges codes server-side with this secret plus PKCE.
resource "aws_cognito_user_pool_client" "web" {
  name         = "family-web"
  user_pool_id = aws_cognito_user_pool.family.id

  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["https://${var.domain_name}/api/auth/callback"]
  logout_urls                          = ["https://${var.domain_name}/"]

  explicit_auth_flows           = ["ALLOW_USER_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true
  auth_session_validity         = 10 # minutes to finish sign-in (typing an emailed code)

  # Tokens are only used once at sign-in; our own session cookie takes over after that.
  id_token_validity      = 60
  access_token_validity  = 60
  refresh_token_validity = 1
  token_validity_units {
    id_token      = "minutes"
    access_token  = "minutes"
    refresh_token = "days"
  }

  read_attributes  = ["email", "email_verified", "name"]
  write_attributes = ["name"]
}

resource "aws_cognito_managed_login_branding" "web" {
  user_pool_id                = aws_cognito_user_pool.family.id
  client_id                   = aws_cognito_user_pool_client.web.id
  use_cognito_provided_values = true
}
