from familyapi import session

from household_agent import ticket

KEY = "ticket-test-key"


def make(payload, ttl=120, key=KEY):
    return session.sign(payload, key, ttl)


def test_valid_ticket():
    caller = ticket.verify(make({"sub": "u1", "name": "Zach", "conv": "c" * 40}), KEY)
    assert caller == ticket.Caller(sub="u1", name="Zach", conversation_id="c" * 40)


def test_name_defaults():
    assert ticket.verify(make({"sub": "u1", "conv": "c" * 40}), KEY).name == "a family member"


def test_voice():
    assert ticket.verify(make({"sub": "u1", "conv": "c" * 40, "voice": "amy"}), KEY).voice == "amy"
    assert ticket.verify(make({"sub": "u1", "conv": "c" * 40}), KEY).voice is None
    assert ticket.verify(make({"sub": "u1", "conv": "c" * 40, "voice": "nobody"}), KEY).voice is None


def test_rejects_bad_tickets():
    good = make({"sub": "u1", "name": "Zach", "conv": "c" * 40})
    flipped = good[:-1] + ("0" if good[-1] != "0" else "1")
    for bad in (
        None,
        "",
        "garbage",
        flipped,
        make({"sub": "u1", "conv": "c" * 40}, key="other-key"),
        make({"sub": "u1", "conv": "c" * 40}, ttl=-5),
        make({"name": "no sub", "conv": "c" * 40}),
        make({"sub": "u1"}),
    ):  # no conversation id
        assert ticket.verify(bad, KEY) is None
