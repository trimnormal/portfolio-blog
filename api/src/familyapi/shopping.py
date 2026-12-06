"""Shopping list, plus "what do we need?" across the list and the kitchen inventory.

DynamoDB single-table layout (same table and partition as the kitchen):
  pk = "HOUSEHOLD#family"    sk = "SHOP#<uuid>"

An entry may link to a kitchen item (itemId). Checking it off with restock=True then raises that
item's quantity, so "bought 2 L milk" updates the inventory too. With no link, it matches a kitchen
item by name (ignoring case and simple plurals), and creates one in the pantry if none matches.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from .kitchen import PK, KitchenStore, Table, _text, actor_name, is_low, number, parse_item_id
from .web import HttpError, Request, Response, json_response

SK_PREFIX = "SHOP#"
SOON_DAYS = 3  # "expiring soon" window, same as the kitchen page
RESTOCK_LOCATION = "pantry"  # where restock puts an item the kitchen didn't have yet


def validate(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise HttpError(400, "Expected a JSON object")
    raw_qty = data.get("quantity", "")
    item_id = data.get("itemId") or ""
    if item_id:
        if not isinstance(item_id, str):
            raise HttpError(400, "itemId must be text")
        item_id = parse_item_id(item_id)
    return {
        "name": _text(data, "name", 100, required=True),
        # Optional: "milk" with no amount is a normal list entry. "" = unspecified.
        "quantity": "" if raw_qty in ("", None) else number(raw_qty, "quantity"),
        "unit": _text(data, "unit", 20),
        "notes": _text(data, "notes", 500),
        "itemId": item_id,
    }


FIELDS = ("name", "quantity", "unit", "notes", "itemId")


def _public(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": entry["sk"][len(SK_PREFIX) :],
        **{k: entry.get(k, "") for k in (*FIELDS, "addedBy", "addedAt", "updatedAt", "updatedBy")},
        "checked": bool(entry.get("checked", False)),
    }


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")  # orders same-second adds


def _forms(word: str) -> set[str]:
    """A word plus the singulars it could be: apples→apple, tomatoes→tomato, berries→berry."""
    forms = {word}
    if word.endswith("s") and not word.endswith("ss") and len(word) > 2:
        forms.add(word[:-1])
        if word.endswith("es"):
            forms.add(word[:-2])
        if word.endswith("ies"):
            forms.add(word[:-3] + "y")
    return forms


def _same(a: str, b: str) -> bool:
    """Same item name, ignoring case, spacing and a plural last word ("Apples" = "apple")."""
    wa, wb = a.casefold().split(), b.casefold().split()
    if len(wa) != len(wb) or not wa:
        return wa == wb
    return wa[:-1] == wb[:-1] and bool(_forms(wa[-1]) & _forms(wb[-1]))


class ShoppingStore:
    """Shopping list domain logic, shared by the HTTP API and the household agent."""

    def __init__(self, table: Table) -> None:
        self.table = table
        self.kitchen = KitchenStore(table)

    def _key(self, entry_id: str) -> dict[str, str]:
        return {"pk": PK, "sk": f"{SK_PREFIX}{parse_item_id(entry_id)}"}

    def list(self) -> list[dict[str, Any]]:
        """Unchecked entries first (oldest first, the order they were added), then checked ones."""
        entries: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :sk)",
            "ExpressionAttributeValues": {":pk": PK, ":sk": SK_PREFIX},
        }
        while True:
            page = self.table.query(**kwargs)
            entries.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        entries.sort(key=lambda e: (bool(e.get("checked")), e.get("addedAt", ""), e.get("name", "").lower()))
        return [_public(e) for e in entries]

    def get(self, entry_id: str) -> dict[str, Any] | None:
        wanted = parse_item_id(entry_id)
        return next((e for e in self.list() if e["id"] == wanted), None)

    def add(self, data: Any, actor: str) -> dict[str, Any]:
        """Add an entry. If an unchecked entry with the same name is already there, return it instead
        (flagged alreadyOnList) so "we're out of milk" twice doesn't list milk twice."""
        fields = validate(data)
        existing = next((e for e in self.list() if not e["checked"] and _same(e["name"], fields["name"])), None)
        if existing is not None:
            return {**existing, "alreadyOnList": True}
        now = _now()
        entry = {
            "pk": PK,
            "sk": f"{SK_PREFIX}{uuid.uuid4()}",
            **fields,
            "checked": False,
            "addedBy": actor,
            "addedAt": now,
            "updatedBy": actor,
            "updatedAt": now,
        }
        self.table.put_item(Item=entry, ConditionExpression="attribute_not_exists(sk)")
        return _public(entry)

    def _write(self, entry_id: str, fields: dict[str, Any], actor: str) -> dict[str, Any]:
        fields = {**fields, "updatedAt": _now(), "updatedBy": actor}
        try:
            result = self.table.update_item(
                Key=self._key(entry_id),
                UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                ConditionExpression="attribute_exists(sk)",
                ExpressionAttributeNames={f"#{k}": k for k in fields},
                ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:  # botocore ClientError; not imported so tests don't need boto3
            if getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise HttpError(409, "That entry was removed by someone else") from exc
            raise
        return _public(result["Attributes"])

    def update(self, entry_id: str, changes: Any, actor: str) -> dict[str, Any]:
        """Change some fields and/or check the entry off.

        changes may hold name, quantity, unit, notes, itemId, checked (bool) and restock (bool).
        restock applies only when the entry goes from unchecked to checked; the response then
        carries "restocked" (the kitchen item it updated or created) and "restockedNew" (true if
        the kitchen didn't have it, so it was created in the pantry).
        """
        if not isinstance(changes, dict):
            raise HttpError(400, "Expected a JSON object")
        current = self.get(entry_id)
        if current is None:
            raise HttpError(409, "That entry is no longer on the list")
        checked = changes.get("checked", current["checked"])
        if not isinstance(checked, bool):
            raise HttpError(400, "checked must be true or false")
        fields = validate({**{k: current[k] for k in FIELDS}, **{k: v for k, v in changes.items() if k in FIELDS}})
        updated = self._write(entry_id, {**fields, "checked": checked}, actor)
        if changes.get("restock") and checked and not current["checked"]:
            item, created = self._restock(updated, actor)
            return {**updated, "restocked": item, "restockedNew": created}
        return updated

    def _restock(self, entry: dict[str, Any], actor: str) -> tuple[dict[str, Any], bool]:
        """Raise the matching kitchen item's quantity: by the entry's quantity if it has one,
        otherwise up to its keep-stocked level, otherwise by 1. If nothing matches, add the item
        to the pantry. Returns (kitchen item, created)."""
        items = self.kitchen.list()
        item = next((i for i in items if entry["itemId"] and i["id"] == entry["itemId"]), None)
        item = item or next((i for i in items if _same(i["name"], entry["name"])), None)
        if item is None:
            new_item = {
                "name": entry["name"],
                "quantity": 1 if entry["quantity"] == "" else entry["quantity"],
                "unit": entry["unit"],
                "location": RESTOCK_LOCATION,
            }
            return self.kitchen.create(new_item, actor), True
        have = Decimal(str(item["quantity"]))
        if entry["quantity"] != "":
            new = have + Decimal(str(entry["quantity"]))
        elif item["keepAtLeast"] != "" and Decimal(str(item["keepAtLeast"])) > have:
            new = Decimal(str(item["keepAtLeast"]))
        else:
            new = have + 1
        changes: dict[str, Any] = {"quantity": min(new, Decimal(100000))}
        if have == 0:
            changes["remaining"] = ""  # was out, so the container in use now is a new, full one
        return self.kitchen.patch(item["id"], changes, actor), False

    def delete(self, entry_id: str) -> None:
        self.table.delete_item(Key=self._key(entry_id))

    def clear_checked(self) -> int:
        checked = [e for e in self.list() if e["checked"]]
        for e in checked:
            self.delete(e["id"])
        return len(checked)

    def out_of(self, item_id: str, actor: str) -> dict[str, Any]:
        """ "We're out of X": set the kitchen item to 0 and put it on the list (once)."""
        item = self.kitchen.patch(item_id, {"quantity": 0}, actor)
        entry = self.add(
            {
                "name": item["name"],
                "quantity": item["keepAtLeast"],  # restock to the keep level by default
                "unit": item["unit"],
                "itemId": item["id"],
            },
            actor,
        )
        return {"item": item, "shoppingEntry": entry}

    def needs(self, today: dt.date | None = None) -> dict[str, Any]:
        """Everything that answers "what do we need?".

        out: kitchen items at 0. low: above 0 but below keepAtLeast, or the last container at most
        LOW_REMAINING % full. expired / expiringSoon: by
        the expires date (within SOON_DAYS). Each kitchen item appears once, in the first bucket
        that fits, with onList saying whether it's already on the shopping list. onList: the
        unchecked shopping list.
        """
        today = today or dt.date.today()
        entries = [e for e in self.list() if not e["checked"]]
        linked = {e["itemId"] for e in entries if e["itemId"]}
        names = [e["name"] for e in entries]
        buckets: dict[str, list[dict[str, Any]]] = {"out": [], "low": [], "expired": [], "expiringSoon": []}
        for item in self.kitchen.list():
            qty = Decimal(str(item["quantity"]))
            days = (dt.date.fromisoformat(item["expires"]) - today).days if item["expires"] else None
            if qty == 0:
                bucket = "out"
            elif is_low(item):
                bucket = "low"
            elif days is not None and days < 0:
                bucket = "expired"
            elif days is not None and days <= SOON_DAYS:
                bucket = "expiringSoon"
            else:
                continue
            on_list = item["id"] in linked or any(_same(item["name"], n) for n in names)
            buckets[bucket].append({**item, "onList": on_list})
        return {**buckets, "onList": entries}


# HTTP handlers: thin wrappers over ShoppingStore.


def _entry_id(req: Request) -> str:
    return req.path.rstrip("/").rsplit("/", 1)[-1]


def list_entries(table: Table, req: Request) -> Response:
    return json_response({"items": ShoppingStore(table).list()})


def add_entry(table: Table, req: Request) -> Response:
    assert req.user is not None
    entry = ShoppingStore(table).add(req.json(), actor_name(req.user))
    return json_response(entry, status=200 if entry.get("alreadyOnList") else 201)


def update_entry(table: Table, req: Request) -> Response:
    assert req.user is not None
    return json_response(ShoppingStore(table).update(_entry_id(req), req.json(), actor_name(req.user)))


def delete_entry(table: Table, req: Request) -> Response:
    ShoppingStore(table).delete(_entry_id(req))
    return Response(status=204)


def clear_checked(table: Table, req: Request) -> Response:
    return json_response({"removed": ShoppingStore(table).clear_checked()})


def needs(table: Table, req: Request) -> Response:
    return json_response(ShoppingStore(table).needs())
