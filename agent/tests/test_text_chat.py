from types import SimpleNamespace

import pytest
from familyapi import session

from household_agent import main, ticket

KEY = "text-chat-key"
SID = "user-1-chat-" + "a" * 32


@pytest.fixture(autouse=True)
def fixed_key(monkeypatch):
    monkeypatch.setattr(ticket, "session_key", lambda: KEY)


class FakeManager:
    def __init__(self, reply="You have three potatoes.", error=None):
        self.reply, self.error, self.asked = reply, error, []

    def ask_sync(self, text):
        self.asked.append(text)
        if self.error:
            raise self.error
        return self.reply


def ctx(token, session_id=SID):
    return SimpleNamespace(session_id=session_id,
                           request_headers={"X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket": token} if token else {})


def token_for(conv=SID, key=KEY):
    return session.sign({"sub": "user-1", "name": "Zach", "conv": conv}, key, 120)


def test_valid_ticket_gets_reply_and_text_is_trimmed():
    fake = FakeManager()
    out = main.handle_text({"text": "  what's in the pantry?  "}, ctx(token_for()), make_manager=lambda sid, c: fake)
    assert out == {"reply": "You have three potatoes."}
    assert fake.asked == ["what's in the pantry?"]


@pytest.mark.parametrize("context", [
    ctx(None),                                   # no ticket
    ctx("garbage"),                              # not a ticket
    ctx(token_for(key="someone-elses-key")),     # forged
    ctx(token_for(conv="user-1-chat-other")),    # issued for a different session
    ctx(token_for(), session_id=None),           # no session
])
def test_refuses_bad_tickets(context):
    fake = FakeManager()
    assert main.handle_text({"text": "hi"}, context, make_manager=lambda sid, c: fake) == {"error": "unauthorized"}
    assert fake.asked == []


@pytest.mark.parametrize("payload", [{}, {"text": "   "}, {"text": 5}, ["text"]])
def test_requires_text(payload):
    assert main.handle_text(payload, ctx(token_for()), make_manager=lambda sid, c: FakeManager()) == {"error": "text is required"}


def test_warm_up_needs_valid_ticket_and_skips_the_model():
    fake = FakeManager()
    assert main.handle_text({"warm": True}, ctx(token_for()), make_manager=lambda sid, c: fake) == {"warm": True}
    assert main.handle_text({"warm": True}, ctx("garbage"), make_manager=lambda sid, c: fake) == {"error": "unauthorized"}
    assert fake.asked == []


def test_manager_failure_is_friendly():
    out = main.handle_text({"text": "hi"}, ctx(token_for()), make_manager=lambda sid, c: FakeManager(error=RuntimeError("boom")))
    assert out == {"error": "The household manager is unavailable right now."}
