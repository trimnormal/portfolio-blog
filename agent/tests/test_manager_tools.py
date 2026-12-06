"""The manager's kitchen tools against an in-memory table (no model calls)."""

import json
from typing import ClassVar

import pytest
from familyapi.kitchen import KitchenStore

from household_agent.manager import kitchen_tools


class ConditionFailed(Exception):
    response: ClassVar = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeTable:
    def __init__(self):
        self.items = {}

    def query(self, ExpressionAttributeValues, **_):
        pk, prefix = ExpressionAttributeValues[":pk"], ExpressionAttributeValues[":sk"]
        return {"Items": [dict(v) for (p, s), v in self.items.items() if p == pk and s.startswith(prefix)]}

    def put_item(self, Item, **_):
        self.items[(Item["pk"], Item["sk"])] = dict(Item)

    def update_item(self, Key, ExpressionAttributeNames, ExpressionAttributeValues, **_):
        key = (Key["pk"], Key["sk"])
        if key not in self.items:
            raise ConditionFailed()
        for ph, name in ExpressionAttributeNames.items():
            self.items[key][name] = ExpressionAttributeValues[":" + ph[1:]]
        return {"Attributes": dict(self.items[key])}

    def delete_item(self, Key, **_):
        self.items.pop((Key["pk"], Key["sk"]), None)


@pytest.fixture
def tools():
    table = FakeTable()
    return {t.tool_name: t for t in kitchen_tools(KitchenStore(table), "Zach")}, table


def call(tool, **kwargs):
    return json.loads(tool._tool_func(**kwargs))


def test_add_list_and_patch(tools):
    t, _ = tools
    milk = call(t["kitchen_add"], name="milk", quantity=2, unit="L", location="fridge", expires="2026-12-20")
    assert milk["updatedBy"] == "Zach" and milk["quantity"] == 2
    listed = call(t["kitchen_list"])
    assert [i["name"] for i in listed] == ["milk"]
    used = call(t["kitchen_update"], item_id=milk["id"], quantity=0.5)
    assert used["quantity"] == 0.5 and used["unit"] == "L" and used["expires"] == "2026-12-20"  # rest kept


def test_validation_errors_come_back_as_text(tools):
    t, _ = tools
    assert "location must be" in call(t["kitchen_add"], name="x", location="garage")["error"]
    assert call(t["kitchen_update"], item_id="not-a-uuid", quantity=1)["error"] == "Invalid item id"


def test_remove_requires_confirmation(tools):
    t, table = tools
    eggs = call(t["kitchen_add"], name="eggs", quantity=12)
    first = call(t["kitchen_remove"], item_id=eggs["id"])
    assert first == {"needs_confirmation": "Delete eggs from the pantry?"}
    assert len(table.items) == 1  # nothing deleted yet
    assert call(t["kitchen_remove"], item_id=eggs["id"], confirmed=True) == {"deleted": "eggs"}
    assert table.items == {}
    assert "error" in call(t["kitchen_remove"], item_id=eggs["id"], confirmed=True)
