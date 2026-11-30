"""The system voice: the voice Guaardvark speaks with when a caller names none.

One setting, chosen in Settings → Voice or the Audio Studio. Spoken replies,
the Discord bot, the ``generate_speech`` tool, the command line and scheduled
narration all fall back to it, so choosing a voice once changes all of them.
Unset, each keeps the default it always had.

The value is a voice id as Audio Foundry takes it: a built-in Kokoro voice
(``af_heart``) or a saved cloned voice (``clone:<clip>``). A saved voice that
has since been deleted, or whose consent was withdrawn, no longer counts, and
callers are back on their own default without the setting being rewritten.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

SYSTEM_VOICE_SETTING = "voice_system_voice"


def stored_system_voice() -> str:
    """The saved setting as it is, known or not. Empty when unset."""
    from backend.utils.settings_utils import get_setting
    return (get_setting(SYSTEM_VOICE_SETTING, default="") or "").strip()


def system_voice() -> str:
    """The system voice when it is one Audio Foundry can speak with now, else ''."""
    from backend.services.audio_foundry_models import known_voice_ids
    chosen = stored_system_voice()
    if not chosen:
        return ""
    try:
        return chosen if chosen in known_voice_ids() else ""
    except Exception as e:  # noqa: BLE001 - an unreadable catalog must not stop speech
        logger.warning("system voice not checked: %s", e)
        return ""


def set_system_voice(voice_id: str) -> str:
    """Save the system voice; an empty id clears it. Returns what was stored.

    Raises ValueError for an id Audio Foundry does not know.
    """
    from backend.services.audio_foundry_models import known_voice_ids
    from backend.utils.settings_utils import save_setting
    voice_id = (voice_id or "").strip()
    if voice_id and voice_id not in known_voice_ids():
        raise ValueError(f"'{voice_id}' is not a built-in or saved voice.")
    save_setting(SYSTEM_VOICE_SETTING, voice_id)
    return stored_system_voice()


def describe() -> dict:
    """``{voice, label, stored}`` for a settings screen: ``voice`` is the one in
    use ('' when none), ``stored`` what was saved even if it is gone now."""
    from backend.services.audio_foundry_models import voice_label
    voice = system_voice()
    return {"voice": voice, "label": voice_label(voice) if voice else "", "stored": stored_system_voice()}
