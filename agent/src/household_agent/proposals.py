"""Proposals: inventory changes the family member reviews before anything is written.

Each session has at most one open draft (docs/adr/0019-one-open-draft-per-session.md). Every
channel adds to it: photos, photo batches, and what's said or typed while unpacking. Additions
merge into matching rows (the same new item, or the same existing item and action), so items
arriving one at a time build one list. The page shows the draft as a card with a checkbox and
editable fields per row; Apply (or a spoken/typed "yes") applies it exactly once through
KitchenStore, with no model call. Rows:

  add       a new item              quantity = starting amount
  increase  an existing item        quantity = amount to add
  decrease  an existing item        quantity = amount to take away (never below 0)
  remove    delete an existing item
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from familyapi.kitchen import LOCATIONS, KitchenStore, number, validate
from familyapi.web import HttpError

ACTIONS = ("add", "increase", "decrease", "remove")
MAX_ROWS = 50  # the API accepts at most 50 rows in an apply
EDITABLE = {"add": ("name", "quantity", "unit", "location"), "increase": ("quantity",), "decrease": ("quantity",)}


class ProposalError(ValueError):
    pass


def _num(value: Any) -> float:
    return float(value) if isinstance(value, Decimal) else value


def _row_id() -> str:
    return uuid.uuid4().hex[:12]


def _key(row: dict[str, Any]) -> tuple[str, ...]:
    """Rows with the same key are the same change: a second sighting merges into the first."""
    if row["action"] == "add":
        return ("add", row["name"].casefold(), row["unit"].casefold(), row["location"], row["expires"])
    return (row["action"], row["itemId"])


def _merge_note(a: str, b: str) -> str:
    return a if not b or b in a else (f"{a}; {b}" if a else b)[:200]


@dataclass
class Proposal:
    rows: list[dict[str, Any]]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "pending"  # pending | applied | dismissed
    revision: int = 1  # bumped on every change, so a card can't apply rows it hasn't seen

    def __post_init__(self) -> None:
        for row in self.rows:
            row.setdefault("rowId", _row_id())

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "revision": self.revision,
            "rows": [{"index": i, **r} for i, r in enumerate(self.rows)],
        }

    def _pending(self) -> None:
        if self.status != "pending":
            raise ProposalError(f"That proposal was already {self.status}.")

    def expect(self, revision: int | None) -> None:
        """Refuse a pending action on anything but the version the card showed."""
        self._pending()
        if revision is not None and revision != self.revision:
            raise ProposalError("The proposal changed since you opened it. Check the updated card.")

    def merge(self, rows: list[dict[str, Any]]) -> list[str]:
        """Add checked rows (from check()); rows matching an existing one add to its quantity."""
        self._pending()
        problems = []
        index = {_key(r): r for r in self.rows}
        for row in rows:
            same = index.get(_key(row))
            if same is not None:
                if same["quantity"] is not None:
                    same["quantity"] = _num(Decimal(str(same["quantity"])) + Decimal(str(row["quantity"])))
                same["note"] = _merge_note(same["note"], row["note"])
            elif len(self.rows) >= MAX_ROWS:
                problems.append(f"{row['name']}: the proposal is full ({MAX_ROWS} rows); apply it first")
            else:
                row = {**row, "rowId": _row_id()}
                self.rows.append(row)
                index[_key(row)] = row
        self.revision += 1
        return problems

    def revise(self, edits: Any) -> list[str]:
        """Correct rows before applying: [{"index": n, "drop"?: true, <editable fields>...}]."""
        self._pending()
        if not isinstance(edits, list) or not edits:
            return ["edits must be a non-empty list"]
        problems, drop = [], set()
        for edit in edits:
            index = edit.get("index") if isinstance(edit, dict) else None
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.rows):
                problems.append(f"no row {index}")
                continue
            if edit.get("drop") is True:
                drop.add(index)
                continue
            row = self.rows[index]
            try:
                self.rows[index] = _edited(row, edit)
            except (ProposalError, HttpError) as err:
                problems.append(f"row {index} ({row['name']}): {getattr(err, 'message', None) or err}")
        self.rows = [r for i, r in enumerate(self.rows) if i not in drop]
        self.revision += 1
        return problems


def _edited(row: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
    """The row with the edit's allowed fields applied, checked like a new row."""
    new = {**row}
    for key in EDITABLE.get(row["action"], ()) + (("expires",) if row["action"] == "add" else ()):
        if key in edit:
            new[key] = edit[key]
    if "note" in edit:
        new["note"] = str(edit["note"] or "")[:200]
    if new["action"] == "add":
        new["name"] = str(new["name"] or "").strip()[:100]
        new["unit"] = str(new["unit"] or "").strip()[:20]
        new["expires"] = str(new["expires"] or "")
        if not new["name"]:
            raise ProposalError("name is required")
        if new["location"] not in LOCATIONS:
            raise ProposalError(f"location must be one of {', '.join(LOCATIONS)}")
        validate({k: new[k] for k in ("name", "quantity", "unit", "location", "expires")})
    if new["quantity"] is not None:
        new["quantity"] = _num(number(new["quantity"], "quantity"))
    return new


