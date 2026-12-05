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


def validate(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise HttpError(400, "Expected a JSON object")
    name = _text(data, "name", 100, required=True)
    unit = _text(data, "unit", 20)
    notes = _text(data, "notes", 500)

    location = data.get("location", "pantry")
    if location not in LOCATIONS:
        raise HttpError(400, f"location must be one of: {', '.join(LOCATIONS)}")

    raw_qty = data.get("quantity", 1)
    if isinstance(raw_qty, bool):
        raise HttpError(400, "quantity must be a number")
    try:
        quantity = Decimal(str(raw_qty))
    except InvalidOperation as exc:
        raise HttpError(400, "quantity must be a number") from exc
    if not quantity.is_finite() or quantity < 0 or quantity > 100000:
        raise HttpError(400, "quantity must be between 0 and 100000")

    expires = _text(data, "expires", 10)
    if expires:
        try:
            dt.date.fromisoformat(expires)
        except ValueError as exc:
            raise HttpError(400, "expires must be a date (YYYY-MM-DD)") from exc

    return {"name": name, "quantity": quantity, "unit": unit, "location": location, "expires": expires, "notes": notes}


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["sk"][len(SK_PREFIX):],
        **{k: item.get(k, "") for k in ("name", "quantity", "unit", "location", "expires", "notes", "updatedAt", "updatedBy")},
    }


def _item_id(req: Request) -> str:
    try:
        return str(uuid.UUID(req.path.rsplit("/", 1)[-1]))
    except ValueError as exc:
        raise HttpError(400, "Invalid item id") from exc


def _stamp(req: Request) -> dict[str, str]:
    assert req.user is not None
    who = req.user.get("name") or req.user.get("email") or req.user["sub"]
    return {"updatedAt": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "updatedBy": who}


def list_items(table: Table, req: Request) -> Response:
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :sk)",
        "ExpressionAttributeValues": {":pk": PK, ":sk": SK_PREFIX},
    }
    while True:
        page = table.query(**kwargs)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    order = {loc: i for i, loc in enumerate(LOCATIONS)}
    items.sort(key=lambda i: (order.get(i.get("location"), 99), i.get("name", "").lower()))
    return json_response({"items": [_public(i) for i in items]})


def create_item(table: Table, req: Request) -> Response:
    fields = validate(req.json())
    item = {"pk": PK, "sk": f"{SK_PREFIX}{uuid.uuid4()}", **fields, **_stamp(req)}
    table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    return json_response(_public(item), status=201)


def update_item(table: Table, req: Request) -> Response:
    item_id = _item_id(req)
    fields = {**validate(req.json()), **_stamp(req)}
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": v for k, v in fields.items()}
    try:
        result = table.update_item(
            Key={"pk": PK, "sk": f"{SK_PREFIX}{item_id}"},
            UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ReturnValues="ALL_NEW",
        )
    except Exception as exc:  # botocore ClientError; not imported so tests don't need boto3
        if getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            # 409, not 404: CloudFront swaps 404s for the site's HTML 404 page.
            raise HttpError(409, "That item was deleted by someone else") from exc
        raise
    return json_response(_public(result["Attributes"]))


def delete_item(table: Table, req: Request) -> Response:
    item_id = _item_id(req)
    table.delete_item(Key={"pk": PK, "sk": f"{SK_PREFIX}{item_id}"})
    return Response(status=204)
