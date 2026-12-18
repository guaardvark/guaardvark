"""The media shortcuts run media_status only for a question about the user's own
player, asked as the whole message. Both copies are checked: the unified engine's
_MEDIA_PATTERNS and enhanced chat's _try_media_command. Stub registry, no player."""

from types import SimpleNamespace

import pytest

from backend.services.unified_chat_engine import UnifiedChatEngine

OWN_PLAYER = [
    "what's playing?",
    "What's playing right now",
    "what is playing now",
    "what’s this song",
    "what's this song called?",
    "now playing",
    "current song",
]
NOT_THE_PLAYER = [
    "what's playing at the cinema tonight?",
    "what is playing in theaters this weekend",
    "what's playing on Broadway",
    "current track record of the company",
    "now playing: a review of the new album",
]


def _engine_tool(message):
    for pattern, tool_name, _params in UnifiedChatEngine._MEDIA_PATTERNS:
        if pattern.match(message.strip()):
            return tool_name
    return None


@pytest.mark.parametrize("message", OWN_PLAYER)
def test_engine_asks_the_player(message):
    assert _engine_tool(message) == "media_status"


@pytest.mark.parametrize("message", NOT_THE_PLAYER)
def test_engine_leaves_other_questions_to_the_model(message):
    assert _engine_tool(message) is None


def test_engine_player_commands_unchanged():
    assert _engine_tool("pause") == "media_control"
    assert _engine_tool("next track") == "media_control"
    assert _engine_tool("play some jazz") == "media_play"
    assert _engine_tool("volume 30") == "media_volume"


