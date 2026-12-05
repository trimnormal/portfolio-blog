from __future__ import annotations

import json
from typing import Any

import pytest

from familyapi import session
from familyapi.config import Config

KEY = "test-session-key-0123456789abcdef"
ORIGIN_SECRET = "origin-secret"


@pytest.fixture
def cfg() -> Config:
    return Config(
        domain="example.com",
        auth_domain="auth.example.com",
        user_pool_id="us-east-1_TEST",
        client_id="client123",
        client_secret="shh",
        session_key=KEY,
        origin_verify=ORIGIN_SECRET,
        table_name="family-apps",
    )


def make_event(
    method: str = "GET",
    path: str = "/api/me",
    *,
    query: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body: Any = None,
    origin_verify: str | None = ORIGIN_SECRET,
) -> dict[str, Any]:
    hdrs = dict(headers or {})
    if origin_verify is not None:
        hdrs["x-origin-verify"] = origin_verify
    if body is not None:
        hdrs.setdefault("content-type", "application/json")
    return {
        "rawPath": path,
        "requestContext": {"http": {"method": method}},
        "headers": hdrs,
        "queryStringParameters": query,
        "cookies": [f"{k}={v}" for k, v in (cookies or {}).items()],
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }


def session_cookie(**user: str) -> dict[str, str]:
    payload = {"sub": "user-1", "email": "zach@example.com", "name": "Zach", **user}
    return {session.SESSION_COOKIE: session.sign(payload, KEY, 3600)}
