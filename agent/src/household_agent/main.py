"""AgentCore Runtime entry point: one WebSocket conversation per connection.

Nova Sonic (via Strands BidiAgent) handles listening, speaking and turn-taking. Anything that
needs the household data goes through the single `household_manager` tool.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import time

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from starlette.websockets import WebSocketDisconnect
from strands import tool
from strands.bidi.agent import BidiAgent
from strands.bidi.models import BedrockNovaSonicModel
from strands.bidi.types.media import AudioDelta

from familyapi.kitchen import KitchenStore

from . import protocol, ticket
from .manager import HouseholdManager

logger = logging.getLogger("household_agent")
app = BedrockAgentCoreApp()

VOICE_MODEL_ID = os.environ.get("VOICE_MODEL_ID", "amazon.nova-2-5-sonic")
VOICE_ID = os.environ.get("VOICE_ID", "matthew")
OUTPUT_SAMPLE_RATE = 24000
IDLE_TIMEOUT_S = int(os.environ.get("IDLE_TIMEOUT_S", "120"))

SYSTEM_PROMPT = """You are the voice of a family's household assistant. You are talking with {name}.
Keep replies short and conversational: one or two sentences, spoken aloud.
For anything about the household (kitchen and pantry stock, what's expiring, shopping, chores),
use the household_manager tool with a clear request in plain words.
Always say a short phrase out loud first, before calling the tool, such as "One sec, checking." or
"Okay, adding that now." so the family member isn't left in silence while it works.
Never invent inventory details; only report what the tool returns.
If the tool says confirmation is needed, read the summary back and ask before doing it."""


def make_household_manager_tool(manager: HouseholdManager):
    @tool
    async def household_manager(request: str) -> str:
        """Ask the household manager to look up or change household data (kitchen inventory, expiry dates, shopping).

        Args:
            request: What the family member wants, in plain words, e.g. "add two litres of milk to the fridge".
        """
        try:
            return await manager.ask(request)
        except Exception:
            logger.exception("household_manager failed")
            return "Sorry, I couldn't reach the household records just now."

    return household_manager


@functools.cache
def kitchen_table():
    import boto3

    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def build_voice_agent(caller: ticket.Caller) -> BidiAgent:
    manager = HouseholdManager(KitchenStore(kitchen_table()), caller.name)
    model = BedrockNovaSonicModel(
        model_id=VOICE_MODEL_ID,
        voice=VOICE_ID,
        audio={"input": {"sample_rate": 16000}, "output": {"sample_rate": OUTPUT_SAMPLE_RATE}},
    )
    return BidiAgent(
        model=model,
        tools=[make_household_manager_tool(manager)],
        system_prompt=SYSTEM_PROMPT.format(name=caller.name),
    )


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
    caller = ticket.verify(websocket.headers.get(ticket.TICKET_HEADER))
    if caller is None:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    logger.info(json.dumps({"event": "conversation_start", "caller": caller.sub, "conv": caller.conversation_id}))

    agent = build_voice_agent(caller)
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
        try:
            await websocket.close()
        except RuntimeError:
            pass  # already closed


if __name__ == "__main__":
    app.run(log_level="info")
