import base64
import json

import pytest
from strands.bidi.types import (
    BidiAudioDeltaEvent,
    BidiBargeInEvent,
    BidiToolUseBlocksEvent,
    BidiTranscriptBlockEvent,
    BidiTranscriptDeltaEvent,
    BidiUsageEvent,
)

from household_agent import protocol


def frame(**msg):
    return json.dumps(msg)


def test_audio_frame_becomes_pcm_audio_delta():
    pcm = bytes(range(64))
    item = protocol.parse_client_message(frame(type="audio", data=base64.b64encode(pcm).decode()))
    assert item.format == "pcm" and item.source["bytes"] == pcm


def test_text_frame_is_stripped_and_capped():
    assert protocol.parse_client_message(frame(type="text", text="  hi  ")) == "hi"
    assert len(protocol.parse_client_message(frame(type="text", text="x" * 5000))) == protocol.MAX_TEXT_CHARS


def test_stop_frame():
    with pytest.raises(protocol.Stop):
        protocol.parse_client_message(frame(type="stop"))


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps(["list"]),
        frame(type="audio", data=123),
        frame(type="audio", data="***not base64***"),
        frame(type="audio", data=base64.b64encode(b"odd").decode()),  # odd byte count: not PCM16
        frame(type="audio", data=base64.b64encode(bytes(protocol.MAX_AUDIO_FRAME_BYTES + 2)).decode()),
        frame(type="text", text="   "),
        frame(type="video"),
    ],
)
def test_rejects_bad_frames(raw):
    with pytest.raises(protocol.ProtocolError):
        protocol.parse_client_message(raw)


def test_output_events_map_to_client_frames():
    audio = BidiAudioDeltaEvent(audio="QUJD", format="pcm", sample_rate=24000, channels=1, content_id="c1")
    assert protocol.to_client_message(audio) == {"type": "audio", "data": "QUJD", "rate": 24000}
    delta = BidiTranscriptDeltaEvent(delta="hel", role="user", content_id="c2")
    assert protocol.to_client_message(delta)["final"] is False
    block = BidiTranscriptBlockEvent(transcript="hello", role="assistant", content_id="c3")
    assert protocol.to_client_message(block) == {
        "type": "transcript",
        "role": "assistant",
        "id": "c3",
        "text": "hello",
        "final": True,
    }
    assert protocol.to_client_message(BidiBargeInEvent()) == {"type": "interrupted"}
    tools = BidiToolUseBlocksEvent(tool_uses=[{"toolUseId": "t1", "name": "household_manager", "input": {}}])
    assert protocol.to_client_message(tools) == {"type": "tool", "names": ["household_manager"]}


def test_internal_events_are_not_forwarded():
    usage = BidiUsageEvent(input_tokens=1, output_tokens=1, total_tokens=2)
    assert protocol.to_client_message(usage) is None
