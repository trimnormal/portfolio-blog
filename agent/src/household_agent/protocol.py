"""Browser <-> agent WebSocket protocol (JSON text frames).

Client -> agent:
  {"type": "audio", "data": "<base64 PCM16 mono 16 kHz>"}
  {"type": "text",  "text": "..."}
  {"type": "stop"}

Agent -> client:
  {"type": "audio", "data": "<base64 PCM16>", "rate": 24000}
  {"type": "transcript", "role": "user"|"assistant", "id": "...", "text": "...", "final": bool}
  {"type": "tool", "names": ["household_manager"]}
  {"type": "proposal", "proposal": {...}}       # the draft changed (same shape as the HTTP reply's)
  {"type": "interrupted"}                      # barge-in: drop queued playback
  {"type": "status", "text": "..."}
  {"type": "error", "text": "..."}
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from strands.bidi.types import (
    BidiAudioDeltaEvent,
    BidiBargeInEvent,
    BidiConnectionRestartEvent,
    BidiToolUseBlocksEvent,
    BidiTranscriptBlockEvent,
    BidiTranscriptDeltaEvent,
)
from strands.bidi.types.media import AudioDelta

MAX_TEXT_CHARS = 2000
MAX_AUDIO_FRAME_BYTES = 64 * 1024  # ~2 s of 16 kHz PCM16; browser sends ~40 ms frames


class Stop(Exception):
    """The client asked to end the conversation."""


class ProtocolError(ValueError):
    """A frame the client should never send."""


def parse_client_message(raw: str | bytes) -> str | AudioDelta:
    """Turn one client frame into a BidiAgent input. Raises Stop or ProtocolError."""
    try:
        msg = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProtocolError("frame is not JSON") from exc
    if not isinstance(msg, dict):
        raise ProtocolError("frame must be a JSON object")

    kind = msg.get("type")
    if kind == "audio":
        data = msg.get("data")
        if not isinstance(data, str):
            raise ProtocolError("audio.data must be base64 text")
        try:
            pcm = base64.b64decode(data, validate=True)
        except binascii.Error as exc:
            raise ProtocolError("audio.data is not valid base64") from exc
        if not pcm or len(pcm) > MAX_AUDIO_FRAME_BYTES or len(pcm) % 2:
            raise ProtocolError("audio frame has an invalid size")
        return AudioDelta(format="pcm", source={"bytes": pcm})
    if kind == "text":
        text = msg.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ProtocolError("text.text must be non-empty")
        return text.strip()[:MAX_TEXT_CHARS]
    if kind == "stop":
        raise Stop()
    raise ProtocolError(f"unknown frame type: {kind!r}")


def to_client_message(event: Any) -> dict[str, Any] | None:
    """Map a BidiAgent output event to a client frame (None = not forwarded)."""
    if isinstance(event, BidiAudioDeltaEvent):
        return {"type": "audio", "data": event.audio, "rate": event.sample_rate}
    if isinstance(event, BidiTranscriptDeltaEvent):
        return {"type": "transcript", "role": event.role, "id": event.content_id, "text": event.delta, "final": False}
    if isinstance(event, BidiTranscriptBlockEvent):
        return {
            "type": "transcript",
            "role": event.role,
            "id": event.content_id,
            "text": event.transcript,
            "final": True,
        }
    if isinstance(event, BidiBargeInEvent):
        return {"type": "interrupted"}
    if isinstance(event, BidiToolUseBlocksEvent):
        return {"type": "tool", "names": [use["name"] for use in event.tool_uses]}
    if isinstance(event, BidiConnectionRestartEvent):
        return {"type": "status", "text": "reconnecting voice"}
    return None
