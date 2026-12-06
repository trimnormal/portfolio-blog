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

import os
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


def presigned_ws_url(runtime_arn: str, region: str, query: dict[str, str], credentials: Any,
                     expires: int = URL_TTL_SECONDS) -> str:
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


def connect(cfg: Config, req: Request, credentials: Any = None) -> Response:
    assert req.user is not None
    runtime_arn = os.environ.get("AGENT_RUNTIME_ARN", "")
    if not runtime_arn:
        raise HttpError(503, "Assistant is not configured")

    conversation_id = f"{req.user['sub']}-{uuid.uuid4().hex}"  # AgentCore needs 33+ chars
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
