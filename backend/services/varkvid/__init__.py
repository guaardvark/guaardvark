"""VarkVid: narrated motion-graphics videos made without video generation.

A short brief becomes a plan a person approves, and the plan becomes an MP4 and
a Shotcut project. Nothing here needs a GPU: pictures are drawn on the CPU, melt
composites them, and the voice comes from Kokoro or Piper.
"""

import os

ENABLE_ENV = "GUAARDVARK_VARKVID"
ROUTE = "/varkvid"


def enabled() -> bool:
    return os.environ.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
