"""Sing it in my voice: a song's vocal re-sung in a saved voice. Experimental.

The work is the Audio Foundry plugin's (plugins/audio_foundry/backends/
voice_sing.py, POST /sing). This module holds the one switch in front of it,
off until a person turns it on in Settings → Voice. While it is off the
backend's /api/audio-foundry/sing route refuses, the Audio Studio shows
nothing of it, and Manage models does not list its separator.
"""

from __future__ import annotations

SETTING_KEY = "voice_sing_in_voice_enabled"

# Manage-models row of the vocal separator the plugin needs
# (backend/services/audio_foundry_models.py).
SEPARATOR_MODEL_ID = "hdemucs-high"


def enabled() -> bool:
    from backend.utils.settings_utils import get_setting
    return bool(get_setting(SETTING_KEY, default=False, cast=bool))


def set_enabled(on: bool) -> bool:
    """Save the switch and return what is stored."""
    from backend.utils.settings_utils import save_setting
    save_setting(SETTING_KEY, "true" if on else "false")
    return enabled()
