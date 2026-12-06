"""Kitchen inventory: one shared list for the household.

DynamoDB single-table layout:
  pk = "HOUSEHOLD#family"    sk = "KITCHEN#<uuid>"
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from .web import HttpError, Request, Response, json_response

PK = "HOUSEHOLD#family"
SK_PREFIX = "KITCHEN#"
LOCATIONS = ("pantry", "fridge", "freezer", "spices", "other")


class Table(Protocol):
    def query(self, **kwargs: Any) -> dict[str, Any]: ...
    def put_item(self, **kwargs: Any) -> dict[str, Any]: ...
    def update_item(self, **kwargs: Any) -> dict[str, Any]: ...
    def delete_item(self, **kwargs: Any) -> dict[str, Any]: ...


def _text(data: dict[str, Any], key: str, max_len: int, required: bool = False) -> str:
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise HttpError(400, f"{key} must be text")
    value = value.strip()
    if required and not value:
        raise HttpError(400, f"{key} is required")
    if len(value) > max_len:
        raise HttpError(400, f"{key} must be at most {max_len} characters")
    return value


def number(raw: Any, key: str) -> Decimal:
    """A quantity-like value: a finite number from 0 to 100000 (bools and NaN refused)."""
    if isinstance(raw, bool):
        raise HttpError(400, f"{key} must be a number")
    try:
        value = Decimal(str(raw))
    except InvalidOperation as exc:
        raise HttpError(400, f"{key} must be a number") from exc
    if not value.is_finite() or value < 0 or value > 100000:
        raise HttpError(400, f"{key} must be between 0 and 100000")
    return value


def validate(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise HttpError(400, "Expected a JSON object")
    name = _text(data, "name", 100, required=True)
    unit = _text(data, "unit", 20)
    notes = _text(data, "notes", 500)

    location = data.get("location", "pantry")
    if location not in LOCATIONS:
        raise HttpError(400, f"location must be one of: {', '.join(LOCATIONS)}")

    quantity = number(data.get("quantity", 1), "quantity")
    # Keep-stocked level: below this the item shows up in "what do we need". "" = not tracked.
    keep = data.get("keepAtLeast", "")
    keep_at_least = "" if keep in ("", None) else number(keep, "keepAtLeast")
    # How full the open container is, 0-100 (e.g. a half-used jar of cumin). "" = not tracked.
    left = data.get("remaining", "")
    remaining = "" if left in ("", None) else number(left, "remaining")
    if remaining != "" and remaining > 100:
        raise HttpError(400, "remaining must be a percentage from 0 to 100")

    expires = _text(data, "expires", 10)
    if expires:
        try:
            dt.date.fromisoformat(expires)
        except ValueError as exc:
            raise HttpError(400, "expires must be a date (YYYY-MM-DD)") from exc

    return {
        "name": name,
        "quantity": quantity,
        "unit": unit,
        "location": location,
        "expires": expires,
        "notes": notes,
        "keepAtLeast": keep_at_least,
        "remaining": remaining,
    }


FIELDS = ("name", "quantity", "unit", "location", "expires", "notes", "keepAtLeast", "remaining")
LOW_REMAINING = 25  # % left on the last container at or below which an item counts as low


def is_low(item: dict[str, Any]) -> bool:
    """Above 0 but running low: below the keep-stocked level, or the last container nearly used up."""
    qty = Decimal(str(item["quantity"]))
    if qty == 0:
        return False
    keep, left = item.get("keepAtLeast", ""), item.get("remaining", "")
    if keep != "" and qty < Decimal(str(keep)):
        return True
    return left != "" and qty <= 1 and Decimal(str(left)) <= LOW_REMAINING


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["sk"][len(SK_PREFIX) :],
        **{k: item.get(k, "") for k in (*FIELDS, "updatedAt", "updatedBy")},
    }


def parse_item_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError as exc:
        raise HttpError(400, "Invalid item id") from exc


def actor_name(user: dict[str, Any]) -> str:
    return user.get("name") or user.get("email") or user["sub"]


class KitchenStore:
    """Kitchen inventory domain logic, shared by the HTTP API and the household agent.

    Inputs are validated with validate(); errors are HttpError (status + message), which the
    API returns as JSON and the agent reads back to the model as plain text.
    """

    def __init__(self, table: Table) -> None:
        self.table = table

    @staticmethod
    def _stamp(actor: str) -> dict[str, str]:
        return {"updatedAt": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "updatedBy": actor}

    @staticmethod
    def _key(item_id: str) -> dict[str, str]:
        return {"pk": PK, "sk": f"{SK_PREFIX}{parse_item_id(item_id)}"}

    def list(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :sk)",
            "ExpressionAttributeValues": {":pk": PK, ":sk": SK_PREFIX},
        }
        while True:
            page = self.table.query(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        order = {loc: i for i, loc in enumerate(LOCATIONS)}
        items.sort(key=lambda i: (order.get(i.get("location"), 99), i.get("name", "").lower()))
        return [_public(i) for i in items]

    def get(self, item_id: str) -> dict[str, Any] | None:
        wanted = parse_item_id(item_id)  # validate before searching, even if the list is empty
        return next((i for i in self.list() if i["id"] == wanted), None)

    def create(self, data: Any, actor: str) -> dict[str, Any]:
        item = {"pk": PK, "sk": f"{SK_PREFIX}{uuid.uuid4()}", **validate(data), **self._stamp(actor)}
        self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        return _public(item)

    def update(self, item_id: str, data: Any, actor: str) -> dict[str, Any]:
        """Replace an item's fields (all fields validated, missing ones take defaults).

        Exception: a missing "remaining" keeps the stored value, so clients that predate the
        field can't wipe it by saving an item.
        """
        fields = {**validate(data), **self._stamp(actor)}
        if "remaining" not in data:
            del fields["remaining"]
        try:
            result = self.table.update_item(
                Key=self._key(item_id),
                UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                ConditionExpression="attribute_exists(sk)",
                ExpressionAttributeNames={f"#{k}": k for k in fields},
                ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:  # botocore ClientError; not imported so tests don't need boto3
            if getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                # 409, not 404: CloudFront swaps 404s for the site's HTML 404 page.
                raise HttpError(409, "That item was deleted by someone else") from exc
            raise
        return _public(result["Attributes"])

    def patch(self, item_id: str, changes: dict[str, Any], actor: str) -> dict[str, Any]:
        """Change only some fields (e.g. quantity), keeping the rest."""
        current = self.get(item_id)
        if current is None:
            raise HttpError(409, "That item no longer exists")
        merged = {k: current[k] for k in FIELDS}
        merged.update({k: v for k, v in changes.items() if k in merged})
        return self.update(item_id, merged, actor)

    def delete(self, item_id: str) -> None:
        self.table.delete_item(Key=self._key(item_id))


# HTTP handlers: thin wrappers over KitchenStore.


def list_items(table: Table, req: Request) -> Response:
    return json_response({"items": KitchenStore(table).list()})


def create_item(table: Table, req: Request) -> Response:
    assert req.user is not None
    return json_response(KitchenStore(table).create(req.json(), actor_name(req.user)), status=201)


def update_item(table: Table, req: Request) -> Response:
    assert req.user is not None
    item_id = req.path.rsplit("/", 1)[-1]
    return json_response(KitchenStore(table).update(item_id, req.json(), actor_name(req.user)))


def delete_item(table: Table, req: Request) -> Response:
    KitchenStore(table).delete(req.path.rsplit("/", 1)[-1])
    return Response(status=204)
