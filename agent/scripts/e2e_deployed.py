"""End-to-end test of the deployed assistant, through the same path a browser takes.

  AWS_PROFILE=default uv run python scripts/e2e_deployed.py question.wav

1. Mints a short-lived site session cookie for a test identity ("e2e-test"). The signing key is
   read from SSM in-process and never printed.
2. POST https://zacharycorbishley.com/api/assistant/connect (CloudFront -> API Lambda signs the URL).
3. Streams the WAV (16 kHz mono PCM16) to the returned wss:// URL in real time and prints
   transcripts, tool calls and timing of the spoken reply.
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
import urllib.request
import uuid
import wave

import boto3
import websockets

from familyapi import session

SITE = "https://zacharycorbishley.com"
FRAME = 1280  # 40 ms of 16 kHz PCM16


def connect_url(chat_id: str | None = None) -> str:
    param = boto3.client("ssm", region_name="us-east-1").get_parameter(Name="/family-apps/api-secrets", WithDecryption=True)
    key = json.loads(param["Parameter"]["Value"])["session_key"]
    cookie = session.sign({"sub": "e2e-test", "name": "Zach", "email": ""}, key, 300)
    req = urllib.request.Request(f"{SITE}/api/assistant/connect", method="POST",
                                 data=json.dumps({"chatId": chat_id or str(uuid.uuid4())}).encode(),
                                 headers={"origin": SITE, "cookie": f"__Host-session={cookie}",
                                          "content-type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read())["url"]


async def converse(url: str, pcm: bytes, listen_s: float) -> None:
    t0 = time.monotonic()
    first_audio: float | None = None
    audio_bytes = 0
    async with websockets.connect(url, max_size=None) as ws:
        async def reader():
            nonlocal first_audio, audio_bytes
            async for raw in ws:
                msg = json.loads(raw)
                if msg["type"] == "audio":
                    audio_bytes += len(base64.b64decode(msg["data"]))
                    first_audio = first_audio or time.monotonic() - t0
                elif msg["type"] == "transcript":
                    if msg["final"]:
                        print(f"[{msg['role']}] {msg['text']}")
                else:
                    print(msg)

        task = asyncio.create_task(reader())
        for i in range(0, len(pcm), FRAME):
            if task.done():
                break
            await ws.send(json.dumps({"type": "audio", "data": base64.b64encode(pcm[i:i + FRAME]).decode()}))
            await asyncio.sleep(0.04)
        deadline = time.monotonic() + listen_s
        while time.monotonic() < deadline and not task.done():
            await asyncio.sleep(0.25)
        if not task.done():
            await ws.send(json.dumps({"type": "stop"}))
            task.cancel()
        elif task.exception():
            print("connection ended:", task.exception())
    if first_audio is not None:
        print(f"spoken reply: {audio_bytes / 2 / 24000:.1f}s of audio; first audio {first_audio:.1f}s after start")
    else:
        print("no audio received")


def main() -> None:
    with wave.open(sys.argv[1]) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), "need 16 kHz mono PCM16"
        pcm = w.readframes(w.getnframes())
    listen_s = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    asyncio.run(converse(connect_url(), pcm, listen_s))


if __name__ == "__main__":
    main()
