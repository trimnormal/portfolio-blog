import datetime as dt
from decimal import Decimal

import pytest
from test_kitchen import FakeTable, call

from familyapi import handler, kitchen, shopping
from familyapi.web import HttpError


@pytest.fixture
def table(monkeypatch):
    fake = FakeTable()
    monkeypatch.setattr(handler, "_table", lambda: fake)
    return fake


def test_keep_at_least_validation():
    assert kitchen.validate({"name": "Milk"})["keepAtLeast"] == ""
    assert kitchen.validate({"name": "Milk", "keepAtLeast": 2})["keepAtLeast"] == Decimal("2")
    with pytest.raises(HttpError, match="keepAtLeast must be a number"):
        kitchen.validate({"name": "Milk", "keepAtLeast": "lots"})


def test_kitchen_put_keeps_keep_level(cfg, table):
    _, milk = call(cfg, "POST", "/api/kitchen/items", {"name": "Milk", "quantity": 2, "keepAtLeast": 2})
    assert milk["keepAtLeast"] == 2
    _, cleared = call(cfg, "PUT", f"/api/kitchen/items/{milk['id']}", {"name": "Milk", "quantity": 1})
    assert cleared["keepAtLeast"] == ""  # PUT replaces; the page sends keepAtLeast back each time


def test_shopping_crud_and_dedupe(cfg, table):
    status, milk = call(cfg, "POST", "/api/shopping/items", {"name": "Milk", "quantity": 2, "unit": "L"})
    assert status == 201 and milk["addedBy"] == "Zach" and milk["checked"] is False
    status, again = call(cfg, "POST", "/api/shopping/items", {"name": " milk "})
    assert status == 200 and again["alreadyOnList"] and again["id"] == milk["id"]
    call(cfg, "POST", "/api/shopping/items", {"name": "Bread"})

    _, listing = call(cfg, "GET", "/api/shopping/items")
    assert [e["name"] for e in listing["items"]] == ["Milk", "Bread"]

    _, done = call(cfg, "PUT", f"/api/shopping/items/{milk['id']}", {"checked": True})
    assert done["checked"] is True and "restocked" not in done
    _, listing = call(cfg, "GET", "/api/shopping/items")
    assert [e["name"] for e in listing["items"]] == ["Bread", "Milk"]  # checked sink to the bottom

    # Once checked off, adding milk again makes a new entry.
    status, _ = call(cfg, "POST", "/api/shopping/items", {"name": "Milk"})
    assert status == 201

    assert call(cfg, "POST", "/api/shopping/clear-checked")[1] == {"removed": 1}
    status, _ = call(cfg, "DELETE", f"/api/shopping/items/{listing['items'][0]['id']}")
    assert status == 204
    assert [e["name"] for e in call(cfg, "GET", "/api/shopping/items")[1]["items"]] == ["Milk"]


def test_update_missing_entry_is_409(cfg, table):
    with pytest.raises(HttpError) as err:
        call(cfg, "PUT", "/api/shopping/items/00000000-0000-0000-0000-000000000000", {"checked": True})
    assert err.value.status == 409


@pytest.mark.parametrize(
    "body,message",
    [
        ({}, "name is required"),
        ({"name": "x", "quantity": -1}, "between 0"),
        ({"name": "x", "itemId": "nope"}, "Invalid item id"),
    ],
)
def test_validation(body, message):
    with pytest.raises(HttpError, match=message):
        shopping.validate(body)


def test_check_off_restocks(cfg, table):
    _, milk = call(cfg, "POST", "/api/kitchen/items", {"name": "Whole milk", "quantity": 0, "unit": "L"})
    call(cfg, "POST", "/api/kitchen/items", {"name": "Eggs", "quantity": 2, "keepAtLeast": 12})
    _, buy_milk = call(cfg, "POST", "/api/shopping/items", {"name": "milk", "quantity": 2, "itemId": milk["id"]})
    _, buy_eggs = call(cfg, "POST", "/api/shopping/items", {"name": "eggs"})  # matched by name
    _, buy_soap = call(cfg, "POST", "/api/shopping/items", {"name": "soap"})  # not a kitchen item yet

    _, done = call(cfg, "PUT", f"/api/shopping/items/{buy_milk['id']}", {"checked": True, "restock": True})
    assert done["restocked"]["quantity"] == 2 and done["restockedNew"] is False
    _, done = call(cfg, "PUT", f"/api/shopping/items/{buy_eggs['id']}", {"checked": True, "restock": True})
    assert done["restocked"]["quantity"] == 12  # no amount on the entry: up to the keep level
    _, done = call(cfg, "PUT", f"/api/shopping/items/{buy_soap['id']}", {"checked": True, "restock": True})
    assert done["restockedNew"] is True  # no match: added to the pantry
    assert (done["restocked"]["name"], done["restocked"]["quantity"], done["restocked"]["location"]) == (
        "soap",
        1,
        "pantry",
    )

    # Already checked: restocking again does nothing.
    _, again = call(cfg, "PUT", f"/api/shopping/items/{buy_milk['id']}", {"checked": True, "restock": True})
    assert "restocked" not in again
    assert shopping.ShoppingStore(table).kitchen.get(milk["id"])["quantity"] == 2


