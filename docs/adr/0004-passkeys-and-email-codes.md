---
title: Passkeys and emailed codes via Cognito managed login, no self sign-up
summary: Family members sign in with a passkey or a one-time email code on Cognito's managed login; accounts are admin-created and must be in the family group.
status: Accepted
date: 2026-12-05
---

## Context

The users are family members on phones and laptops. Passwords would be reused or forgotten;
SMS costs money and is phishable. The user list is small and known.

## Decision

- Cognito user pool, **Essentials** tier (required for passkeys and passwordless email OTP),
  with managed login hosted at `auth.<domain>`.
- Sign-in with a **passkey** (user verification required) or an **emailed one-time code** via SES.
  MFA setting off: a user-verified passkey is already multi-factor.
- **No self sign-up.** `scripts/add-family-member.sh` creates the user, adds them to `family`,
  and starts SES verification. The API requires the `family` group claim.

## Consequences

- SES is in sandbox, so every member's address must be verified first (the script does it).
- Passkeys are per ecosystem: a device using Google Password Manager won't see an iCloud
  Keychain passkey. Each device registers its own via `/api/auth/passkey`; the app explains this,
  and `/api/me` reports whether the current session used a passkey.
- Email codes remain a fallback (and the bootstrap path for a new device), so the account is only
  as strong as the member's email. Accepted.
- Essentials tier is billed per MAU; negligible at this scale.

## Alternatives considered

- **Social sign-in (Google/Apple):** ties family access to third-party accounts and consent screens.
- **Self-built WebAuthn:** more code to own than the whole app.
