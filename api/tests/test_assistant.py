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


CHAT_ID = "0b7a9c1e-2d3f-4a5b-9c6d-7e8f90a1b2c3"


def connect(cfg, cookies=None, headers=ORIGIN, chat_id=CHAT_ID, **extra):
    body = {"chatId": chat_id, **extra}
    event = make_event("POST", "/api/assistant/connect", cookies=cookies, headers=headers, body=body)
    return dispatch(cfg, Request.from_event(event))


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
    assert conv == "user-1-chat-" + CHAT_ID.replace("-", "")  # same session as the page's text chat
    ticket = session.verify(q[assistant.TICKET_PARAM], KEY)
    assert ticket["sub"] == "user-1" and ticket["name"] == "Zach" and ticket["conv"] == conv


def test_voice_joins_the_pages_chat_session(cfg, configured):
    import json

    def sid(chat_id):
        url = json.loads(connect(cfg, cookies=session_cookie(), chat_id=chat_id).body)["url"]
        return parse_qs(urlparse(url).query)[assistant.SESSION_PARAM][0]

    other = "1c8b0d2f-3e4a-4b6c-8d7e-9f0a1b2c3d4e"
    assert sid(CHAT_ID) == sid(CHAT_ID) != sid(other)


def _ticket(resp):
    import json

    url = json.loads(resp.body)["url"]
    return session.verify(parse_qs(urlparse(url).query)[assistant.TICKET_PARAM][0], KEY)


def test_connect_puts_chosen_voice_in_ticket(cfg, configured):
    assert _ticket(connect(cfg, cookies=session_cookie(), voice="amy"))["voice"] == "amy"
    assert "voice" not in _ticket(connect(cfg, cookies=session_cookie()))
    assert "voice" not in _ticket(connect(cfg, cookies=session_cookie(), voice=""))


@pytest.mark.parametrize("voice", ["nobody", 7, ["amy"]])
def test_connect_rejects_unknown_voice(cfg, configured, voice):
    with pytest.raises(HttpError) as err:
        connect(cfg, cookies=session_cookie(), voice=voice)
    assert err.value.status == 400


def test_connect_requires_chat_id(cfg, configured):
    with pytest.raises(HttpError) as err:
        connect(cfg, cookies=session_cookie(), chat_id="nope")
    assert err.value.status == 400


# --- POST /api/assistant/message ---------------------------------------------------------------

CHAT = "6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab"


def message(cfg, body, cookies=None):
    event = make_event("POST", "/api/assistant/message", cookies=cookies, headers=ORIGIN, body=body)
    return dispatch(cfg, Request.from_event(event))


@pytest.fixture
def sent(monkeypatch, configured):
    calls = []

    def fake_post(url, headers, body):
        calls.append((url, {k.lower(): v for k, v in headers.items()}, body))
        return {"reply": "You have three potatoes."}

    monkeypatch.setattr(assistant, "_post", fake_post)
    return calls


def test_message_relays_signed_request_with_session_bound_ticket(cfg, sent):
    import json

    resp = message(cfg, {"text": "  what's in the pantry? ", "chatId": CHAT}, cookies=session_cookie(name="Zach"))
    assert json.loads(resp.body) == {"reply": "You have three potatoes."}
    url, headers, body = sent[0]
    assert (
        url
        == f"https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/{assistant.quote(ARN, safe='')}/invocations?qualifier=DEFAULT"
    )
    assert headers["authorization"].startswith("AWS4-HMAC-SHA256 ") and headers["x-amz-security-token"] == "token"
    sid = headers[assistant.SESSION_PARAM.lower()]
    assert sid == "user-1-chat-" + CHAT.replace("-", "") and len(sid) >= 33
    claims = session.verify(headers[assistant.TICKET_PARAM.lower()], KEY)
    assert claims["conv"] == sid and claims["name"] == "Zach"
    assert json.loads(body) == {"text": "what's in the pantry?"}


