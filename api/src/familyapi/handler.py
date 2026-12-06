"""Lambda entry point: routing plus the security checks every request goes through.

1. Origin check: CloudFront adds a secret X-Origin-Verify header; anything else (e.g. the raw
   execute-api URL) is rejected, so WAF and the edge can't be bypassed.
2. Session: routes marked auth=True need a valid signed session cookie.
3. CSRF: state-changing requests must come from our own origin (Origin header), on top of
   SameSite=Lax cookies and JSON-only bodies.
"""

from __future__ import annotations

import hmac
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any

from . import assistant, auth, kitchen, session, shopping
from .config import Config, load
from .web import HttpError, Request, Response, json_response

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

Handler = Callable[[Config, Request], Response]


@dataclass(frozen=True)
class Route:
    method: str
    pattern: re.Pattern[str]
    handler: Handler
    auth: bool = True


@cache
def _table() -> kitchen.Table:
    import boto3

    return boto3.resource("dynamodb").Table(load().table_name)


def _with_table(fn: Callable[[kitchen.Table, Request], Response]) -> Handler:
    return lambda cfg, req: fn(_table(), req)


ITEM = r"/api/kitchen/items/[^/]+"
ENTRY = r"/api/shopping/items/[^/]+"
ROUTES = [
    Route("GET", re.compile(r"/api/auth/login"), auth.login, auth=False),
    Route("GET", re.compile(r"/api/auth/callback"), auth.callback, auth=False),
    Route("GET", re.compile(r"/api/auth/passkey"), auth.add_passkey, auth=False),
    Route("POST", re.compile(r"/api/auth/logout"), auth.logout, auth=False),
    Route("GET", re.compile(r"/api/auth/native/login"), auth.native_login, auth=False),
    Route("POST", re.compile(r"/api/auth/native/redeem"), auth.native_redeem, auth=False),
    Route("GET", re.compile(r"/api/me"), auth.me),
    Route("POST", re.compile(r"/api/assistant/connect"), assistant.connect),
    Route("POST", re.compile(r"/api/assistant/message"), assistant.message),
    Route("POST", re.compile(r"/api/assistant/upload-url"), assistant.upload_url),
    Route("POST", re.compile(r"/api/assistant/apply"), assistant.apply),
    Route("GET", re.compile(r"/api/kitchen/items"), _with_table(kitchen.list_items)),
    Route("POST", re.compile(r"/api/kitchen/items"), _with_table(kitchen.create_item)),
    Route("PUT", re.compile(ITEM), _with_table(kitchen.update_item)),
    Route("DELETE", re.compile(ITEM), _with_table(kitchen.delete_item)),
    Route("GET", re.compile(r"/api/shopping/items"), _with_table(shopping.list_entries)),
    Route("POST", re.compile(r"/api/shopping/items"), _with_table(shopping.add_entry)),
    Route("POST", re.compile(r"/api/shopping/clear-checked"), _with_table(shopping.clear_checked)),
    Route("GET", re.compile(r"/api/shopping/needs"), _with_table(shopping.needs)),
    Route("PUT", re.compile(ENTRY), _with_table(shopping.update_entry)),
    Route("DELETE", re.compile(ENTRY), _with_table(shopping.delete_entry)),
]


def dispatch(cfg: Config, req: Request, routes: list[Route] = ROUTES) -> Response:
    if not hmac.compare_digest(req.headers.get("x-origin-verify", ""), cfg.origin_verify):
        raise HttpError(403, "Forbidden")

    path = req.path.rstrip("/") or "/"
    matches = [r for r in routes if r.pattern.fullmatch(path)]
    if not matches:
        raise HttpError(404, "Not found")
    route = next((r for r in matches if r.method == req.method), None)
    if route is None:
        raise HttpError(405, "Method not allowed")

    if req.method not in SAFE_METHODS and req.headers.get("origin") != cfg.origin:
        raise HttpError(403, "Cross-origin request rejected")

    if route.auth:
        req.user = session.verify(req.cookies.get(session.SESSION_COOKIE), cfg.session_key)
        if req.user is None:
            raise HttpError(401, "Sign in required")

    return route.handler(cfg, req)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    req = Request.from_event(event)
    try:
        resp = dispatch(load(), req)
    except HttpError as err:
        resp = json_response({"error": err.message}, status=err.status)
    except Exception:  # never leak internals
        print(json.dumps({"level": "error", "method": req.method, "path": req.path}))
        raise
    # Access log without cookies, tokens or bodies.
    print(
        json.dumps({"method": req.method, "path": req.path, "status": resp.status, "user": (req.user or {}).get("sub")})
    )
    return resp.to_event()
