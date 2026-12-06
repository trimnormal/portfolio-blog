import json
from decimal import Decimal
from typing import ClassVar

import pytest
from conftest import make_event, session_cookie

from familyapi import handler, kitchen
from familyapi.web import HttpError, Request

ORIGIN = {"origin": "https://example.com"}


class ConditionFailed(Exception):
    response: ClassVar = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeTable:
    """Just enough of a DynamoDB Table for the kitchen routes."""

    def __init__(self):
        self.items: dict[tuple[str, str], dict] = {}

    def query(self, KeyConditionExpression, ExpressionAttributeValues, **_):
        pk, prefix = ExpressionAttributeValues[":pk"], ExpressionAttributeValues[":sk"]
        return {"Items": [dict(v) for (p, s), v in self.items.items() if p == pk and s.startswith(prefix)]}

    def put_item(self, Item, **_):
        self.items[(Item["pk"], Item["sk"])] = dict(Item)
        return {}

    def update_item(self, Key, ExpressionAttributeNames, ExpressionAttributeValues, **_):
        key = (Key["pk"], Key["sk"])
        if key not in self.items:
            raise ConditionFailed()
        for name_ph, name in ExpressionAttributeNames.items():
            self.items[key][name] = ExpressionAttributeValues[":" + name_ph[1:]]
        return {"Attributes": dict(self.items[key])}

    def delete_item(self, Key, **_):
        self.items.pop((Key["pk"], Key["sk"]), None)
        return {}


@pytest.fixture
def table(monkeypatch):
    fake = FakeTable()
    monkeypatch.setattr(handler, "_table", lambda: fake)
    return fake


def call(cfg, method, path, body=None):
    headers = ORIGIN if method not in ("GET", "HEAD") else {}
    event = make_event(method, path, cookies=session_cookie(), headers=headers, body=body)
    resp = handler.dispatch(cfg, Request.from_event(event))
    return resp.status, (json.loads(resp.body) if resp.body else None)


def test_crud_flow(cfg, table):
    status, milk = call(
        cfg,
        "POST",
        "/api/kitchen/items",
        {"name": " Milk ", "quantity": 2, "unit": "L", "location": "fridge", "expires": "2026-12-20"},
    )
    assert status == 201 and milk["name"] == "Milk" and milk["updatedBy"] == "Zach"
    call(cfg, "POST", "/api/kitchen/items", {"name": "Rice", "quantity": 1.5, "unit": "kg", "location": "pantry"})

    status, listing = call(cfg, "GET", "/api/kitchen/items")
    assert status == 200
    assert [i["name"] for i in listing["items"]] == ["Rice", "Milk"]  # pantry sorts before fridge
    assert listing["items"][0]["quantity"] == 1.5 and listing["items"][1]["quantity"] == 2

    status, updated = call(
        cfg, "PUT", f"/api/kitchen/items/{milk['id']}", {"name": "Milk", "quantity": 1, "location": "fridge"}
    )
    assert status == 200 and updated["quantity"] == 1

    status, _ = call(cfg, "DELETE", f"/api/kitchen/items/{milk['id']}")
    assert status == 204
    assert [i["name"] for i in call(cfg, "GET", "/api/kitchen/items")[1]["items"]] == ["Rice"]


def test_update_deleted_item_is_409(cfg, table):
    with pytest.raises(HttpError) as err:
        call(cfg, "PUT", "/api/kitchen/items/00000000-0000-0000-0000-000000000000", {"name": "x"})
    assert err.value.status == 409


def test_bad_item_id_is_400(cfg, table):
    with pytest.raises(HttpError) as err:
        call(cfg, "DELETE", "/api/kitchen/items/not-a-uuid")
    assert err.value.status == 400


def test_requires_session(cfg, table):
    with pytest.raises(HttpError) as err:
        handler.dispatch(cfg, Request.from_event(make_event("GET", "/api/kitchen/items")))
    assert err.value.status == 401


def test_requires_json_content_type(cfg, table):
    event = make_event(
        "POST",
        "/api/kitchen/items",
        cookies=session_cookie(),
        body={"name": "x"},
        headers={**ORIGIN, "content-type": "text/plain"},
    )
    with pytest.raises(HttpError) as err:
        handler.dispatch(cfg, Request.from_event(event))
    assert err.value.status == 415


@pytest.mark.parametrize(
    "body,message",
    [
        ({}, "name is required"),
        ({"name": "x" * 101}, "at most 100"),
        ({"name": "x", "quantity": -1}, "between 0"),
        ({"name": "x", "quantity": "lots"}, "must be a number"),
        ({"name": "x", "quantity": True}, "must be a number"),
        ({"name": "x", "quantity": "NaN"}, "between 0"),
        ({"name": "x", "location": "garage"}, "location must be"),
        ({"name": "x", "expires": "next week"}, "YYYY-MM-DD"),
        ({"name": 5}, "must be text"),
        (["not", "an", "object"], "JSON object"),
    ],
)
def test_validation(body, message):
    with pytest.raises(HttpError) as err:
        kitchen.validate(body)
    assert err.value.status == 400 and message in err.value.message


def test_validate_defaults():
    assert kitchen.validate({"name": "Eggs"}) == {
        "name": "Eggs",
        "quantity": Decimal("1"),
        "unit": "",
        "location": "pantry",
        "expires": "",
        "notes": "",
        "keepAtLeast": "",
        "remaining": "",
    }


def test_remaining_validation():
    assert kitchen.validate({"name": "Cumin"})["remaining"] == ""
    assert kitchen.validate({"name": "Cumin", "remaining": 50})["remaining"] == Decimal("50")
    assert kitchen.validate({"name": "Cumin", "remaining": None})["remaining"] == ""
    for bad in (101, -1, "half", True):
        with pytest.raises(HttpError, match="remaining"):
            kitchen.validate({"name": "Cumin", "remaining": bad})


def test_put_without_remaining_keeps_it(cfg, table):
    _, cumin = call(cfg, "POST", "/api/kitchen/items", {"name": "Cumin", "unit": "jar", "remaining": 50})
    assert cumin["remaining"] == 50
    url = f"/api/kitchen/items/{cumin['id']}"
    # An older client (no "remaining" in its payload) saves the item: the value survives.
    _, saved = call(cfg, "PUT", url, {"name": "Cumin", "quantity": 2, "unit": "jar"})
    assert saved["quantity"] == 2 and saved["remaining"] == 50
    _, cleared = call(cfg, "PUT", url, {"name": "Cumin", "quantity": 2, "unit": "jar", "remaining": ""})
    assert cleared["remaining"] == ""


@pytest.mark.parametrize(
    "item,low",
    [
        ({"quantity": 1, "remaining": 25}, True),
        ({"quantity": 1, "remaining": 26}, False),
        ({"quantity": 0.5, "remaining": 10}, True),
        ({"quantity": 2, "remaining": 10}, False),  # a spare container
        ({"quantity": 0, "remaining": 10}, False),  # out, not low
        ({"quantity": 1, "keepAtLeast": 2}, True),
        ({"quantity": 1}, False),
    ],
)
def test_is_low(item, low):
    assert kitchen.is_low({"keepAtLeast": "", "remaining": "", **item}) is low