@pytest.mark.parametrize(
    "body,status",
    [
        ({"chatId": CHAT}, 400),
        ({"text": "   ", "chatId": CHAT}, 400),
        ({"text": "x" * 2001, "chatId": CHAT}, 400),
        ({"text": "hi", "chatId": "not-a-uuid"}, 400),
        ({"text": "hi"}, 400),
    ],
)
def test_message_validation(cfg, sent, body, status):
    with pytest.raises(HttpError) as err:
        message(cfg, body, cookies=session_cookie())
    assert err.value.status == status and sent == []


def test_message_requires_session(cfg, sent):
    with pytest.raises(HttpError) as err:
        message(cfg, {"text": "hi", "chatId": CHAT})
    assert err.value.status == 401


def test_message_agent_errors_are_502(cfg, monkeypatch, configured):
    monkeypatch.setattr(assistant, "_post", lambda *a: {"error": "unauthorized"})
    with pytest.raises(HttpError) as err:
        message(cfg, {"text": "hi", "chatId": CHAT}, cookies=session_cookie())
    assert err.value.status == 502

    def boom(*a):
        raise OSError("timed out")

    monkeypatch.setattr(assistant, "_post", boom)
    with pytest.raises(HttpError) as err:
        message(cfg, {"text": "hi", "chatId": CHAT}, cookies=session_cookie())
    assert err.value.status == 502


def test_message_warm_up_relays_without_text(cfg, monkeypatch, configured):
    import json

    seen = []
    monkeypatch.setattr(assistant, "_post", lambda url, headers, body: seen.append(json.loads(body)) or {"warm": True})
    resp = message(cfg, {"warm": True, "chatId": CHAT}, cookies=session_cookie())
    assert json.loads(resp.body) == {"warm": True} and seen == [{"warm": True}]


# --- Photos --------------------------------------------------------------------------------------


def upload_url(cfg, chat_id=CHAT):
    event = make_event(
        "POST", "/api/assistant/upload-url", cookies=session_cookie(), headers=ORIGIN, body={"chatId": chat_id}
    )
    return dispatch(cfg, Request.from_event(event))


def test_upload_url_is_a_restricted_presigned_post(cfg, monkeypatch):
    import base64
    import json

    import boto3

    monkeypatch.setenv("UPLOADS_BUCKET", "test-uploads")
    s3 = boto3.client("s3", region_name="us-east-1", aws_access_key_id="AKIDEXAMPLE", aws_secret_access_key="secret")
    monkeypatch.setattr(assistant, "_s3", lambda: s3)
    body = json.loads(upload_url(cfg).body)
    sid = "user-1-chat-" + CHAT.replace("-", "")
    assert body["key"].startswith(f"uploads/{sid}/") and body["key"].endswith(".jpg")
    assert assistant.owns_upload(sid, body["key"])
    policy = json.loads(base64.b64decode(body["fields"]["policy"]))
    assert {"key": body["key"]} in policy["conditions"]
    assert {"Content-Type": "image/jpeg"} in policy["conditions"]
    assert ["content-length-range", 1, assistant.UPLOAD_MAX_BYTES] in policy["conditions"]


def test_message_accepts_only_this_chats_photos(cfg, sent):
    import json

    sid = "user-1-chat-" + CHAT.replace("-", "")
    mine = f"uploads/{sid}/{'a' * 32}.jpg"
    message(cfg, {"text": "add these", "chatId": CHAT, "imageKey": mine}, cookies=session_cookie())  # older pages
    assert json.loads(sent[-1][2]) == {"text": "add these", "imageKeys": [mine]}
    message(cfg, {"text": "", "chatId": CHAT, "imageKey": mine}, cookies=session_cookie())  # photo alone is fine
    for bad in (
        f"uploads/user-2-chat-{'b' * 32}/{'a' * 32}.jpg",  # someone else's session
        f"uploads/{sid}/../x.jpg",
        "uploads/x.png",
        123,
    ):
        with pytest.raises(HttpError) as err:
            message(cfg, {"text": "hi", "chatId": CHAT, "imageKey": bad}, cookies=session_cookie())
        assert err.value.status == 400


