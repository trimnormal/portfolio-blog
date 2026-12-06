"""Proposals: the session's open draft, built from any channel, applied once from the card or in words."""

import json

import pytest
from familyapi.kitchen import KitchenStore
from test_manager_tools import FakeTable

from household_agent import proposals
from household_agent.manager import HouseholdManager, proposal_tools


@pytest.fixture
def store():
    s = KitchenStore(FakeTable())
    s.milk = s.create({"name": "whole milk", "quantity": 1, "unit": "L", "location": "fridge"}, "Zach")
    s.eggs = s.create({"name": "eggs", "quantity": 6, "location": "fridge"}, "Zach")
    return s


def quantities(store):
    return {i["name"]: float(i["quantity"]) for i in store.list()}


def test_build_fills_existing_items_and_reports_bad_rows(store):
    proposal, problems = proposals.build(
        [
            {"action": "add", "name": "bananas", "quantity": 6, "location": "pantry", "note": "maybe 5"},
            {"action": "increase", "item_id": store.milk["id"], "quantity": 2},
            {"action": "increase", "item_id": "not-an-id", "quantity": 1},
            {"action": "add", "name": "yogurt", "location": "garage"},
            {"action": "add", "name": "ham", "expires": "next week"},
            {"action": "eat", "name": "cake"},
        ],
        store,
    )
    rows = proposal.public()["rows"]
    assert [(r["action"], r["name"]) for r in rows] == [("add", "bananas"), ("increase", "whole milk")]
    assert rows[1]["current"] == 1 and rows[1]["unit"] == "L" and rows[0]["note"] == "maybe 5"
    assert len(problems) == 4 and all(p.startswith("change ") for p in problems)
    assert proposals.build([], store) == (None, ["changes must be a non-empty list"])


def test_apply_selected_rows_with_edits_once(store):
    proposal, _ = proposals.build(
        [
            {"action": "add", "name": "bananas", "quantity": 6, "location": "pantry"},
            {"action": "increase", "item_id": store.milk["id"], "quantity": 2},
            {"action": "decrease", "item_id": store.eggs["id"], "quantity": 10},
            {"action": "add", "name": "pickles", "quantity": 1},
        ],
        store,
    )
    result = proposals.apply(
        proposal,
        [{"index": 0, "quantity": 5, "name": "ripe bananas"}, {"index": 1}, {"index": 2, "name": "ignored"}],
        store,
        "Zach",
    )
    assert result["skipped"] == ["pickles"] and result["failed"] == []
    assert result["applied"] == ["added ripe bananas (5, pantry)", "whole milk: 1 L → 3 L", "eggs: 6 → 0"]
    assert quantities(store) == {"ripe bananas": 5, "whole milk": 3, "eggs": 0}
    with pytest.raises(proposals.ProposalError, match="already applied"):
        proposals.apply(proposal, [{"index": 0}], store, "Zach")
    assert quantities(store) == {"ripe bananas": 5, "whole milk": 3, "eggs": 0}


def test_apply_reports_items_deleted_since_and_bad_input(store):
    proposal, _ = proposals.build([{"action": "remove", "item_id": store.eggs["id"]}], store)
    with pytest.raises(proposals.ProposalError):
        proposals.apply(proposal, [{"index": 7}], store, "Zach")
    assert proposal.status == "pending"  # bad input changes nothing
    store.delete(store.eggs["id"])
    result = proposals.apply(proposal, [{"index": 0}], store, "Zach")
    assert result["failed"] == ["eggs: no longer in the inventory"]


