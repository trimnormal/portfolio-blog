from urllib.parse import parse_qs, unquote, urlparse

import pytest
from botocore.credentials import Credentials

from conftest import KEY, make_event, session_cookie
from familyapi import assistant, session
from familyapi.handler import dispatch
from familyapi.web import HttpError, Request

ARN = "arn:aws:bedrock-agentcore:us-east-1:000000000000:runtime/household_agent-abc123"
ORIGIN = {"origin": "https://example.com"}


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AGENT_RUNTIME_ARN", ARN)
    monkeypatch.setattr(assistant, "_credentials", lambda: Credentials("AKIDEXAMPLE", "secret", "token"))


def connect(cfg, cookies=None, headers=ORIGIN):
    return dispatch(cfg, Request.from_event(make_event("POST", "/api/assistant/connect", cookies=cookies, headers=headers)))


def test_requires_session(cfg, configured):
    with pytest.raises(HttpError) as err:
        connect(cfg)
    assert err.value.status == 401


def test_requires_same_origin(cfg, configured):
    with pytest.raises(HttpError) as err:
        connect(cfg, cookies=session_cookie(), headers={"origin": "https://evil.example"})
    assert err.value.status == 403


def test_unconfigured_is_503(cfg, monkeypatch):
    monkeypatch.delenv("AGENT_RUNTIME_ARN", raising=False)
    with pytest.raises(HttpError) as err:
        connect(cfg, cookies=session_cookie())
    assert err.value.status == 503


def test_returns_presigned_url_with_verifiable_ticket(cfg, configured):
    import json
    body = json.loads(connect(cfg, cookies=session_cookie(name="Zach")).body)
    url = urlparse(body["url"])
    assert body["expiresIn"] == 60
    assert url.scheme == "wss" and url.netloc == "bedrock-agentcore.us-east-1.amazonaws.com"
    assert unquote(url.path) == f"/runtimes/{ARN}/ws" and "%3A" in url.path  # ARN percent-encoded
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert q["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256" and q["X-Amz-Expires"] == "60" and q["X-Amz-Signature"]
    assert q["X-Amz-Security-Token"] == "token"
    conv = q[assistant.SESSION_PARAM]
    assert conv.startswith("user-1-") and len(conv) >= 33
    ticket = session.verify(q[assistant.TICKET_PARAM], KEY)
    assert ticket["sub"] == "user-1" and ticket["name"] == "Zach" and ticket["conv"] == conv


def test_each_connect_gets_a_new_conversation(cfg, configured):
    import json
    urls = [json.loads(connect(cfg, cookies=session_cookie()).body)["url"] for _ in range(2)]
    convs = {parse_qs(urlparse(u).query)[assistant.SESSION_PARAM][0] for u in urls}
    assert len(convs) == 2
