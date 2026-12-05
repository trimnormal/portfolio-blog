#!/usr/bin/env bash
# Add someone to the family apps.
#   AWS_PROFILE=default scripts/add-family-member.sh someone@example.com "First Name"
#
# 1. SES is in sandbox mode, so it can only email verified addresses: this asks SES to send the
#    person a one-time "verify your address" email from AWS. They click the link once.
# 2. Creates their Cognito account (email pre-verified, no invitation email) with a long random
#    password nobody knows. They sign in with an emailed code, then add a passkey.
# 3. Adds them to the "family" group, which /app requires.
#
# Emails are passed on the command line on purpose: they never go into this (public) repo.
set -euo pipefail

EMAIL="${1:?usage: $0 email \"Name\"}"
NAME="${2:?usage: $0 email \"Name\"}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
POOL_ID="${USER_POOL_ID:-$(terraform -chdir="$ROOT/terraform" output -raw user_pool_id)}"

if aws sesv2 get-email-identity --email-identity "$EMAIL" >/dev/null 2>&1; then
  echo "SES: $EMAIL already registered ($(aws sesv2 get-email-identity --email-identity "$EMAIL" \
    --query VerifiedForSendingStatus --output text | sed 's/True/verified/;s/False/awaiting click/'))"
else
  aws sesv2 create-email-identity --email-identity "$EMAIL" >/dev/null
  echo "SES: verification email sent to $EMAIL (they must click the link before sign-in codes can arrive)"
fi

if aws cognito-idp admin-get-user --user-pool-id "$POOL_ID" --username "$EMAIL" >/dev/null 2>&1; then
  echo "Cognito: user already exists"
else
  aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username "$EMAIL" \
    --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true Name=name,Value="$NAME" \
    --message-action SUPPRESS >/dev/null
  # Random permanent password that is never shown or stored: sign-in is passkey or email code.
  PASSWORD="$(python3 -c 'import secrets,string; a=string.ascii_letters+string.digits; print(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")+secrets.choice("abcdefghijkmnpqrstuvwxyz")+secrets.choice("23456789")+"!-"+"".join(secrets.choice(a) for _ in range(40)))')"
  aws cognito-idp admin-set-user-password --user-pool-id "$POOL_ID" --username "$EMAIL" \
    --password "$PASSWORD" --permanent
  unset PASSWORD
  echo "Cognito: created $EMAIL ($NAME)"
fi

aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL_ID" --username "$EMAIL" --group-name family
echo "Cognito: $EMAIL is in the family group"
echo
echo "Next: once they've clicked the AWS verification email, they go to https://zacharycorbishley.com/app/,"
echo "sign in with an emailed code, then choose 'add a passkey' on each device."