def test_message_relays_up_to_five_photos(cfg, sent):
    import json

    sid = "user-1-chat-" + CHAT.replace("-", "")
    keys = [f"uploads/{sid}/{c * 32}.jpg" for c in "abcde"]
    message(cfg, {"text": "", "chatId": CHAT, "imageKeys": keys}, cookies=session_cookie())
    assert json.loads(sent[-1][2]) == {"text": "", "imageKeys": keys}
    for bad in ([*keys, f"uploads/{sid}/{'f' * 32}.jpg"], [keys[0], keys[0]], keys[0]):
        with pytest.raises(HttpError) as err:
            message(cfg, {"text": "hi", "chatId": CHAT, "imageKeys": bad}, cookies=session_cookie())
        assert err.value.status == 400


def test_message_passes_a_proposal_through(cfg, monkeypatch, configured):
    import json

    proposal = {"id": "a" * 32, "status": "pending", "rows": [{"index": 0, "action": "add", "name": "milk"}]}
    monkeypatch.setattr(assistant, "_post", lambda *a: {"reply": "Here's what I see.", "proposal": proposal})
    body = json.loads(message(cfg, {"text": "add these", "chatId": CHAT}, cookies=session_cookie()).body)
    assert body == {"reply": "Here's what I see.", "proposal": proposal}


def apply_req(cfg, body, cookies=None):
    event = make_event("POST", "/api/assistant/apply", cookies=cookies, headers=ORIGIN, body=body)
    return dispatch(cfg, Request.from_event(event))


def test_apply_relays_to_the_chat_session(cfg, monkeypatch, configured):
    import json

    calls = []
    result = {
        "applied": ["added milk (2 L, fridge)"],
        "failed": [],
        "skipped": [],
        "summary": "Done",
        "status": "applied",
    }

    def fake_post(url, headers, body):
        calls.append(({k.lower(): v for k, v in headers.items()}, json.loads(body)))
        return {"applied": result}

    monkeypatch.setattr(assistant, "_post", fake_post)
    rows = [{"index": 0, "quantity": 2}]
    resp = apply_req(cfg, {"chatId": CHAT, "proposalId": "a" * 32, "rows": rows}, cookies=session_cookie())
    assert json.loads(resp.body) == result
    headers, payload = calls[0]
    assert headers[assistant.SESSION_PARAM.lower()] == "user-1-chat-" + CHAT.replace("-", "")
    assert payload == {"apply": {"proposalId": "a" * 32, "rows": rows, "dismiss": False}}
    apply_req(cfg, {"chatId": CHAT, "proposalId": "a" * 32, "rows": [], "revision": 4}, cookies=session_cookie())
    assert calls[1][1]["apply"]["revision"] == 4


def test_apply_validates_and_maps_agent_errors_to_409(cfg, monkeypatch, configured):
    monkeypatch.setattr(assistant, "_post", lambda *a: {"error": "That proposal was already applied."})
    with pytest.raises(HttpError) as err:
        apply_req(cfg, {"chatId": CHAT, "proposalId": "a" * 32, "rows": []})
    assert err.value.status == 401
    for bad in (
        {"proposalId": "nope", "rows": []},
        {"proposalId": "a" * 32, "rows": "x"},
        {"proposalId": "a" * 32, "rows": [], "revision": "2"},
        {"proposalId": "a" * 32, "rows": [], "revision": 0},
        {"proposalId": "a" * 32, "rows": [], "revision": True},
    ):
        with pytest.raises(HttpError) as err:
            apply_req(cfg, {"chatId": CHAT, **bad}, cookies=session_cookie())
        assert err.value.status == 400
    with pytest.raises(HttpError) as err:
        apply_req(cfg, {"chatId": CHAT, "proposalId": "a" * 32, "rows": []}, cookies=session_cookie())
    assert err.value.status == 409 and err.value.message == "That proposal was already applied."