def test_merge_adds_to_matching_rows_and_appends_the_rest(store):
    proposal, _ = proposals.build(
        [
            {"action": "add", "name": "Greek yogurt", "quantity": 1, "unit": "tub", "location": "fridge"},
            {"action": "increase", "item_id": store.milk["id"], "quantity": 1, "note": "2 L bottle"},
        ],
        store,
    )
    first_ids = [r["rowId"] for r in proposal.rows]
    rows, problems = proposals.check(
        [
            {"action": "add", "name": "greek YOGURT", "quantity": 1, "unit": "Tub", "location": "fridge"},
            {
                "action": "add",
                "name": "Greek yogurt",
                "quantity": 1,
                "unit": "tub",
                "location": "fridge",
                "expires": "2026-12-20",
            },
            {"action": "increase", "item_id": store.milk["id"], "quantity": 0.5, "note": "half-size"},
            {"action": "add", "name": "eggs", "quantity": 12, "location": "fridge"},
        ],
        store,
    )
    assert problems == [] and proposal.merge(rows) == []
    got = [(r["action"], r["name"], r["quantity"], r.get("expires", "")) for r in proposal.rows]
    assert got == [
        ("add", "Greek yogurt", 2, ""),  # same item, unit and location: one row
        ("increase", "whole milk", 1.5, ""),
        ("add", "Greek yogurt", 1, "2026-12-20"),  # a different date is a different row
        ("add", "eggs", 12, ""),
    ]
    assert proposal.rows[1]["note"] == "2 L bottle; half-size"
    assert [r["rowId"] for r in proposal.rows[:2]] == first_ids  # the card keeps its edits by rowId
    assert len({r["rowId"] for r in proposal.rows}) == 4 and proposal.revision == 2


def test_rows_repeated_in_one_call_merge(store):
    proposal, _ = proposals.build([{"action": "add", "name": "lime", "quantity": 1}] * 3, store)
    assert [(r["name"], r["quantity"]) for r in proposal.rows] == [("lime", 3)] and proposal.revision == 1


def test_revise_edits_and_drops_rows(store):
    proposal, _ = proposals.build(
        [
            {"action": "add", "name": "pickles", "quantity": 1},
            {"action": "add", "name": "milk", "quantity": 1, "unit": "L", "location": "fridge"},
            {"action": "decrease", "item_id": store.eggs["id"], "quantity": 2},
        ],
        store,
    )
    problems = proposal.revise(
        [
            {"index": 0, "drop": True},
            {"index": 1, "name": "oat milk", "quantity": 2, "expires": "2026-12-24", "itemId": "sneaky"},
            {"index": 2, "quantity": 3, "name": "ignored for existing items"},
            {"index": 1, "location": "garage"},
            {"index": 9, "quantity": 1},
        ]
    )
    assert problems[0].startswith("row 1 (oat milk): location") and problems[1] == "no row 9"
    assert [(r["action"], r["name"], r["quantity"]) for r in proposal.rows] == [
        ("add", "oat milk", 2),
        ("decrease", "eggs", 3),
    ]
    assert proposal.rows[0]["expires"] == "2026-12-24" and "itemId" not in proposal.rows[0]
    assert proposal.revise([]) == ["edits must be a non-empty list"]


def test_a_stale_card_cannot_apply(store):
    proposal, _ = proposals.build([{"action": "add", "name": "lime", "quantity": 1}], store)
    proposal.merge(proposals.check([{"action": "add", "name": "lemon", "quantity": 2}], store)[0])
    with pytest.raises(proposals.ProposalError, match="changed since"):
        proposals.apply(proposal, [{"index": 0}], store, "Zach", revision=1)
    assert proposal.status == "pending"
    result = proposals.apply(proposal, [{"index": 0}, {"index": 1}], store, "Zach", revision=2)
    assert result["applied"] == ["added lime (1, pantry)", "added lemon (2, pantry)"]
    with pytest.raises(proposals.ProposalError, match="already applied"):
        proposal.merge([])


def test_a_full_draft_reports_what_did_not_fit(store):
    proposal, _ = proposals.build([{"action": "add", "name": f"item {n}"} for n in range(proposals.MAX_ROWS)], store)
    problems = proposal.merge(proposals.check([{"action": "add", "name": "one more"}], store)[0])
    assert problems == [f"one more: the proposal is full ({proposals.MAX_ROWS} rows); apply it first"]


class Manager(HouseholdManager):
    """A HouseholdManager whose "model" runs a scripted list of tool calls per turn."""

    def __init__(self, store):
        import threading
        from types import SimpleNamespace

        self._lock, self.store, self.actor, self.proposals = threading.Lock(), store, "Zach", {}
        self._draft, self.draft_touched, self.latest_photos = None, False, []
        self.turns: list = []
        self.tools = {t.tool_name: t._tool_func for t in proposal_tools(self)}
        manager = self

        class FakeAgent(SimpleNamespace):
            def __call__(self, prompt):
                text = prompt if isinstance(prompt, str) else prompt[0]["text"]
                self.messages.append({"role": "user", "content": [{"text": text}]})
                for name, kwargs in manager.turns.pop(0):
                    manager.last = json.loads(manager.tools[name](**kwargs))
                self.messages.append({"role": "assistant", "content": [{"text": "ok"}]})
                return "ok"

        self.agent = FakeAgent(messages=[])

    def turn(self, request, *calls, channel="typed"):
        self.turns.append(list(calls))
        return self.ask_with_proposal(request, channel)[1]


