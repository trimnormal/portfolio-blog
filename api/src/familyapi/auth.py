"""OAuth 2.0 authorization code + PKCE against Cognito managed login (Backend-for-Frontend).

Tokens never reach the browser. The callback exchanges the code server-side (client secret +
PKCE), checks the ID token claims and group membership, then issues our own HMAC-signed,
HttpOnly session cookie.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from . import session
from .config import Config
from .web import HttpError, Request, Response, html_page, json_response, redirect

SCOPES = "openid email profile"
DEFAULT_RETURN = "/app/"
_SAFE_RETURN = re.compile(r"^/app/[A-Za-z0-9/_\-]*$")

# amr values for a passkey sign-in: platform authenticator (Face ID, Touch ID, Windows Hello)
# or roaming authenticator (security key).
PASSKEY_AMR = {"swk", "hwk"}

# Native app sign-in (ios/): the callback hands a short-lived token to this URL scheme instead of
# setting the cookie, and the app redeems it with its PKCE verifier. See docs/adr/0016.
NATIVE_CALLBACK = "familyapps://auth"
NATIVE_HANDOFF_TTL_SECONDS = 60
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")  # b64url(sha256), unpadded
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")  # RFC 7636 code_verifier

# (config, code, verifier) -> token endpoint JSON. Swappable in tests.
TokenExchange = Callable[[Config, str, str], dict[str, Any]]


def safe_return_to(value: str | None) -> str:
    """Only allow same-site paths under /app/ (no open redirects)."""
    if value and _SAFE_RETURN.match(value) and "//" not in value:
        return value
    return DEFAULT_RETURN


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _s256(verifier: str) -> str:
    return _b64url(hashlib.sha256(verifier.encode()).digest())


def _handoff_key(cfg: Config) -> str:
    """A key derived for native handoff tokens only, so one can never pass as a session cookie."""
    return hmac.new(cfg.session_key.encode(), b"native-handoff", hashlib.sha256).hexdigest()


def _start(cfg: Config, req: Request, endpoint: str, extra: dict[str, str] | None = None) -> Response:
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    tx = session.sign(
        {
            "state": state,
            "verifier": verifier,
            "return_to": safe_return_to(req.query.get("return_to")),
            **(extra or {}),
        },
        cfg.session_key,
        session.OAUTH_TTL_SECONDS,
    )
    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": cfg.client_id,
            "redirect_uri": cfg.redirect_uri,
            "scope": SCOPES,
            "state": state,
            "code_challenge": _s256(verifier),
            "code_challenge_method": "S256",
        }
    )
    return redirect(
        f"https://{cfg.auth_domain}{endpoint}?{params}",
        cookies=[session.set_cookie(session.OAUTH_COOKIE, tx, session.OAUTH_TTL_SECONDS)],
    )


def login(cfg: Config, req: Request) -> Response:
    return _start(cfg, req, "/oauth2/authorize")


def add_passkey(cfg: Config, req: Request) -> Response:
    """Managed login's passkey registration page; returns through the normal callback."""
    return _start(cfg, req, "/passkeys/add")


def native_login(cfg: Config, req: Request) -> Response:
    """Start sign-in for the iOS app. ``challenge`` is the app's own PKCE S256 challenge."""
    challenge = req.query.get("challenge", "")
    if not _CHALLENGE.match(challenge):
        raise HttpError(400, "Expected a PKCE S256 challenge")
    return _start(cfg, req, "/oauth2/authorize", {"native_challenge": challenge})


def native_redeem(cfg: Config, req: Request) -> Response:
    """Swap a handoff token plus the app's PKCE verifier for a session token."""
    body = req.json()
    if not isinstance(body, dict):
        raise HttpError(400, "Expected a JSON object")
    handoff, verifier = body.get("handoff"), body.get("verifier")
    if not isinstance(handoff, str) or not isinstance(verifier, str) or not _VERIFIER.match(verifier):
        raise HttpError(400, "Expected handoff and verifier")
    data = session.verify(handoff, _handoff_key(cfg))
    if not data or not secrets.compare_digest(_s256(verifier), str(data.get("challenge", ""))):
        _log_failure("native_redeem_failed", "")
        raise HttpError(401, "Sign-in expired or didn't match. Please try again.")
    user = data["user"]
    token = session.sign(user, cfg.session_key, session.SESSION_TTL_SECONDS)
    expires_at = session.verify(token, cfg.session_key)["exp"]
    return json_response({"session": token, "expiresAt": expires_at})


