"""Signed, expiring tokens for cookies.

Format: ``<hex(json payload)>.<hex(hmac_sha256(key, hex payload))>``.

Hex keeps the token cookie-safe and is trivial to decode in a CloudFront Function, which
verifies the same session cookie at the edge (terraform/cf-functions/app-gate.js).
Keep the two implementations in sync; tests/test_edge_compat.py checks them against each other.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

SESSION_COOKIE = "__Host-session"
OAUTH_COOKIE = "__Host-oauth"
SESSION_TTL_SECONDS = 14 * 24 * 3600
OAUTH_TTL_SECONDS = 10 * 60


def _mac(key: str, body: str) -> str:
    return hmac.new(key.encode(), body.encode(), hashlib.sha256).hexdigest()


def sign(payload: dict[str, Any], key: str, ttl_seconds: int, now: float | None = None) -> str:
    now = time.time() if now is None else now
    data = {**payload, "exp": int(now) + ttl_seconds}
    # ensure_ascii keeps the payload ASCII so the edge can hex-decode it byte by byte.
    body = json.dumps(data, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode().hex()
    return f"{body}.{_mac(key, body)}"


def verify(token: str | None, key: str, now: float | None = None) -> dict[str, Any] | None:
    """Return the payload if the token is authentic and unexpired, else None."""
    if not token or token.count(".") != 1:
        return None
    body, mac = token.split(".")
    if not hmac.compare_digest(mac, _mac(key, body)):
        return None
    try:
        data = json.loads(bytes.fromhex(body))
    except ValueError:
        return None
    now = time.time() if now is None else now
    exp = data.get("exp")
    if not isinstance(exp, int) or exp <= now:
        return None
    return data


def set_cookie(name: str, value: str, max_age: int) -> str:
    # __Host- prefix: browser enforces Secure, Path=/ and no Domain (no subdomain can set/read it).
    return f"{name}={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={max_age}"


def clear_cookie(name: str) -> str:
    return f"{name}=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0"
