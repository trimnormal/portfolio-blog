"""POST /api/assistant/connect: hand the browser a short-lived WebSocket URL to the household agent.

The browser never holds AWS credentials or Cognito tokens. This Lambda (already behind the
session-cookie and Origin checks) signs a SigV4 query-string URL for AgentCore Runtime's
InvokeAgentRuntimeWithWebSocketStream, valid for 60 seconds, which only authorizes opening the
connection. Into that URL it puts a ticket identifying the family member, signed with the same
HMAC key as the session cookie; the SigV4 signature covers it too, so it can't be altered.
Mirrors bedrock_agentcore.runtime.AgentCoreRuntimeClient.generate_presigned_url, using only
botocore (part of the Lambda runtime).
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
import uuid
from typing import Any
from urllib.parse import quote, urlencode

from . import session
from .config import Config
from .web import HttpError, Request, Response, json_response

URL_TTL_SECONDS = 60
TICKET_TTL_SECONDS = 120
TICKET_PARAM = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket"
SESSION_PARAM = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"


def presigned_ws_url(
    runtime_arn: str, region: str, query: dict[str, str], credentials: Any, expires: int = URL_TTL_SECONDS
) -> str:
    from botocore.auth import SigV4QueryAuth
    from botocore.awsrequest import AWSRequest

    host = f"bedrock-agentcore.{region}.amazonaws.com"
    url = f"https://{host}/runtimes/{quote(runtime_arn, safe='')}/ws?{urlencode(query)}"
    request = AWSRequest(method="GET", url=url, headers={"host": host})
    SigV4QueryAuth(credentials, "bedrock-agentcore", region, expires=expires).add_auth(request)
    return request.url.replace("https://", "wss://", 1)


def _credentials() -> Any:
    import boto3

    creds = boto3.Session().get_credentials()
    if creds is None:
        raise HttpError(503, "Assistant is not available")
    return creds.get_frozen_credentials()


def chat_session_id(req: Request, data: Any) -> str:
    """The page's AgentCore session: shared by its typed messages and voice chat (33+ chars)."""
    assert req.user is not None
    if not isinstance(data, dict):
        raise HttpError(400, "Expected a JSON object")
    try:
        chat = uuid.UUID(str(data.get("chatId"))).hex
    except ValueError as exc:
        raise HttpError(400, "chatId must be a UUID") from exc
    return f"{req.user['sub']}-chat-{chat}"


def connect(cfg: Config, req: Request, credentials: Any = None) -> Response:
    assert req.user is not None
    runtime_arn = os.environ.get("AGENT_RUNTIME_ARN", "")
    if not runtime_arn:
        raise HttpError(503, "Assistant is not configured")

    # Same session as the page's text chat, which the page has already warmed up.
    conversation_id = chat_session_id(req, req.json())
    ticket = session.sign(
        {"sub": req.user["sub"], "name": req.user.get("name") or "", "conv": conversation_id},
        cfg.session_key,
        TICKET_TTL_SECONDS,
    )
    url = presigned_ws_url(
        runtime_arn,
        cfg.region,
        {TICKET_PARAM: ticket, SESSION_PARAM: conversation_id},
        credentials or _credentials(),
    )
    return json_response({"url": url, "expiresIn": URL_TTL_SECONDS})


# --- Text chat: POST /api/assistant/message -------------------------------------------------------
# Typed messages skip the voice model entirely: the Lambda relays them to the same AgentCore
# runtime's HTTP entrypoint (InvokeAgentRuntime), where the Claude household manager answers in
# text. One AgentCore session per browser chat keeps a short history for follow-ups.

MAX_TEXT_CHARS = 2000
INVOKE_TIMEOUT_S = 25


def _post(url: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=INVOKE_TIMEOUT_S) as resp:
        return json.loads(resp.read() or b"{}")