def exchange_code(cfg: Config, code: str, verifier: str) -> dict[str, Any]:
    data = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": cfg.client_id,
            "code": code,
            "redirect_uri": cfg.redirect_uri,
            "code_verifier": verifier,
        }
    ).encode()
    basic = base64.b64encode(f"{cfg.client_id}:{cfg.client_secret}".encode()).decode()
    request = urllib.request.Request(
        f"https://{cfg.auth_domain}/oauth2/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basic}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as resp:
        return json.loads(resp.read())


def id_token_claims(cfg: Config, id_token: str, now: float | None = None) -> dict[str, Any]:
    """Decode and check the ID token's claims.

    The token came straight from Cognito's token endpoint over TLS, authenticated with our
    client secret, so per OpenID Connect Core 3.1.3.7 TLS server validation stands in for
    signature verification. The claim checks below still apply.
    """
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as exc:
        raise HttpError(401, "Malformed ID token") from exc
    now = time.time() if now is None else now
    if claims.get("iss") != cfg.issuer:
        raise HttpError(401, "Unexpected token issuer")
    if claims.get("aud") != cfg.client_id or claims.get("token_use") != "id":
        raise HttpError(401, "Token was not issued for this app")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] <= now:
        raise HttpError(401, "Token expired")
    return claims


def _log_failure(reason: str, detail: str) -> None:
    """Why a sign-in failed, for CloudWatch. Never logs codes, tokens or cookies."""
    print(json.dumps({"event": "auth_callback_failed", "reason": reason, "detail": detail}))


def callback(cfg: Config, req: Request, exchange: TokenExchange = exchange_code) -> Response:
    clear_tx = session.clear_cookie(session.OAUTH_COOKIE)
    tx = session.verify(req.cookies.get(session.OAUTH_COOKIE), cfg.session_key)
    state = req.query.get("state", "")
    code = req.query.get("code", "")
    if req.query.get("error"):
        _log_failure("cognito_error", req.query.get("error", "")[:64])
        return html_page("Sign-in cancelled", "Cognito returned an error. Please try again.", 400)
    if not code and not state:
        # Back from managed login's /passkeys/add page: nothing to exchange. No session is issued
        # here; the edge gate still requires the existing session cookie.
        resp = redirect(safe_return_to(tx.get("return_to") if tx else None))
        resp.cookies.append(clear_tx)
        return resp
    if not tx or not code or not secrets.compare_digest(state, tx.get("state", "")):
        _log_failure("state_mismatch" if tx else "missing_or_expired_tx", "")
        return html_page("Sign-in expired", "That sign-in attempt expired or didn't match. Please try again.", 400)

    try:
        tokens = exchange(cfg, code, tx["verifier"])
        claims = id_token_claims(cfg, tokens["id_token"])
    except (HttpError, KeyError, OSError) as exc:
        _log_failure("exchange_failed", f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:200])
        return html_page("Sign-in failed", "We couldn't complete sign-in. Please try again.", 401)

    if cfg.required_group not in claims.get("cognito:groups", []):
        _log_failure("not_in_group", claims.get("sub", ""))
        resp = html_page("Not authorized", "Your account isn't a member of this site's family group.", 403)
        resp.cookies.append(clear_tx)
        return resp

    user = {"sub": claims["sub"], "email": claims.get("email", ""), "name": claims.get("name", "")}
    passkey = signed_in_with_passkey(claims)
    if passkey is not None:
        user["passkey"] = passkey
    if tx.get("native_challenge"):
        handoff = session.sign(
            {"user": user, "challenge": tx["native_challenge"]}, _handoff_key(cfg), NATIVE_HANDOFF_TTL_SECONDS
        )
        return redirect(f"{NATIVE_CALLBACK}?{urllib.parse.urlencode({'handoff': handoff})}", cookies=[clear_tx])
    cookie = session.sign(user, cfg.session_key, session.SESSION_TTL_SECONDS)
    return redirect(
        safe_return_to(tx.get("return_to")),
        cookies=[clear_tx, session.set_cookie(session.SESSION_COOKIE, cookie, session.SESSION_TTL_SECONDS)],
    )


def signed_in_with_passkey(claims: dict[str, Any]) -> bool | None:
    """Whether this sign-in used a passkey, from the ID token's amr claim (None if it has none).

    Cognito adds amr to tokens as its authentication-levels feature rolls out; until then this
    is None and the app bar just offers "add a passkey". A passkey sign-in usually means this
    device has one, except when the passkey came from a phone via the browser's QR code.
    """
    amr = claims.get("amr")
    if not isinstance(amr, list):
        return None
    return bool(PASSKEY_AMR.intersection(amr))


def logout(cfg: Config, req: Request) -> Response:
    params = urllib.parse.urlencode({"client_id": cfg.client_id, "logout_uri": f"{cfg.origin}/"})
    # 303 so the browser follows the POST with a GET.
    return redirect(
        f"https://{cfg.auth_domain}/logout?{params}",
        status=303,
        cookies=[session.clear_cookie(session.SESSION_COOKIE)],
    )


def me(cfg: Config, req: Request) -> Response:
    assert req.user is not None
    # passkey: true/false for how this session signed in, null if unknown (older sessions).
    return json_response(
        {**{k: req.user.get(k, "") for k in ("sub", "email", "name")}, "passkey": req.user.get("passkey")}
    )
