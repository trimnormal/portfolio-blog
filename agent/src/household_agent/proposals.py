"""Photo proposals: what the manager saw in a photo, as changes the family member can review.

The manager proposes (propose_photo_changes); the page shows a card with a checkbox and editable
fields per row; Apply (or a spoken/typed "yes") applies it exactly once through KitchenStore, with
no model call. Rows:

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
MAX_ROWS = 30
EDITABLE = {"add": ("name", "quantity", "unit", "location"), "increase": ("quantity",), "decrease": ("quantity",)}


class ProposalError(ValueError):
    pass


def _num(value: Any) -> float:
    return float(value) if isinstance(value, Decimal) else value


@dataclass
class Proposal:
    rows: list[dict[str, Any]]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "pending"  # pending | applied | dismissed

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "rows": [{"index": i, **r} for i, r in enumerate(self.rows)]}


def build(changes: Any, store: KitchenStore) -> tuple[Proposal | None, list[str]]:
    """Check the model's proposed changes against the inventory. Returns (proposal, problems)."""
    if not isinstance(changes, list) or not changes:
        return None, ["changes must be a non-empty list"]
    if len(changes) > MAX_ROWS:
        return None, [f"at most {MAX_ROWS} changes per proposal"]
    inventory = {i["id"]: i for i in store.list()}
    rows, problems = [], []
    for n, raw in enumerate(changes):
        try:
            rows.append(_row(raw, inventory))
        except (ProposalError, HttpError) as err:
            problems.append(f"change {n}: {getattr(err, 'message', None) or err}")
    return (Proposal(rows) if rows else None), problems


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


def apply(proposal: Proposal, selected: Any, store: KitchenStore, actor: str) -> dict[str, list[str]]:
    """Apply the selected rows once. selected: [{"index": n, <editable fields>...}]; others are skipped."""
    if proposal.status != "pending":
        raise ProposalError(f"That proposal was already {proposal.status}.")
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
