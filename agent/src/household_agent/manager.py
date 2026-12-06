"""The household manager: a Claude agent (Bedrock) with tools over the family's data.

Nova Sonic hands it requests through the `household_manager` voice tool. It keeps its own
conversation history for the length of one voice conversation, so follow-ups ("and the eggs?")
work. Kitchen tools wrap familyapi.kitchen.KitchenStore, the same code the HTTP API uses.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal
from typing import Any

from familyapi.kitchen import LOCATIONS, KitchenStore
from familyapi.web import HttpError
from strands import Agent, tool

# Claude Opus 4.6 until this account's Bedrock quota for newer Claude models is raised from 0;
# then set MANAGER_MODEL_ID=us.anthropic.claude-opus-5-5 (no code change).
MANAGER_MODEL_ID = os.environ.get("MANAGER_MODEL_ID", "us.anthropic.claude-opus-4-6-v1")
MANAGER_EFFORT = os.environ.get("MANAGER_EFFORT", "low")  # voice turns want speed; raise if quality lags

CHANNELS = {
    "voice": ("You get requests relayed from a voice assistant; your reply is read aloud, so answer in one to\n"
              "three short plain sentences with no lists, markdown or IDs."),
    "text": ("The family member is typing to you in a chat. Reply in plain text: short and direct, a few\n"
             "sentences at most; a simple dash list is fine for several items. No markdown, no IDs."),
}

SYSTEM_PROMPT = """You manage a family's household data. You are acting for {name}. Today is {today}.
{channel}

Kitchen inventory: use the kitchen tools; never guess what's in stock. Locations are {locations}.
Match items by name loosely ("milk" matches "whole milk"). For "we used / finished X", lower the
quantity (to 0 if finished) rather than deleting. Only delete when asked to remove an item, and
kitchen_remove needs confirmed=true: the first call returns a summary; relay it as a question and
only confirm after the family member agrees in a later request. If a tool returns an error,
explain it briefly."""


def _json(value: Any) -> str:
    return json.dumps(value, default=lambda v: float(v) if isinstance(v, Decimal) else str(v))


def kitchen_tools(store: KitchenStore, actor: str) -> list:
    """Tools bound to one store and one family member (recorded as updatedBy)."""

    def run(fn, *args) -> str:
        try:
            return _json(fn(*args))
        except HttpError as err:
            return _json({"error": err.message})

    @tool
    def kitchen_list() -> str:
        """List every item in the kitchen inventory with id, name, quantity, unit, location, expires (YYYY-MM-DD) and notes."""
        return run(store.list)

    @tool
    def kitchen_add(name: str, quantity: float = 1, unit: str = "", location: str = "pantry",
                    expires: str = "", notes: str = "") -> str:
        """Add a new item to the kitchen inventory.

        Args:
            name: Item name, e.g. "whole milk".
            quantity: How many/how much (0 to 100000).
            unit: Optional unit, e.g. "L", "kg", "cans".
            location: One of pantry, fridge, freezer, spices, other.
            expires: Optional expiry date as YYYY-MM-DD.
            notes: Optional short note.
        """
        return run(store.create, {"name": name, "quantity": quantity, "unit": unit, "location": location,
                                  "expires": expires, "notes": notes}, actor)

    @tool
    def kitchen_update(item_id: str, quantity: float | None = None, name: str | None = None,
                       unit: str | None = None, location: str | None = None,
                       expires: str | None = None, notes: str | None = None) -> str:
        """Change some fields of an existing item; fields left out stay the same.

        Args:
            item_id: The item's id from kitchen_list.
            quantity: New quantity (use 0 when something is used up).
            name: New name.
            unit: New unit.
            location: New location (pantry, fridge, freezer, spices, other).
            expires: New expiry date YYYY-MM-DD, or "" to clear it.
            notes: New notes.
        """
        changes = {k: v for k, v in {"quantity": quantity, "name": name, "unit": unit, "location": location,
                                     "expires": expires, "notes": notes}.items() if v is not None}
        return run(store.patch, item_id, changes, actor)

    @tool
    def kitchen_remove(item_id: str, confirmed: bool = False) -> str:
        """Delete an item from the inventory. Without confirmed=true this only returns what would be deleted.

        Args:
            item_id: The item's id from kitchen_list.
            confirmed: Set true only after the family member has agreed to the deletion.
        """
        try:
            item = store.get(item_id)
        except HttpError as err:
            return _json({"error": err.message})
        if item is None:
            return _json({"error": "No item with that id"})
        if not confirmed:
            return _json({"needs_confirmation": f"Delete {item['name']} from the {item['location']}?"})
        store.delete(item_id)
        return _json({"deleted": item["name"]})

    return [kitchen_list, kitchen_add, kitchen_update, kitchen_remove]


class HouseholdManager:
    """One per voice conversation."""

    def __init__(self, store: KitchenStore, caller_name: str, model: Any = None, channel: str = "voice") -> None:
        if model is None:
            from strands.models.bedrock import BedrockModel

            model = BedrockModel(
                model_id=MANAGER_MODEL_ID,
                max_tokens=4000,
                # Opus 4.6 runs without thinking unless asked; adaptive is also valid on Opus 5.5.
                additional_request_fields={"thinking": {"type": "adaptive"}, "output_config": {"effort": MANAGER_EFFORT}},
            )
        self.agent = Agent(
            model=model,
            tools=kitchen_tools(store, caller_name),
            system_prompt=SYSTEM_PROMPT.format(name=caller_name, today=dt.date.today().isoformat(),
                                               locations=", ".join(LOCATIONS), channel=CHANNELS[channel]),
            callback_handler=None,
        )

    async def ask(self, request: str) -> str:
        result = await self.agent.invoke_async(request)
        return str(result).strip() or "Done."

    def ask_sync(self, request: str) -> str:
        return str(self.agent(request)).strip() or "Done."
