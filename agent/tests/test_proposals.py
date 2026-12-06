"""Photo proposals: building from the model's changes, applying once from the card or in words."""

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


class Manager(HouseholdManager):
    """A HouseholdManager without a model: just the parts the card and tools use."""

    def __init__(self, store):
        import threading
        from types import SimpleNamespace

        self._lock, self.store, self.actor, self.proposals = threading.Lock(), store, "Zach", {}
        self._turn_proposal = None
        self.agent = SimpleNamespace(
            messages=[
                {"role": "user", "content": [{"text": "[typed] [photo attached] add these"}]},
                {"role": "assistant", "content": [{"text": "Here's what I see."}]},
            ]
        )


def test_card_apply_is_recorded_in_the_conversation(store):
    m = Manager(store)
    propose, apply_words = (t._tool_func for t in proposal_tools(m))
    out = json.loads(propose([{"action": "increase", "item_id": store.milk["id"], "quantity": 2}]))
    pid = out["proposal_id"]
    assert m._turn_proposal.id == pid and out["problems"] == []

    result = m.resolve_proposal(pid, [{"index": 0}])
    assert result["status"] == "applied" and result["summary"] == "Done: whole milk: 1 L → 3 L"
    assert m.agent.messages[-2]["content"][0]["text"] == "[typed] Applied the photo proposal from the card."
    assert m.recent_exchanges()[-2:] == [
        {"role": "user", "content": [{"text": "Applied the photo proposal from the card."}]},
        {"role": "assistant", "content": [{"text": "Done: whole milk: 1 L → 3 L"}]},
    ]
    # Confirming the same proposal in words afterwards can't apply it again.
    assert "already applied" in json.loads(apply_words(pid))["error"]
    with pytest.raises(proposals.ProposalError):
        m.resolve_proposal(pid, [], dismiss=True)
    assert quantities(store)["whole milk"] == 3


def test_confirming_in_words_skips_and_corrects(store):
    m = Manager(store)
    propose, apply_words = (t._tool_func for t in proposal_tools(m))
    pid = json.loads(
        propose(
            [
                {"action": "add", "name": "pickles", "quantity": 1},
                {"action": "increase", "item_id": store.milk["id"], "quantity": 3},
            ]
        )
    )["proposal_id"]
    out = json.loads(apply_words(pid, skip=[0], quantities={"1": 1}))
    assert out["applied"] == ["whole milk: 1 L → 2 L"] and out["skipped"] == ["pickles"]
    with pytest.raises(proposals.ProposalError, match="already applied"):
        m.resolve_proposal(pid, [{"index": 0}])


def test_dismiss_changes_nothing(store):
    m = Manager(store)
    propose, _ = (t._tool_func for t in proposal_tools(m))
    pid = json.loads(propose([{"action": "remove", "item_id": store.eggs["id"]}]))["proposal_id"]
    result = m.resolve_proposal(pid, [{"index": 0}], dismiss=True)
    assert result["status"] == "dismissed" and result["applied"] == []
    assert quantities(store) == {"whole milk": 1, "eggs": 6}
    with pytest.raises(proposals.ProposalError, match="expired"):
        m.resolve_proposal("f" * 32, [])