def check(changes: Any, store: KitchenStore) -> tuple[list[dict[str, Any]], list[str]]:
    """Check the model's proposed changes against the inventory. Returns (rows, problems)."""
    if not isinstance(changes, list) or not changes:
        return [], ["changes must be a non-empty list"]
    if len(changes) > MAX_ROWS:
        return [], [f"at most {MAX_ROWS} changes at once"]
    inventory = {i["id"]: i for i in store.list()}
    rows, problems = [], []
    for n, raw in enumerate(changes):
        try:
            rows.append(_row(raw, inventory))
        except (ProposalError, HttpError) as err:
            problems.append(f"change {n}: {getattr(err, 'message', None) or err}")
    return rows, problems


def new(rows: list[dict[str, Any]]) -> tuple[Proposal, list[str]]:
    """A new proposal from checked rows; rows repeated among them merge. Returns (proposal, problems)."""
    proposal = Proposal([])
    problems = proposal.merge(rows)
    proposal.revision = 1
    return proposal, problems


def build(changes: Any, store: KitchenStore) -> tuple[Proposal | None, list[str]]:
    """A new proposal from the model's changes. Returns (proposal, problems)."""
    rows, problems = check(changes, store)
    if not rows:
        return None, problems
    proposal, more = new(rows)
    return proposal, problems + more


def _row(raw: Any, inventory: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ProposalError("must be an object")
    action = raw.get("action")
    if action not in ACTIONS:
        raise ProposalError(f"action must be one of {', '.join(ACTIONS)}")
    note = str(raw.get("note") or "")[:200]
    quantity = _num(number(raw.get("quantity", 1), "quantity")) if action != "remove" else None
    if action == "add":
        name = str(raw.get("name") or "").strip()[:100]
        if not name:
            raise ProposalError("name is required")
        location = raw.get("location") or "pantry"
        if location not in LOCATIONS:
            raise ProposalError(f"location must be one of {', '.join(LOCATIONS)}")
        row = {
            "action": action,
            "name": name,
            "quantity": quantity,
            "unit": str(raw.get("unit") or "").strip()[:20],
            "location": location,
            "expires": str(raw.get("expires") or ""),
            "note": note,
        }
        validate({k: row[k] for k in ("name", "quantity", "unit", "location", "expires")})  # e.g. a bad date
        return row
    item = inventory.get(str(raw.get("item_id") or ""))
    if item is None:
        raise ProposalError("item_id must be an id from kitchen_list (use action add for new items)")
    return {
        "action": action,
        "itemId": item["id"],
        "name": item["name"],
        "quantity": quantity,
        "unit": item.get("unit", ""),
        "location": item.get("location", ""),
        "current": _num(item.get("quantity", 0)),
        "note": note,
    }


def apply(
    proposal: Proposal, selected: Any, store: KitchenStore, actor: str, revision: int | None = None
) -> dict[str, list[str]]:
    """Apply the selected rows once. selected: [{"index": n, <editable fields>...}]; others are skipped.

    revision: the version the card showed; if the draft changed since, nothing is applied.
    """
    proposal.expect(revision)
    if not isinstance(selected, list) or len(selected) > len(proposal.rows):
        raise ProposalError("rows must be a list of the rows to apply")
    chosen: dict[int, dict[str, Any]] = {}
    for edit in selected:
        index = edit.get("index") if isinstance(edit, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(proposal.rows):
            raise ProposalError("each row needs a valid index")
        chosen[index] = edit
    proposal.status = "applied"  # before writing: a retry can never apply twice
    done, failed = [], []
    for index, edit in sorted(chosen.items()):
        row = {**proposal.rows[index]}
        for key in EDITABLE.get(row["action"], ()):
            if key in edit:
                row[key] = edit[key]
        try:
            done.append(_apply_row(row, store, actor))
        except (ProposalError, HttpError) as err:
            failed.append(f"{row['name']}: {getattr(err, 'message', None) or err}")
    skipped = [r["name"] for i, r in enumerate(proposal.rows) if i not in chosen]
    return {"applied": done, "failed": failed, "skipped": skipped}


def _fmt(q: Decimal, unit: str) -> str:
    return f"{q.normalize():f}" + (f" {unit}" if unit else "")


def _apply_row(row: dict[str, Any], store: KitchenStore, actor: str) -> str:
    action = row["action"]
    if action == "add":
        item = store.create(
            {k: row[k] for k in ("name", "quantity", "unit", "location", "expires") if row.get(k) not in (None, "")},
            actor,
        )
        return f"added {item['name']} ({_fmt(Decimal(str(item['quantity'])), item['unit'])}, {item['location']})"
    current = store.get(row["itemId"])
    if current is None:
        raise ProposalError("no longer in the inventory")
    if action == "remove":
        store.delete(row["itemId"])
        return f"removed {current['name']}"
    have = Decimal(str(current.get("quantity") or 0))
    delta = number(row["quantity"], "quantity")
    new = have + delta if action == "increase" else max(Decimal(0), have - delta)
    store.patch(row["itemId"], {"quantity": new}, actor)
    unit = current.get("unit", "")
    return f"{current['name']}: {_fmt(have, unit)} → {_fmt(new, unit)}"
