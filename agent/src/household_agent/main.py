"""AgentCore Runtime entry point: one WebSocket conversation per connection.

Nova Sonic (via Strands BidiAgent) handles listening, speaking and turn-taking. Anything that
needs the household data goes through the single `household_manager` tool.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import os
import time

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from familyapi.assistant import owns_upload
from familyapi.kitchen import KitchenStore
from starlette.websockets import WebSocketDisconnect
from strands import tool
from strands.bidi.agent import BidiAgent
from strands.bidi.models import BedrockNovaSonicModel
from strands.bidi.types.media import AudioDelta

from . import proposals, protocol, ticket
from .manager import HouseholdManager
from .photos import load as load_photo

logger = logging.getLogger("household_agent")
app = BedrockAgentCoreApp()

VOICE_MODEL_ID = os.environ.get("VOICE_MODEL_ID", "amazon.nova-2-5-sonic")
VOICE_ID = os.environ.get("VOICE_ID", "matthew")
OUTPUT_SAMPLE_RATE = 24000
IDLE_TIMEOUT_S = int(os.environ.get("IDLE_TIMEOUT_S", "120"))

SYSTEM_PROMPT = """You are the voice of a family's household assistant. You are talking with {name}.
Keep replies short and conversational: one or two sentences, spoken aloud.
For anything about the household (kitchen and pantry stock, what's expiring, shopping, chores, or
a photo they've shared in the chat), use the household_manager tool with a clear request in plain
words. You can't see photos yourself; the household manager can.
Always say a short phrase out loud first, before calling the tool, such as "One sec, checking." or
"Okay, adding that now." so the family member isn't left in silence while it works.
Never invent inventory details; only report what the tool returns.
If the tool says confirmation is needed, read the summary back and ask before doing it.
The household manager remembers this whole conversation, including anything typed in the chat.
When a request refers to something earlier ("those", "that one", "and the eggs?"), pass it to the
tool as-is instead of asking what they mean."""


def make_household_manager_tool(manager: HouseholdManager, on_draft=None):
    """on_draft: async callback given the draft when a spoken request changed it (the page's card)."""

    @tool
    async def household_manager(request: str) -> str:
        """Ask the household manager to look up or change household data (kitchen inventory, expiry dates, shopping).

        Args:
            request: What the family member wants, in plain words, e.g. "add two litres of milk to the fridge".
        """
        try:
            reply, draft = await asyncio.to_thread(manager.ask_with_proposal, request, "spoken")
        except Exception:
            logger.exception("household_manager failed")
            return "Sorry, I couldn't reach the household records just now."
        if draft and on_draft:
            with contextlib.suppress(Exception):  # the page may have gone; the reply still matters
                await on_draft(draft)
        return reply

    return household_manager


@functools.cache
def kitchen_table():
    import boto3

    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def build_voice_agent(caller: ticket.Caller, manager: HouseholdManager, on_draft=None) -> BidiAgent:
    model = BedrockNovaSonicModel(
        model_id=VOICE_MODEL_ID,
        voice=caller.voice or VOICE_ID,
        audio={"input": {"sample_rate": 16000}, "output": {"sample_rate": OUTPUT_SAMPLE_RATE}},
    )
    return BidiAgent(
        model=model,
        tools=[make_household_manager_tool(manager, on_draft)],
        system_prompt=SYSTEM_PROMPT.format(name=caller.name),
        messages=manager.recent_exchanges(),  # what was just typed in this page's chat
    )


# --- Per-session state ------------------------------------------------------------------------------
# AgentCore routes every request with the same session id to the same microVM, and the page uses
# one session id (<sub>-chat-<chatId>) for both typed messages and voice chat. So one manager per
# session gives both modes a shared conversation, and the page's warm-up starts the microVM that
# the voice chat will later connect to.

MAX_TEXT_CHARS = 2000
MAX_PHOTOS = 5
SESSION_HEADER = "x-amzn-bedrock-agentcore-runtime-session-id"
_SESSIONS: dict[str, tuple[HouseholdManager, float]] = {}
SESSION_TTL_S = 30 * 60
SESSIONS_MAX = 50


def _header(context, name: str) -> str | None:
    headers = getattr(context, "request_headers", None) or {}
    return next((v for k, v in headers.items() if k.lower() == name), None)


def session_manager(session_id: str, caller: ticket.Caller) -> HouseholdManager:
    """The session's manager (one short conversation history shared by typing and voice)."""
    now = time.monotonic()
    for sid, (_, used) in list(_SESSIONS.items()):
        if now - used > SESSION_TTL_S:
            del _SESSIONS[sid]
    if session_id not in _SESSIONS and len(_SESSIONS) >= SESSIONS_MAX:
        del _SESSIONS[min(_SESSIONS, key=lambda sid: _SESSIONS[sid][1])]
    manager = _SESSIONS.get(session_id, (None, 0.0))[0]
    if manager is None:
        manager = HouseholdManager(KitchenStore(kitchen_table()), caller.name)
    _SESSIONS[session_id] = (manager, now)
    return manager


def caller_for_session(token: str | None, session_id: str | None) -> ticket.Caller | None:
    """A valid ticket that was issued for exactly this session (refused anywhere else)."""
    caller = ticket.verify(token)
    if caller is None or not session_id or caller.conversation_id != session_id:
        return None
    return caller


# --- Text chat: HTTP invocations (POST /invocations), relayed by the API Lambda -------------------


def photo_keys(payload: dict) -> list[str] | None:
    """The message's photo keys (imageKeys, or the older single imageKey); None if malformed."""
    keys = payload.get("imageKeys", [payload["imageKey"]] if payload.get("imageKey") else [])
    if not isinstance(keys, list) or len(keys) > MAX_PHOTOS or len(set(map(str, keys))) != len(keys):
        return None
    return keys


def handle_text(payload, context, make_manager=session_manager) -> dict:
    session_id = getattr(context, "session_id", None)
    caller = caller_for_session(_header(context, ticket.TICKET_HEADER), session_id)
    if caller is None:
        return {"error": "unauthorized"}
    if not isinstance(payload, dict):
        return {"error": "text is required"}
    if payload.get("warm") is True:
        return {"warm": True}  # page opened: the session (microVM) is now started; no model call
    if isinstance(payload.get("apply"), dict):
        return handle_apply(payload["apply"], make_manager(session_id, caller))
    text = payload.get("text")
    keys = photo_keys(payload)
    if keys is None:
        return {"error": f"send at most {MAX_PHOTOS} photos"}
    if not isinstance(text, str) or not (text.strip() or keys):
        return {"error": "text is required"}
    if not all(owns_upload(session_id, k) for k in keys):  # only photos uploaded for this session
        return {"error": "unauthorized"}
    try:
        images = [load_photo(k) for k in keys]
    except Exception:
        logger.exception("photo load failed")
        return {"error": "I couldn't open one of those photos. Please try again."}
    try:
        default = "What's in this photo?" if len(keys) == 1 else "What's in these photos?"
        request = text.strip()[:MAX_TEXT_CHARS] or default
        reply, proposal = make_manager(session_id, caller).ask_with_proposal(request, "typed", images)
    except Exception:
        logger.exception("text chat failed")
        return {"error": "The household manager is unavailable right now."}
    return {"reply": reply, **({"proposal": proposal} if proposal else {})}


def handle_apply(data: dict, manager: HouseholdManager) -> dict:
    """The proposal card's Apply / Dismiss: applied through KitchenStore, no model call."""
    try:
        revision = data.get("revision")
        revision = revision if isinstance(revision, int) and not isinstance(revision, bool) else None
        result = manager.resolve_proposal(
            str(data.get("proposalId")), data.get("rows"), data.get("dismiss") is True, revision
        )
    except proposals.ProposalError as err:
        return {"error": str(err)}
    except Exception:
        logger.exception("apply failed")
        return {"error": "Couldn't update the inventory just now. Please try again."}
    return {"applied": result}


@app.entrypoint
def text_chat(payload, context):
    return handle_text(payload, context)


# --- Voice chat: WebSocket /ws ---------------------------------------------------------------------


class Activity:
    """Tracks the audio stream and conversation activity for one connection.

    Nova Sonic only ends a turn while audio is streaming, so when the browser isn't sending
    microphone audio (typing, mic muted or not allowed) we feed it silence. The idle watchdog
    ends the call when nobody has spoken or typed for a while, so a forgotten tab stops billing.
    """

    FRAME_SECONDS = 0.04
    SILENCE = bytes(1280)  # 40 ms of 16 kHz PCM16

    def __init__(self) -> None:
        now = time.monotonic()
        self.last_client_audio = 0.0
        self.last_activity = now

    def client_audio(self) -> None:
        self.last_client_audio = time.monotonic()

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def idle_for(self) -> float:
        return time.monotonic() - self.last_activity

    async def silence(self):
        while True:
            await asyncio.sleep(self.FRAME_SECONDS)
            if time.monotonic() - self.last_client_audio > 5 * self.FRAME_SECONDS:
                return AudioDelta(format="pcm", source={"bytes": self.SILENCE})


@app.websocket
async def conversation(websocket, context):
    session_id = websocket.headers.get(SESSION_HEADER)
    caller = caller_for_session(websocket.headers.get(ticket.TICKET_HEADER), session_id)
    if caller is None:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    logger.info(json.dumps({"event": "conversation_start", "caller": caller.sub, "conv": caller.conversation_id}))

    async def show_draft(draft):  # a spoken request changed the draft: update the page's card
        await websocket.send_json({"type": "proposal", "proposal": draft})

    agent = build_voice_agent(caller, session_manager(session_id, caller), show_draft)
    activity = Activity()

    async def receive():
        while True:
            try:
                item = protocol.parse_client_message(await websocket.receive_text())
            except protocol.ProtocolError as err:
                await websocket.send_json({"type": "error", "text": str(err)})
                continue
            if isinstance(item, str):
                activity.touch()
            else:
                activity.client_audio()
            return item

    async def send(event):
        frame = protocol.to_client_message(event)
        if frame is None:
            return
        if frame["type"] in ("transcript", "tool") or (frame["type"] == "audio"):
            activity.touch()  # someone spoke, or the assistant is talking/working
        await websocket.send_json(frame)

    run = asyncio.create_task(agent.run(inputs=[receive, activity.silence], outputs=[send]))

    async def watchdog():
        while not run.done():
            await asyncio.sleep(5)
            if activity.idle_for() > IDLE_TIMEOUT_S:
                await websocket.send_json({"type": "status", "text": "ended after a quiet spell"})
                run.cancel()

    guard = asyncio.create_task(watchdog())
    try:
        await run
    except (protocol.Stop, WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        guard.cancel()
        logger.info(json.dumps({"event": "conversation_end", "caller": caller.sub, "conv": caller.conversation_id}))
        with contextlib.suppress(RuntimeError):  # already closed
            await websocket.close()


if __name__ == "__main__":
    app.run(log_level="info")
