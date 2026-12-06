"""Who is on the line: verify the ticket the API Lambda put in the pre-signed WebSocket URL.

The Lambda signs {sub, name, conv, voice?} with the same HMAC key as the site session cookie
(familyapi.session) and passes it as the custom header
X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket. The pre-signed URL's SigV4 signature already
covers it; verifying the HMAC here is a second, independent check.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import cache

from familyapi import session
from familyapi.assistant import VOICES

TICKET_HEADER = "x-amzn-bedrock-agentcore-runtime-custom-ticket"


@dataclass(frozen=True)
class Caller:
    sub: str
    name: str
    conversation_id: str
    voice: str | None = None  # Nova Sonic voice ID chosen in the page's settings


@cache
def session_key() -> str:
    """SESSION_KEY for local dev; the shared SSM SecureString when deployed."""
    if key := os.environ.get("SESSION_KEY"):
        return key
    import boto3

    param = boto3.client("ssm").get_parameter(Name=os.environ["SECRETS_PARAM"], WithDecryption=True)
    return json.loads(param["Parameter"]["Value"])["session_key"]


def verify(token: str | None, key: str | None = None) -> Caller | None:
    data = session.verify(token, key or session_key())
    if not data or not data.get("sub") or not data.get("conv"):
        return None
    return Caller(
        sub=data["sub"],
        name=data.get("name") or "a family member",
        conversation_id=data["conv"],
        voice=data.get("voice") if data.get("voice") in VOICES else None,
    )