def add(name, quantity=1, **kw):
    return {"action": "add", "name": name, "quantity": quantity, **kw}


def test_every_channel_builds_one_draft(store):
    m = Manager(store)
    first = m.turn("[2 photos attached] unpacking", ("propose_changes", {"changes": [add("lime"), add("lemon")]}))
    spoken = m.turn(
        "also three eggs",
        ("propose_changes", {"changes": [{"action": "increase", "item_id": store.eggs["id"], "quantity": 3}]}),
        channel="spoken",
    )
    again = m.turn("[photo attached]", ("propose_changes", {"changes": [add("lime")]}))
    assert first["id"] == spoken["id"] == again["id"] and len(m.proposals) == 1
    assert [(r["name"], r["quantity"]) for r in again["rows"]] == [("lime", 2), ("lemon", 1), ("eggs", 3)]
    assert (first["revision"], spoken["revision"], again["revision"]) == (1, 2, 3)
    assert m.turn("what's in the fridge?") is None  # untouched: no card update

    fixed = m.turn(
        "skip the lemon, just one lime",
        ("revise_proposal", {"edits": [{"index": 1, "drop": True}, {"index": 0, "quantity": 1}]}),
    )
    assert [(r["name"], r["quantity"]) for r in fixed["rows"]] == [("lime", 1), ("eggs", 3)]
    done = m.turn("that's everything", ("apply_proposal", {}), channel="spoken")
    assert done["status"] == "applied"  # returned so the page can close the card
    assert m.last["applied"] == ["added lime (1, pantry)", "eggs: 6 → 9"]
    assert m.draft is None

    later = m.turn("[photo attached]", ("propose_changes", {"changes": [add("basil")]}))
    assert later["id"] != first["id"] and [r["name"] for r in later["rows"]] == ["basil"]


def test_card_apply_is_recorded_in_the_conversation(store):
    m = Manager(store)
    pid = m.turn(
        "add these",
        ("propose_changes", {"changes": [{"action": "increase", "item_id": store.milk["id"], "quantity": 2}]}),
    )["id"]
    with pytest.raises(proposals.ProposalError, match="changed since"):
        m.resolve_proposal(pid, [{"index": 0}], revision=7)

    result = m.resolve_proposal(pid, [{"index": 0}], revision=1)
    assert result["status"] == "applied" and result["summary"] == "Done: whole milk: 1 L → 3 L"
    assert m.agent.messages[-2]["content"][0]["text"] == "[typed] Applied the proposal from the card."
    assert m.recent_exchanges()[-2:] == [
        {"role": "user", "content": [{"text": "Applied the proposal from the card."}]},
        {"role": "assistant", "content": [{"text": "Done: whole milk: 1 L → 3 L"}]},
    ]
    # Confirming in words afterwards can't apply it again: there's no open draft any more.
    assert "no open draft" in json.loads(m.tools["apply_proposal"]())["error"]
    with pytest.raises(proposals.ProposalError, match="already applied"):
        m.resolve_proposal(pid, [], dismiss=True)
    assert quantities(store)["whole milk"] == 3


def test_dismiss_changes_nothing(store):
    m = Manager(store)
    pid = m.turn("x", ("propose_changes", {"changes": [{"action": "remove", "item_id": store.eggs["id"]}]}))["id"]
    m.turn("also a lime", ("propose_changes", {"changes": [add("lime")]}))
    with pytest.raises(proposals.ProposalError, match="changed since"):
        m.resolve_proposal(pid, [], dismiss=True, revision=1)  # don't throw away rows the card never showed
    result = m.resolve_proposal(pid, [], dismiss=True, revision=2)
    assert result["status"] == "dismissed" and result["skipped"] == ["eggs", "lime"]
    assert quantities(store) == {"whole milk": 1, "eggs": 6}
    with pytest.raises(proposals.ProposalError, match="expired"):
        m.resolve_proposal("f" * 32, [])
    assert "no open draft" in json.loads(m.tools["revise_proposal"](edits=[{"index": 0}]))["error"]
