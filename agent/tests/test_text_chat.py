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

    def ask_with_proposal(self, text, channel="typed", images=None):
        self.asked.append(text)
        self.channel = channel
        self.images = images
        if self.error:
            raise self.error
        return self.reply, None


def ctx(token, session_id=SID):
    return SimpleNamespace(
        session_id=session_id,
        request_headers={"X-Amzn-Bedrock-AgentCore-Runtime-Custom-Ticket": token} if token else {},
    )


def token_for(conv=SID, key=KEY):
    return session.sign({"sub": "user-1", "name": "Zach", "conv": conv}, key, 120)


def test_valid_ticket_gets_reply_and_text_is_trimmed():
    fake = FakeManager()
    out = main.handle_text({"text": "  what's in the pantry?  "}, ctx(token_for()), make_manager=lambda sid, c: fake)
    assert out == {"reply": "You have three potatoes."}
    assert fake.asked == ["what's in the pantry?"] and fake.channel == "typed"


@pytest.mark.parametrize(
    "context",
    [
        ctx(None),  # no ticket
        ctx("garbage"),  # not a ticket
        ctx(token_for(key="someone-elses-key")),  # forged
        ctx(token_for(conv="user-1-chat-other")),  # issued for a different session
        ctx(token_for(), session_id=None),  # no session
    ],
)
def test_refuses_bad_tickets(context):
    fake = FakeManager()
    assert main.handle_text({"text": "hi"}, context, make_manager=lambda sid, c: fake) == {"error": "unauthorized"}
    assert fake.asked == []


@pytest.mark.parametrize("payload", [{}, {"text": "   "}, {"text": 5}, ["text"]])
def test_requires_text(payload):
    assert main.handle_text(payload, ctx(token_for()), make_manager=lambda sid, c: FakeManager()) == {
        "error": "text is required"
    }


def test_warm_up_needs_valid_ticket_and_skips_the_model():
    fake = FakeManager()
    assert main.handle_text({"warm": True}, ctx(token_for()), make_manager=lambda sid, c: fake) == {"warm": True}
    assert main.handle_text({"warm": True}, ctx("garbage"), make_manager=lambda sid, c: fake) == {
        "error": "unauthorized"
    }
    assert fake.asked == []


def test_manager_failure_is_friendly():
    out = main.handle_text(
        {"text": "hi"}, ctx(token_for()), make_manager=lambda sid, c: FakeManager(error=RuntimeError("boom"))
    )
    assert out == {"error": "The household manager is unavailable right now."}


def test_voice_tickets_are_bound_to_the_websocket_session():
    good = token_for()
    assert main.caller_for_session(good, SID).conversation_id == SID
    assert main.caller_for_session(good, "user-1-chat-" + "b" * 32) is None  # replayed elsewhere
    assert main.caller_for_session(good, None) is None  # no session header
    assert main.caller_for_session(None, SID) is None


def test_typed_and_spoken_share_one_manager_per_session(monkeypatch):
    made = []

    class Stub:
        def __init__(self, store, name):
            made.append(name)

    monkeypatch.setattr(main, "HouseholdManager", Stub)
    monkeypatch.setattr(main, "kitchen_table", lambda: None)
    main._SESSIONS.clear()
    caller = ticket.Caller(sub="user-1", name="Zach", conversation_id=SID)
    first = main.session_manager(SID, caller)
    assert main.session_manager(SID, caller) is first  # same session -> same manager
    assert main.session_manager(SID + "x", caller) is not first
    assert made == ["Zach", "Zach"]


