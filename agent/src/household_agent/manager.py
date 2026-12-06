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
from familyapi.shopping import ShoppingStore
from familyapi.web import HttpError
from strands import Agent, tool

from . import proposals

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
explain it briefly. Items can have a keep-stocked level (keep_at_least, e.g. milk 2 L, eggs 12);
set it when someone says "we always want X" or "keep at least X". Items can also track how much
is left in the open container (remaining, a percent: "the cumin is half gone" = 50); the last
container at 25% or less counts as low.

Shopping list: when someone says we're out of something, or finished or used up the last of it,
use kitchen_out_of (sets it to 0 and puts it on the list); if it isn't in the inventory, just
shopping_add it. For "what do we need?", "I'm going to the store" or similar, call
what_do_we_need and give one answer covering what's out, low, expired or expiring soon, and
what's already on the list; say which of the out/low items aren't on the list yet and offer to
add them. For [spoken] answers, summarize (how many things, roughly what kind, the most
important few) and mention the full list is on the shopping page in the family apps. For
[typed] answers, give a plain dash list and mention the shopping page (/app/shopping/).
When someone says they bought something on the list, check it off with restock so the kitchen
quantity goes up (if the kitchen didn't have it, restock adds it to the pantry: mention that).

Photos: a family member may share up to five photos at once (groceries, a shelf, the fridge) and
ask you to add or remove what's in them. Count each item once even if it shows up in several
photos. If a request mentions a photo but none is attached, use view_latest_photo. Never change
the inventory directly from a photo; go through a proposal:
- Call kitchen_list, then propose_photo_changes once with every change: "add" for new items,
  "increase"/"decrease" (by an amount) or "remove" for items already in the inventory (use their
  item_id), with an approximate quantity, a sensible location, and a short note when unsure.
  Groceries being put away usually mean add/increase; items used up or thrown away mean decrease.
- For [typed]: the proposal is shown as a card just below your reply, where they can edit and
  apply it, so reply with one short sentence (mention anything you weren't sure about) and don't
  list the items.
- For [spoken]: briefly say what you found and ask whether to go ahead.
- If they confirm in words ("yes", "all but the pickles", "only two milks"), call
  apply_photo_proposal with their changes. Never add those items with the kitchen tools yourself:
  the proposal can be applied only once, which prevents double counting."""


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
        """List every item in the kitchen inventory with id, name, quantity, unit, location, expires (YYYY-MM-DD), notes, keepAtLeast and remaining (% left in the open container, "" if not tracked)."""
        return run(store.list)

    @tool
    def kitchen_add(
        name: str,
        quantity: float = 1,
        unit: str = "",
        location: str = "pantry",
        expires: str = "",
        notes: str = "",
        keep_at_least: float | None = None,
        remaining: float | None = None,
    ) -> str:
        """Add a new item to the kitchen inventory.

        Args:
            name: Item name, e.g. "whole milk".
            quantity: How many/how much (0 to 100000).
            unit: Optional unit, e.g. "L", "kg", "cans".
            location: One of pantry, fridge, freezer, spices, other.
            expires: Optional expiry date as YYYY-MM-DD.
            notes: Optional short note.
            keep_at_least: Optional keep-stocked level in the same unit; below it the item counts as low.
            remaining: Optional percent (0-100) left in the open container, e.g. 50 for a half-used jar.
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
                "keepAtLeast": "" if keep_at_least is None else keep_at_least,
                "remaining": "" if remaining is None else remaining,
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
        keep_at_least: float | None = None,
        remaining: float | None = None,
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
            keep_at_least: New keep-stocked level (0 stops tracking it).
            remaining: Percent (0-100) left in the open container, e.g. 50 when "the cumin is half gone".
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
                "keepAtLeast": keep_at_least,
                "remaining": remaining,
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


def shopping_tools(store: ShoppingStore, actor: str) -> list:
    """Shopping list tools bound to one store and one family member (recorded as addedBy/updatedBy)."""

    def run(fn, *args) -> str:
        try:
            return _json(fn(*args))
        except HttpError as err:
            return _json({"error": err.message})

    @tool
    def shopping_list() -> str:
        """List the shopping list: id, name, quantity, unit, notes, checked, addedBy. Unchecked entries come first."""
        return run(store.list)

    @tool
    def shopping_add(
        name: str, quantity: float | None = None, unit: str = "", notes: str = "", item_id: str = ""
    ) -> str:
        """Put something on the shopping list. If it's already on the list (unchecked), returns that entry with alreadyOnList.

        Args:
            name: What to buy, e.g. "milk".
            quantity: Optional amount to buy.
            unit: Optional unit, e.g. "L", "dozen".
            notes: Optional short note, e.g. "the oat one".
            item_id: Optional id of the matching kitchen item (from kitchen_list), so checking it off restocks that item.
        """
        data = {"name": name, "unit": unit, "notes": notes, "itemId": item_id}
        if quantity is not None:
            data["quantity"] = quantity
        return run(store.add, data, actor)

    @tool
    def shopping_check_off(entry_id: str, restock: bool = True, quantity: float | None = None) -> str:
        """Check an entry off the shopping list (it was bought).

        Args:
            entry_id: The entry's id from shopping_list.
            restock: Also raise the matching kitchen item's quantity (by the entry's quantity, or up to its keep level, or by 1); adds it to the pantry if the kitchen doesn't have it.
            quantity: Optional amount actually bought, if different from the entry ("bought 2 L milk").
        """
        changes: dict[str, Any] = {"checked": True, "restock": restock}
        if quantity is not None:
            changes["quantity"] = quantity
        return run(store.update, entry_id, changes, actor)

    @tool
    def shopping_remove(entry_id: str) -> str:
        """Take an entry off the shopping list without buying it (e.g. "never mind the bread").

        Args:
            entry_id: The entry's id from shopping_list.
        """

        def remove() -> dict[str, Any]:
            entry = store.get(entry_id)
            if entry is None:
                return {"error": "No entry with that id"}
            store.delete(entry_id)
            return {"removed": entry["name"]}

        return run(remove)

    @tool
    def kitchen_out_of(item_id: str) -> str:
        """We're out of a kitchen item: set its quantity to 0 and add it to the shopping list (once).

        Args:
            item_id: The item's id from kitchen_list.
        """
        return run(store.out_of, item_id, actor)

    @tool
    def what_do_we_need() -> str:
        """Everything for "what do we need?": kitchen items that are out, low (below keep level, or the last container at most 25% full), expired or expiring
        within 3 days (each with onList), plus the unchecked shopping list (onList)."""
        return run(store.needs)

    return [shopping_list, shopping_add, shopping_check_off, shopping_remove, kitchen_out_of, what_do_we_need]


def proposal_tools(manager: HouseholdManager) -> list:
    @tool
    def propose_photo_changes(changes: list[dict]) -> str:
        """Propose inventory changes from a photo for the family member to review (nothing is changed yet).

        Args:
            changes: One object per change: {"action": "add"|"increase"|"decrease"|"remove",
                "name": new item name (add only), "item_id": id from kitchen_list (increase/decrease/remove),
                "quantity": amount to add/take away, or the starting amount for add,
                "unit": e.g. "L" (add only), "location": pantry|fridge|freezer|spices|other (add only),
                "expires": optional YYYY-MM-DD (add only), "note": optional short note, e.g. "might be oat milk"}.
        """
        proposal, problems = proposals.build(changes, manager.store)
        if proposal is not None:
            manager.remember_proposal(proposal)
        return _json(
            {
                "proposal_id": proposal.id if proposal else None,
                "rows": proposal.public()["rows"] if proposal else [],
                "problems": problems,
            }
        )

    @tool
    def apply_photo_proposal(
        proposal_id: str, skip: list[int] | None = None, quantities: dict[str, float] | None = None
    ) -> str:
        """Apply a photo proposal the family member confirmed in words. Each proposal can be applied once.

        Args:
            proposal_id: The proposal_id returned by propose_photo_changes.
            skip: Row indexes they don't want.
            quantities: Corrected quantities by row index, e.g. {"0": 2}.
        """
        proposal = manager.proposals.get(proposal_id)
        if proposal is None:
            return _json({"error": "No such proposal in this conversation"})
        skip_set = set(skip or [])
        rows = [
            {"index": i, **({"quantity": (quantities or {})[str(i)]} if str(i) in (quantities or {}) else {})}
            for i in range(len(proposal.rows))
            if i not in skip_set
        ]
        try:
            return _json(proposals.apply(proposal, rows, manager.store, manager.actor))
        except proposals.ProposalError as err:
            return _json({"error": str(err)})

    return [propose_photo_changes, apply_photo_proposal]


class HouseholdManager:
    """One per AgentCore session, shared by that page's typed and spoken requests."""

    def __init__(self, store: KitchenStore, caller_name: str, model: Any = None) -> None:
        self._lock = threading.Lock()  # Strands agents aren't safe to call concurrently
        self.latest_photos: list[bytes] = []  # most recent photos shared in this session
        self.store, self.actor = store, caller_name
        self.proposals: dict[str, proposals.Proposal] = {}  # this conversation's photo proposals
        self._turn_proposal: proposals.Proposal | None = None  # proposed during the current turn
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
            tools=[
                *kitchen_tools(store, caller_name),
                *shopping_tools(ShoppingStore(store.table), caller_name),
                self._view_latest_photo_tool(),
                *proposal_tools(self),
            ],
            system_prompt=SYSTEM_PROMPT.format(
                name=caller_name, today=dt.date.today().isoformat(), locations=", ".join(LOCATIONS)
            ),
            callback_handler=None,
        )

    def _view_latest_photo_tool(self):
        @tool
        def view_latest_photo() -> dict:
            """Look at the most recent photos shared in this conversation (for requests like "check the photo I sent")."""
            if not self.latest_photos:
                return {"status": "error", "content": [{"text": "No photo has been shared in this conversation yet."}]}
            return {
                "status": "success",
                "content": [{"image": {"format": "jpeg", "source": {"bytes": b}}} for b in self.latest_photos],
            }

        return view_latest_photo

    def remember_proposal(self, proposal: proposals.Proposal) -> None:
        self.proposals[proposal.id] = proposal
        while len(self.proposals) > 10:
            del self.proposals[next(iter(self.proposals))]
        self._turn_proposal = proposal

    def ask_sync(self, request: str, channel: str = "typed", images: list[bytes] | None = None) -> str:
        return self.ask_with_proposal(request, channel, images)[0]

    def ask_with_proposal(
        self, request: str, channel: str = "typed", images: list[bytes] | None = None
    ) -> tuple[str, dict[str, Any] | None]:
        """channel: "typed" or "spoken" (tells the model how to phrase the answer).

        Returns the reply and, if the model proposed photo changes this turn, the proposal.
        """
        with self._lock:  # typed and spoken requests in one session take turns
            self._turn_proposal = None
            prompt: Any = f"[{channel}] {request}"
            if images:
                self.latest_photos = list(images)
                tag = "[photo attached]" if len(images) == 1 else f"[{len(images)} photos attached]"
                prompt = [
                    {"text": f"[{channel}] {tag} {request}"},
                    *({"image": {"format": "jpeg", "source": {"bytes": b}}} for b in images),
                ]
            reply = str(self.agent(prompt)).strip() or "Done."
            proposal = self._turn_proposal
            return reply, (proposal.public() if proposal and proposal.status == "pending" else None)

    def resolve_proposal(self, proposal_id: str, rows: Any, dismiss: bool = False) -> dict[str, Any]:
        """Apply (or dismiss) a proposal from the page's card: no model call, but recorded in the
        conversation so later typed or spoken requests know what changed."""
        with self._lock:
            proposal = self.proposals.get(proposal_id)
            if proposal is None:
                raise proposals.ProposalError("That proposal has expired. Send the photos again.")
            if dismiss:
                if proposal.status != "pending":
                    raise proposals.ProposalError(f"That proposal was already {proposal.status}.")
                proposal.status = "dismissed"
                result: dict[str, Any] = {"applied": [], "failed": [], "skipped": [r["name"] for r in proposal.rows]}
                said, answered = "Dismissed the photo proposal.", "Okay, I didn't change anything."
            else:
                result = proposals.apply(proposal, rows, self.store, self.actor)
                said = "Applied the photo proposal from the card."
                answered = (
                    "; ".join(
                        [
                            *(["Done: " + ", ".join(result["applied"])] if result["applied"] else []),
                            *(["Couldn't: " + ", ".join(result["failed"])] if result["failed"] else []),
                            *(["Skipped: " + ", ".join(result["skipped"])] if result["skipped"] else []),
                        ]
                    )
                    or "Nothing was selected, so nothing changed."
                )
            if self.agent.messages and self.agent.messages[-1]["role"] == "assistant":
                self.agent.messages.append({"role": "user", "content": [{"text": f"[typed] {said}"}]})
                self.agent.messages.append({"role": "assistant", "content": [{"text": answered}]})
            return {**result, "summary": answered, "status": proposal.status}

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
                request = re.sub(r"^(\[[a-z0-9 ]+\]\s*)+", "", " ".join(texts)).strip()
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