def signed_invoke(
    runtime_arn: str,
    region: str,
    session_id: str,
    extra_headers: dict[str, str],
    payload: dict[str, Any],
    credentials: Any,
) -> dict[str, Any]:
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    host = f"bedrock-agentcore.{region}.amazonaws.com"
    url = f"https://{host}/runtimes/{quote(runtime_arn, safe='')}/invocations?qualifier=DEFAULT"
    body = json.dumps(payload).encode()
    request = AWSRequest(
        method="POST",
        url=url,
        data=body,
        headers={
            "host": host,
            "content-type": "application/json",
            "accept": "application/json",
            SESSION_PARAM: session_id,
            **extra_headers,
        },
    )
    SigV4Auth(credentials, "bedrock-agentcore", region).add_auth(request)
    return _post(url, dict(request.headers.items()), body)


def message(cfg: Config, req: Request, credentials: Any = None) -> Response:
    assert req.user is not None
    runtime_arn = os.environ.get("AGENT_RUNTIME_ARN", "")
    if not runtime_arn:
        raise HttpError(503, "Assistant is not configured")

    data = req.json()
    session_id = chat_session_id(req, data)
    warm = data.get("warm") is True  # page opened: start the chat's session ahead of the first message
    text = data.get("text")
    image_key = data.get("imageKey")
    if image_key is not None and not owns_upload(session_id, image_key):
        raise HttpError(400, "imageKey is not a photo from this chat")
    if not warm:
        if not isinstance(text, str) or not (text.strip() or image_key):
            raise HttpError(400, "text is required")
        if len(text) > MAX_TEXT_CHARS:
            raise HttpError(400, f"text must be at most {MAX_TEXT_CHARS} characters")

    ticket = session.sign(
        {"sub": req.user["sub"], "name": req.user.get("name") or "", "conv": session_id},
        cfg.session_key,
        TICKET_TTL_SECONDS,
    )
    try:
        result = signed_invoke(
            runtime_arn,
            cfg.region,
            session_id,
            {TICKET_PARAM: ticket},
            {"warm": True} if warm else {"text": text.strip(), **({"imageKey": image_key} if image_key else {})},
            credentials or _credentials(),
        )
    except (OSError, ValueError) as exc:  # network, HTTP error, bad JSON
        print(json.dumps({"level": "error", "event": "assistant_invoke_failed", "error": type(exc).__name__}))
        raise HttpError(502, "The assistant didn't answer. Please try again.") from exc
    if warm and result.get("warm") is True:
        return json_response({"warm": True})
    if "reply" not in result:
        raise HttpError(502, result.get("error") or "The assistant didn't answer. Please try again.")
    return json_response({"reply": result["reply"]})


# --- Photos: POST /api/assistant/upload-url ---------------------------------------------------------
# Uploads can't go through CloudFront/WAF (the managed rules block bodies over 8 KB), so the browser
# POSTs straight to a private bucket with a pre-signed POST whose policy pins the exact key (under the
# page's session), JPEG only, and a size cap. The agent only reads keys under the caller's session.

UPLOAD_MAX_BYTES = 4 * 1024 * 1024
UPLOAD_TTL_SECONDS = 120
_UPLOAD_KEY = re.compile(r"^uploads/(?P<session>[A-Za-z0-9-]+)/[0-9a-f]{32}\.jpg$")


def upload_key(session_id: str) -> str:
    return f"uploads/{session_id}/{uuid.uuid4().hex}.jpg"


def owns_upload(session_id: str, key: Any) -> bool:
    match = _UPLOAD_KEY.match(key) if isinstance(key, str) else None
    return bool(match) and match.group("session") == session_id


def _s3():
    import boto3
    from botocore.config import Config as BotoConfig

    return boto3.client("s3", region_name="us-east-1", config=BotoConfig(signature_version="s3v4"))


def upload_url(cfg: Config, req: Request, s3: Any = None) -> Response:
    bucket = os.environ.get("UPLOADS_BUCKET", "")
    if not bucket:
        raise HttpError(503, "Photo uploads are not configured")
    key = upload_key(chat_session_id(req, req.json()))
    post = (s3 or _s3()).generate_presigned_post(
        Bucket=bucket,
        Key=key,
        Fields={"Content-Type": "image/jpeg"},
        Conditions=[{"Content-Type": "image/jpeg"}, ["content-length-range", 1, UPLOAD_MAX_BYTES]],
        ExpiresIn=UPLOAD_TTL_SECONDS,
    )
    return json_response({"url": post["url"], "fields": post["fields"], "key": key, "maxBytes": UPLOAD_MAX_BYTES})
