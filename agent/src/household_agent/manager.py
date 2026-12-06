"""The household manager: a Claude agent (Bedrock) with tools over the family's data.

There is one per AgentCore session, i.e. per open assistant page. Typed messages and Nova
Sonic's `household_manager` voice tool both go through it, so follow-ups ("and the eggs?") work
across modes. Kitchen tools wrap familyapi.kitchen.KitchenStore, the same code the HTTP API uses.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import threading
from decimal import Decimal
from typing import Any

from familyapi.kitchen import LOCATIONS, KitchenStore
from familyapi.web import HttpError
from strands import Agent, tool

# Claude Opus 4.6 until this account's Bedrock quota for newer Claude models is raised from 0;
# then set MANAGER_MODEL_ID=us.anthropic.claude-opus-5-5 (no code change).
MANAGER_MODEL_ID = os.environ.get("MANAGER_MODEL_ID", "us.anthropic.claude-opus-4-6-v1")
MANAGER_EFFORT = os.environ.get("MANAGER_EFFORT", "low")  # voice turns want speed; raise if quality lags

SYSTEM_PROMPT = """You manage a family's household data. You are acting for {name}. Today is {today}.
Requests are tagged [typed] (shown as text in a chat) or [spoken] (relayed from a voice
conversation and read aloud). Both kinds belong to the same conversation, so a follow-up in
one may refer to the other.
For [spoken]: one to three short plain sentences; no lists, markdown or IDs.
For [typed]: plain text, short and direct; a simple dash list is fine for several items; no
markdown, no IDs.

Kitchen inventory: use the kitchen tools; never guess what's in stock. Locations are {locations}.
Match items by name loosely ("milk" matches "whole milk"). For "we used / finished X", lower the
quantity (to 0 if finished) rather than deleting. Only delete when asked to remove an item, and
kitchen_remove needs confirmed=true: the first call returns a summary; relay it as a question and
only confirm after the family member agrees in a later request. If a tool returns an error,
explain it briefly.

Photos: a family member may share a photo (groceries, a shelf, the fridge) and ask you to add or
remove what's in it. If a request mentions a photo but none is attached, use view_latest_photo.
First say what you can identify: item, approximate quantity and a sensible location, and how sure
you are when it's unclear. Ask whether to go ahead. Change nothing based on a photo until they
confirm in a later request, then apply exactly what they confirmed (they may drop or correct
items). To remove items seen in a photo, match them to existing inventory by name and lower the
quantities (to 0 if they're gone)."""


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
    def kitchen_add(
        name: str, quantity: float = 1, unit: str = "", location: str = "pantry", expires: str = "", notes: str = ""
    ) -> str:
        """Add a new item to the kitchen inventory.

        Args:
            name: Item name, e.g. "whole milk".
            quantity: How many/how much (0 to 100000).
            unit: Optional unit, e.g. "L", "kg", "cans".
            location: One of pantry, fridge, freezer, spices, other.
            expires: Optional expiry date as YYYY-MM-DD.
            notes: Optional short note.
        """
        return run(
            store.create,
            {
                "name": name,
                "quantity": quantity,
                "unit": unit,
                "location": location,
                "expires": expires,
                "notes": notes,
            },
            actor,
        )

    @tool
    def kitchen_update(
        item_id: str,
        quantity: float | None = None,
        name: str | None = None,
        unit: str | None = None,
        location: str | None = None,
        expires: str | None = None,
        notes: str | None = None,
    ) -> str:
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
        changes = {
            k: v
            for k, v in {
                "quantity": quantity,
                "name": name,
                "unit": unit,
                "location": location,
                "expires": expires,
                "notes": notes,
            }.items()
            if v is not None
        }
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
    """One per AgentCore session, shared by that page's typed and spoken requests."""

    def __init__(self, store: KitchenStore, caller_name: str, model: Any = None) -> None:
        self._lock = threading.Lock()  # Strands agents aren't safe to call concurrently
        self.latest_photo: bytes | None = None  # most recent photo shared in this session
        if model is None:
            from strands.models.bedrock import BedrockModel

            model = BedrockModel(
                model_id=MANAGER_MODEL_ID,
                max_tokens=4000,
                # Opus 4.6 runs without thinking unless asked; adaptive is also valid on Opus 5.5.
                additional_request_fields={
                    "thinking": {"type": "adaptive"},
                    "output_config": {"effort": MANAGER_EFFORT},
                },
            )
        self.agent = Agent(
            model=model,
            tools=[*kitchen_tools(store, caller_name), self._view_latest_photo_tool()],
            system_prompt=SYSTEM_PROMPT.format(
                name=caller_name, today=dt.date.today().isoformat(), locations=", ".join(LOCATIONS)
            ),
            callback_handler=None,
        )

    def _view_latest_photo_tool(self):
        @tool
        def view_latest_photo() -> dict:
            """Look at the most recent photo shared in this conversation (for requests like "check the photo I sent")."""
            if self.latest_photo is None:
                return {"status": "error", "content": [{"text": "No photo has been shared in this conversation yet."}]}
            return {
                "status": "success",
                "content": [{"image": {"format": "jpeg", "source": {"bytes": self.latest_photo}}}],
            }

        return view_latest_photo

    def ask_sync(self, request: str, channel: str = "typed", image: bytes | None = None) -> str:
        """channel: "typed" or "spoken" (tells the model how to phrase the answer)."""
        with self._lock:  # typed and spoken requests in one session take turns
            prompt: Any = f"[{channel}] {request}"
            if image is not None:
                self.latest_photo = image
                prompt = [
                    {"text": f"[{channel}] [photo attached] {request}"},
                    {"image": {"format": "jpeg", "source": {"bytes": image}}},
                ]
            return str(self.agent(prompt)).strip() or "Done."

    async def ask(self, request: str, channel: str = "spoken") -> str:
        return await asyncio.to_thread(self.ask_sync, request, channel)

    def recent_exchanges(self, limit: int = 4) -> list[dict[str, Any]]:
        """The last few request/answer pairs as plain text messages (tool traffic dropped).

        Used to seed the voice model's history so it knows what was just said by typing.
        """
        pairs: list[tuple[str, str]] = []
        request: str | None = None
        for message in list(self.agent.messages):
            texts = [b["text"] for b in message.get("content", []) if "text" in b]
            has_tool = any("toolUse" in b or "toolResult" in b for b in message.get("content", []))
            if message["role"] == "user" and texts and not has_tool:
                request = re.sub(r"^\[(typed|spoken)\]\s*(\[photo attached\]\s*)?", "", " ".join(texts)).strip()
            elif message["role"] == "assistant" and texts and not has_tool and request:
                pairs.append((request, " ".join(texts).strip()))
                request = None
        out: list[dict[str, Any]] = []
        for asked, answered in pairs[-limit:]:
            out += [
                {"role": "user", "content": [{"text": asked}]},
                {"role": "assistant", "content": [{"text": answered}]},
            ]
        return out