def test_recent_exchanges_keeps_only_human_turns():
    from household_agent.manager import HouseholdManager

    m = HouseholdManager.__new__(HouseholdManager)
    m.agent = SimpleNamespace(
        messages=[
            {"role": "user", "content": [{"text": "[typed] What's in the pantry?"}]},
            {"role": "assistant", "content": [{"toolUse": {"toolUseId": "1", "name": "kitchen_list", "input": {}}}]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": "1", "content": [{"text": "[...]"}]}}]},
            {"role": "assistant", "content": [{"text": "Just potatoes, 3 of them."}]},
            {"role": "user", "content": [{"text": "[spoken] thanks"}]},  # unanswered: dropped
        ]
    )
    assert m.recent_exchanges() == [
        {"role": "user", "content": [{"text": "What's in the pantry?"}]},
        {"role": "assistant", "content": [{"text": "Just potatoes, 3 of them."}]},
    ]


# --- Photos -----------------------------------------------------------------------------------------


def jpeg(*segments):
    """SOI + segments + SOS + scan data + EOI."""
    body = b"".join(bytes([0xFF, m]) + (len(d) + 2).to_bytes(2, "big") + d for m, d in segments)
    return b"\xff\xd8" + body + b"\xff\xda\x00\x02SCANDATA\xff\xd9"


def test_strip_app1_removes_exif_and_keeps_the_rest():
    from household_agent.photos import strip_app1

    original = jpeg((0xE0, b"JFIF\x00"), (0xE1, b"Exif\x00\x00GPS-SECRET"), (0xDB, b"QT"))
    cleaned = strip_app1(original)
    assert b"GPS-SECRET" not in cleaned and b"JFIF" in cleaned and b"QT" in cleaned
    assert cleaned.endswith(b"SCANDATA\xff\xd9")


@pytest.mark.parametrize("bad", [b"\x89PNG....", b"\xff\xd8\xff\xe1\x00\xff"])
def test_strip_app1_rejects_non_jpeg(bad):
    from household_agent.photos import PhotoError, strip_app1

    with pytest.raises(PhotoError):
        strip_app1(bad)


def test_photo_from_this_session_reaches_the_manager(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(main, "load_photo", lambda key: b"JPEGBYTES")
    key = f"uploads/{SID}/{'c' * 32}.jpg"
    out = main.handle_text({"text": "", "imageKey": key}, ctx(token_for()), make_manager=lambda sid, c: fake)
    assert out == {"reply": "You have three potatoes."}
    assert fake.images == [b"JPEGBYTES"] and fake.asked == ["What's in this photo?"]


def test_several_photos_reach_the_manager_in_order(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(main, "load_photo", lambda key: key[-6:].encode())
    keys = [f"uploads/{SID}/{c * 32}.jpg" for c in "abc"]
    out = main.handle_text({"text": "add these", "imageKeys": keys}, ctx(token_for()), make_manager=lambda s, c: fake)
    assert out == {"reply": "You have three potatoes."} and fake.images == [b"aa.jpg", b"bb.jpg", b"cc.jpg"]


@pytest.mark.parametrize(
    "keys",
    [
        [f"uploads/{SID}/{c * 32}.jpg" for c in "abcdef"],  # six
        [f"uploads/{SID}/{'a' * 32}.jpg"] * 2,  # duplicate
        [f"uploads/{SID}/{'a' * 32}.jpg", f"uploads/user-2-chat-{'b' * 32}/{'c' * 32}.jpg"],  # one foreign
        "not-a-list",
    ],
)
def test_bad_photo_sets_are_refused(monkeypatch, keys):
    fake = FakeManager()
    monkeypatch.setattr(main, "load_photo", lambda key: pytest.fail("must not load"))
    out = main.handle_text({"text": "hi", "imageKeys": keys}, ctx(token_for()), make_manager=lambda s, c: fake)
    assert "error" in out and fake.asked == []


def test_photo_from_another_session_is_refused(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(main, "load_photo", lambda key: pytest.fail("must not load"))
    other = f"uploads/user-2-chat-{'b' * 32}/{'c' * 32}.jpg"
    out = main.handle_text({"text": "add these", "imageKey": other}, ctx(token_for()), make_manager=lambda sid, c: fake)
    assert out == {"error": "unauthorized"} and fake.asked == []


def test_view_latest_photo_tool():
    from household_agent.manager import HouseholdManager

    m = HouseholdManager.__new__(HouseholdManager)
    m.latest_photos = []
    tool_fn = m._view_latest_photo_tool()._tool_func
    assert tool_fn()["status"] == "error"
    m.latest_photos = [b"ONE", b"TWO"]
    result = tool_fn()
    assert result["status"] == "success"
    assert [c["image"]["source"]["bytes"] for c in result["content"]] == [b"ONE", b"TWO"]


class ApplyManager:
    def __init__(self, error=None):
        self.error, self.calls = error, []

    def resolve_proposal(self, proposal_id, rows, dismiss=False, revision=None):
        self.calls.append((proposal_id, rows, dismiss, revision))
        if self.error:
            raise self.error
        return {"applied": ["x"], "status": "applied"}


def test_apply_payload_resolves_the_proposal_without_a_model_call():
    from household_agent import proposals

    fake = ApplyManager()
    payload = {"apply": {"proposalId": "a" * 32, "rows": [{"index": 0}]}}
    assert main.handle_text(payload, ctx(token_for()), make_manager=lambda s, c: fake) == {
        "applied": {"applied": ["x"], "status": "applied"}
    }
    assert fake.calls == [("a" * 32, [{"index": 0}], False, None)]
    main.handle_text({"apply": {**payload["apply"], "revision": 3}}, ctx(token_for()), make_manager=lambda s, c: fake)
    main.handle_text(
        {"apply": {**payload["apply"], "revision": True}}, ctx(token_for()), make_manager=lambda s, c: fake
    )
    assert [c[3] for c in fake.calls[1:]] == [3, None]
    used = ApplyManager(proposals.ProposalError("That proposal was already applied."))
    out = main.handle_text(payload, ctx(token_for()), make_manager=lambda s, c: used)
    assert out == {"error": "That proposal was already applied."}
    assert main.handle_text(payload, ctx("garbage"), make_manager=lambda s, c: fake) == {"error": "unauthorized"}


def test_spoken_draft_changes_are_pushed_to_the_page():
    import asyncio

    class SpokenManager:
        def __init__(self, draft):
            self.draft = draft

        def ask_with_proposal(self, request, channel="typed", images=None):
            assert channel == "spoken"
            return "Added the eggs.", self.draft

    async def run(draft, on_draft):
        tool_fn = main.make_household_manager_tool(SpokenManager(draft), on_draft)._tool_func
        return await tool_fn("also three eggs")

    pushed = []

    async def push(draft):
        pushed.append(draft)

    async def gone(draft):
        raise RuntimeError("socket closed")

    assert asyncio.run(run({"id": "d1"}, push)) == "Added the eggs." and pushed == [{"id": "d1"}]
    assert asyncio.run(run(None, push)) == "Added the eggs." and len(pushed) == 1
    assert asyncio.run(run({"id": "d1"}, gone)) == "Added the eggs."  # the reply still gets spoken
