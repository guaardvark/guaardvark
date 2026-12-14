#!/usr/bin/env python3
"""Decode audio the app streamed with the backend's own decoder.

backend/socketio_events.py:handle_voice_stream_end passes the concatenated
voice:stream_chunk bytes to backend/utils/faster_whisper_utils.py:decode_audio.
This runs that function on a file of such bytes (VoiceStreamTest writes one to
core/network/build/voice/streamed.wav) and prints what it decoded, so the
format is checked against the handler rather than against an assumption.

Needs PyAV and numpy (the backend's requirements). Run from the repository root:

    python3 mobile/android/tools/voice_decode_check.py mobile/android/core/network/build/voice/streamed.wav
"""
import importlib.util
import io
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
# Loaded as a file: importing the backend package would start its Flask-SocketIO setup.
_spec = importlib.util.spec_from_file_location(
    "faster_whisper_utils", os.path.join(ROOT, "backend", "utils", "faster_whisper_utils.py")
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
decode_audio = _module.decode_audio


def main(path: str, expect_seconds: float | None) -> int:
    with open(path, "rb") as f:
        data = f.read()
    audio = decode_audio(io.BytesIO(data))
    seconds = len(audio) / 16000.0
    peak = float(abs(audio).max()) if len(audio) else 0.0
    print(f"{path}: {len(data)} bytes -> {len(audio)} samples at 16 kHz ({seconds:.3f} s), peak {peak:.3f}")
    if expect_seconds is not None and abs(seconds - expect_seconds) > 0.05:
        print(f"expected about {expect_seconds} s")
        return 1
    return 0 if len(audio) else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else None))
