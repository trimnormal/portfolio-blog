"""Minimal request/response helpers for API Gateway HTTP API (payload format 2.0)."""

from __future__ import annotations

import base64
import html
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Request:
    method: str
    path: str
    headers: dict[str, str]
    query: dict[str, str]
    cookies: dict[str, str]
    body: str
    user: dict[str, Any] | None = None

    @classmethod
    def from_event(cls, event: dict[str, Any]) -> "Request":
        http = event.get("requestContext", {}).get("http", {})
        cookies: dict[str, str] = {}
        for raw in event.get("cookies") or []:
            name, _, value = raw.partition("=")
            cookies.setdefault(name.strip(), value.strip())
        body = event.get("body") or ""
        if event.get("isBase64Encoded") and body:
            body = base64.b64decode(body).decode()
        return cls(
            method=http.get("method", "GET").upper(),
            path=event.get("rawPath", "/"),
            headers={k.lower(): v for k, v in (event.get("headers") or {}).items()},
            query=event.get("queryStringParameters") or {},
            cookies=cookies,
            body=body,
        )

    def json(self) -> Any:
        if not self.headers.get("content-type", "").startswith("application/json"):
            raise HttpError(415, "Expected application/json")
        try:
            return json.loads(self.body or "null")
        except json.JSONDecodeError as exc:
            raise HttpError(400, "Invalid JSON") from exc


@dataclass
class Response:
    status: int = 200
    body: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    cookies: list[str] = field(default_factory=list)

    def to_event(self) -> dict[str, Any]:
        headers = {"cache-control": "no-store", **self.headers}
        return {"statusCode": self.status, "headers": headers, "cookies": self.cookies, "body": self.body}


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Not JSON serializable: {type(value)}")


def json_response(data: Any, status: int = 200) -> Response:
    return Response(
        status=status,
        body=json.dumps(data, default=_json_default),
        headers={"content-type": "application/json"},
    )


def redirect(location: str, status: int = 302, cookies: list[str] | None = None) -> Response:
    return Response(status=status, headers={"location": location}, cookies=cookies or [])


def html_page(title: str, message: str, status: int) -> Response:
    """Plain page for auth errors (the user lands here in the browser, not via fetch)."""
    body = (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>"
        "<p><a href=/>Home</a> &middot; <a href=/api/auth/login>Try signing in again</a></p>"
    )
    return Response(status=status, body=body, headers={"content-type": "text/html; charset=utf-8"})
