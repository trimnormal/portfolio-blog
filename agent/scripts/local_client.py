"""Local test client: talk to the agent over ws://localhost:8080/ws (or a pre-signed wss URL).

  SESSION_KEY=dev uv run python scripts/local_client.py --text "What's in the pantry?"
  SESSION_KEY=dev uv run python scripts/local_client.py --wav question.wav   # 16 kHz mono PCM16 WAV
  ... --url "wss://..."                                                      # deployed, pre-signed

Writes the agent's spoken reply to reply.wav and prints transcripts / tool calls.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import time
import uuid
import wave

import websockets
from familyapi import session

from household_agent.ticket import TICKET_HEADER

FRAME_BYTES = 1280  # 40 ms of 16 kHz PCM16


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--text")
    p.add_argument("--wav")
    p.add_argument("--url", default="ws://localhost:8080/ws")
    p.add_argument("--seconds", type=float, default=25)
    args = p.parse_args()

    headers = {}
    if args.url.startswith("ws://"):
        conv = f"local-test-chat-{uuid.uuid4().hex}"
        token = session.sign({"sub": "local-test", "name": "Zach", "conv": conv}, os.environ["SESSION_KEY"], 300)
        headers[TICKET_HEADER] = token
        headers["X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"] = conv  # AgentCore sets this when deployed

    audio_out = bytearray()
    rate = 24000
    async with websockets.connect(args.url, additional_headers=headers, max_size=None) as ws:

        async def reader():
            nonlocal rate
            async for raw in ws:
                msg = json.loads(raw)
                if msg["type"] == "audio":
                    audio_out.extend(base64.b64decode(msg["data"]))
                    rate = msg["rate"]
                elif msg["type"] == "transcript" and msg["final"]:
                    print(f"[{msg['role']}] {msg['text']}")
                else:
                    print(msg if msg["type"] != "transcript" else "", end="" if msg["type"] == "transcript" else "\n")

        task = asyncio.create_task(reader())
        if args.text:
            await ws.send(json.dumps({"type": "text", "text": args.text}))
        if args.wav:
            with wave.open(args.wav) as w:
                assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, (
                    "need 16k mono PCM16"
                )
                pcm = w.readframes(w.getnframes())
            for i in range(0, len(pcm), FRAME_BYTES):
                await ws.send(
                    json.dumps({"type": "audio", "data": base64.b64encode(pcm[i : i + FRAME_BYTES]).decode()})
                )
                await asyncio.sleep(0.04)  # real time
            silence = base64.b64encode(bytes(FRAME_BYTES)).decode()
            for _ in range(50):  # 2 s of silence so Nova detects end of turn
                await ws.send(json.dumps({"type": "audio", "data": silence}))
                await asyncio.sleep(0.04)
        started = time.monotonic()
        while time.monotonic() - started < args.seconds and not task.done():
            await asyncio.sleep(0.25)
        await ws.send(json.dumps({"type": "stop"}))
        task.cancel()

    if audio_out:
        with wave.open("reply.wav", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(bytes(audio_out))
        print(f"wrote reply.wav ({len(audio_out) / 2 / rate:.1f}s at {rate} Hz)")


if __name__ == "__main__":
    asyncio.run(main())
