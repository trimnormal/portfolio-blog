"""The manager's kitchen tools against an in-memory table (no model calls)."""

import json
from typing import ClassVar

import pytest
from familyapi.kitchen import KitchenStore
from familyapi.shopping import ShoppingStore

from household_agent.manager import kitchen_tools, shopping_tools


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
    tool_list = [*kitchen_tools(KitchenStore(table), "Zach"), *shopping_tools(ShoppingStore(table), "Zach")]
    return {t.tool_name: t for t in tool_list}, table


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


def test_keep_level_out_of_and_needs(tools):
    t, _ = tools
    milk = call(t["kitchen_add"], name="milk", quantity=1, unit="L", location="fridge", keep_at_least=2)
    assert milk["keepAtLeast"] == 2
    eggs = call(t["kitchen_add"], name="eggs", quantity=6)
    assert eggs["keepAtLeast"] == ""
    assert call(t["kitchen_update"], item_id=eggs["id"], keep_at_least=12)["keepAtLeast"] == 12

    out = call(t["kitchen_out_of"], item_id=milk["id"])
    assert out["item"]["quantity"] == 0 and out["shoppingEntry"]["itemId"] == milk["id"]
    call(t["shopping_add"], name="bread", notes="sourdough")

    needs = call(t["what_do_we_need"])
    assert [i["name"] for i in needs["out"]] == ["milk"]
    assert [(i["name"], i["onList"]) for i in needs["low"]] == [("eggs", False)]
    assert [e["name"] for e in needs["onList"]] == ["milk", "bread"]


def test_check_off_with_bought_quantity_restocks(tools):
    t, _ = tools
    milk = call(t["kitchen_add"], name="milk", quantity=0, unit="L")
    entry = call(t["shopping_add"], name="milk", item_id=milk["id"])
    done = call(t["shopping_check_off"], entry_id=entry["id"], quantity=2)
    assert done["checked"] and done["restocked"]["quantity"] == 2
    assert [e["checked"] for e in call(t["shopping_list"])] == [True]


def test_remaining_percent(tools):
    t, _ = tools
    cumin = call(t["kitchen_add"], name="cumin", unit="jar", location="spices", remaining=60)
    assert cumin["remaining"] == 60
    assert call(t["kitchen_update"], item_id=cumin["id"], quantity=1)["remaining"] == 60  # kept
    assert call(t["kitchen_update"], item_id=cumin["id"], remaining=20)["remaining"] == 20
    assert [i["name"] for i in call(t["what_do_we_need"])["low"]] == ["cumin"]
    assert "remaining must be" in call(t["kitchen_update"], item_id=cumin["id"], remaining=150)["error"]


def test_check_off_adds_missing_item_to_pantry(tools):
    t, _ = tools
    entry = call(t["shopping_add"], name="apples", quantity=4)
    done = call(t["shopping_check_off"], entry_id=entry["id"])
    assert done["restockedNew"] is True and done["restocked"]["location"] == "pantry"
    assert [(i["name"], i["quantity"]) for i in call(t["kitchen_list"])] == [("apples", 4)]


def test_shopping_remove_and_errors(tools):
    t, table = tools
    bread = call(t["shopping_add"], name="bread")
    assert call(t["shopping_remove"], entry_id=bread["id"]) == {"removed": "bread"}
    assert table.items == {}
    assert call(t["shopping_remove"], entry_id=bread["id"]) == {"error": "No entry with that id"}
    assert call(t["shopping_check_off"], entry_id="nope")["error"] == "Invalid item id"