def test_out_of_and_needs(table):
    store = shopping.ShoppingStore(table)
    k = store.kitchen
    milk = k.create({"name": "Milk", "quantity": 1, "unit": "L", "keepAtLeast": 2, "location": "fridge"}, "Zach")
    eggs = k.create({"name": "Eggs", "quantity": 3, "keepAtLeast": 12}, "Zach")
    k.create({"name": "Yogurt", "quantity": 1, "expires": "2026-12-01"}, "Zach")
    k.create({"name": "Cheese", "quantity": 1, "expires": "2026-12-07"}, "Zach")
    k.create({"name": "Rice", "quantity": 1, "keepAtLeast": 1, "expires": "2027-06-01"}, "Zach")

    out = store.out_of(milk["id"], "Zach")
    assert out["item"]["quantity"] == 0
    entry = out["shoppingEntry"]
    assert (entry["name"], entry["quantity"], entry["unit"], entry["itemId"]) == ("Milk", 2, "L", milk["id"])
    assert store.out_of(milk["id"], "Zach")["shoppingEntry"]["alreadyOnList"]  # listed once
    store.add({"name": "Bin bags"}, "Zach")

    needs = store.needs(today=dt.date(2026, 12, 5))
    assert [(i["name"], i["onList"]) for i in needs["out"]] == [("Milk", True)]
    assert [(i["name"], i["onList"]) for i in needs["low"]] == [("Eggs", False)]
    assert [i["name"] for i in needs["expired"]] == ["Yogurt"]
    assert [i["name"] for i in needs["expiringSoon"]] == ["Cheese"]
    assert [e["name"] for e in needs["onList"]] == ["Milk", "Bin bags"]
    assert eggs["id"] not in {e["itemId"] for e in needs["onList"]}


def test_needs_route(cfg, table):
    status, body = call(cfg, "GET", "/api/shopping/needs")
    assert status == 200 and body == {"out": [], "low": [], "expired": [], "expiringSoon": [], "onList": []}


def test_out_of_unknown_item_is_409(table):
    with pytest.raises(HttpError) as err:
        shopping.ShoppingStore(table).out_of("00000000-0000-0000-0000-000000000000", "Zach")
    assert err.value.status == 409


@pytest.mark.parametrize(
    "a,b",
    [
        ("Apples", "apple"),
        ("  Whole  Milk ", "whole milk"),
        ("tomatoes", "Tomato"),
        ("berries", "berry"),
        ("cookies", "cookie"),
        ("boxes", "box"),
        ("Corn tortillas", "corn tortilla"),
    ],
)
def test_same_ignores_case_spacing_and_plurals(a, b):
    assert shopping._same(a, b) and shopping._same(b, a)


@pytest.mark.parametrize(
    "a,b",
    [("apple juice", "apples"), ("corn tortillas", "flour tortillas"), ("glass", "glas"), ("oat milk", "milk")],
)
def test_same_keeps_different_items_apart(a, b):
    assert not shopping._same(a, b)


def test_check_off_restocks_plural_name_and_creates_missing(cfg, table):
    _, apple = call(cfg, "POST", "/api/kitchen/items", {"name": "Apple", "quantity": 1, "location": "fridge"})
    _, buy = call(cfg, "POST", "/api/shopping/items", {"name": "Apples", "quantity": 4, "unit": "apple"})
    _, done = call(cfg, "PUT", f"/api/shopping/items/{buy['id']}", {"checked": True, "restock": True})
    assert done["restocked"]["id"] == apple["id"] and done["restocked"]["quantity"] == 5
    assert done["restockedNew"] is False

    _, buy = call(cfg, "POST", "/api/shopping/items", {"name": "Pears", "quantity": 3, "unit": "pear"})
    _, done = call(cfg, "PUT", f"/api/shopping/items/{buy['id']}", {"checked": True, "restock": True})
    new = done["restocked"]
    assert done["restockedNew"] is True
    assert (new["name"], new["quantity"], new["unit"], new["location"]) == ("Pears", 3, "pear", "pantry")
    assert len(call(cfg, "GET", "/api/kitchen/items")[1]["items"]) == 2


def test_restock_from_zero_clears_remaining(table):
    store = shopping.ShoppingStore(table)
    cumin = store.kitchen.create({"name": "Cumin", "quantity": 0, "unit": "jar", "remaining": 10}, "Zach")
    paprika = store.kitchen.create({"name": "Paprika", "quantity": 1, "unit": "jar", "remaining": 40}, "Zach")
    for name in ("cumin", "paprika"):
        entry = store.add({"name": name, "quantity": 1}, "Zach")
        store.update(entry["id"], {"checked": True, "restock": True}, "Zach")
    assert store.kitchen.get(cumin["id"])["remaining"] == ""  # was out: the new jar is full
    assert store.kitchen.get(paprika["id"])["remaining"] == 40  # the open jar is still 40% full


def test_needs_low_by_remaining(table):
    store = shopping.ShoppingStore(table)
    k = store.kitchen
    k.create({"name": "Cumin", "quantity": 1, "unit": "jar", "remaining": 20, "location": "spices"}, "Zach")
    k.create({"name": "Paprika", "quantity": 1, "unit": "jar", "remaining": 50, "location": "spices"}, "Zach")
    k.create({"name": "Oregano", "quantity": 2, "unit": "jar", "remaining": 10, "location": "spices"}, "Zach")
    store.add({"name": "cumins"}, "Zach")  # on the list under a plural name

    needs = store.needs(today=dt.date(2026, 12, 5))
    assert [(i["name"], i["onList"]) for i in needs["low"]] == [("Cumin", True)]  # Oregano has a spare jar
