"""/status names the models each lane holds, for Manage models' Remove (#477).

The backend refuses to remove a model the Audio Foundry has loaded; with the
catalog ids here it refuses only that model, not every model of the lane.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends.audio_fx import FxBackend  # noqa: E402
from backends.music_gen import MusicGenBackend  # noqa: E402
from backends.voice_gen import VoiceGenBackend  # noqa: E402
from service.dispatcher import Dispatcher, Intent  # noqa: E402


def _engine(loaded: bool):
    return SimpleNamespace(is_loaded=loaded, name="engine", vram_mb_estimate=0, last_vram_mb=0,
                           availability=lambda: (True, None))


def test_fx_and_music_name_the_engine_that_holds_its_model():
    assert FxBackend(_engine(False), _engine(True)).loaded_models == ["stable-audio-3-medium"]
    assert FxBackend(_engine(False), _engine(False)).loaded_models == []
    assert MusicGenBackend(_engine(True), _engine(False)).loaded_models == ["ace-step"]


def test_voice_names_each_resident_engine_by_its_catalog_id(tmp_path):
    voice = VoiceGenBackend(tmp_path)
    voice._chatterbox = _engine(False)
    voice._chatterbox_mtl = _engine(True)
    voice._kokoro = _engine(True)
    assert voice.loaded_models == ["chatterbox-multilingual", "kokoro"]


def test_status_carries_the_loaded_models():
    d = Dispatcher()
    d.register(Intent.FX, FxBackend(_engine(True), _engine(False)))
    assert d.status()["fx"]["loaded_models"] == ["stable-audio-open"]
