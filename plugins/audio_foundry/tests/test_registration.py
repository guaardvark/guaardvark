"""Unit tests for service.registration.register_output.

Mocks httpx.post so we can exercise the success and failure paths without a
live backend. A failed registration must NOT raise — the generate response
must still succeed because the file is already on disk.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends.base import GenerationResult  # noqa: E402
from service.registration import register_output  # noqa: E402


def _make_result(tmp_path: Path) -> GenerationResult:
    f = tmp_path / "foo.wav"
    f.write_bytes(b"RIFFtest")
    return GenerationResult(
        path=f,
        duration_s=1.0,
        sample_rate=44100,
        meta={"backend": "mock", "seed": 7},
    )


def test_register_output_success_returns_document_dict(tmp_path):
    result = _make_result(tmp_path)

    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json.return_value = {
        "success": True,
        "message": "Output registered",
        "data": {"id": 42, "filename": "foo.wav", "path": "Audio/foo.wav"},
    }

    with patch("service.registration.httpx.post", return_value=fake_response) as mock_post:
        doc = register_output(result)

    assert doc is not None
    assert doc["id"] == 42
    mock_post.assert_called_once()
    call_kwargs = mock_post.call_args.kwargs
    assert call_kwargs["json"]["folder_name"] == "Audio"
    assert call_kwargs["json"]["file_metadata"]["seed"] == 7
    assert call_kwargs["json"]["physical_path"].endswith("foo.wav")


def test_register_output_http_error_returns_none(tmp_path):
    result = _make_result(tmp_path)

    with patch("service.registration.httpx.post", side_effect=httpx.ConnectError("refused")):
        doc = register_output(result)

    assert doc is None  # non-fatal, file still on disk


def test_register_output_non_2xx_returns_none(tmp_path):
    result = _make_result(tmp_path)

    fake_response = MagicMock()
    fake_response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "500", request=MagicMock(), response=MagicMock()
    )

    with patch("service.registration.httpx.post", return_value=fake_response):
        doc = register_output(result)

    assert doc is None


def test_register_output_sends_absolute_path(tmp_path):
    """Backend needs the absolute path — we resolve relative paths before sending."""
    rel_file = tmp_path / "foo.wav"
    rel_file.write_bytes(b"RIFFtest")
    result = GenerationResult(
        path=Path("foo.wav"),  # intentionally relative
        duration_s=1.0,
        sample_rate=44100,
        meta={},
    )

    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json.return_value = {"data": {"id": 1}}

    with patch("service.registration.httpx.post", return_value=fake_response) as mock_post:
        register_output(result)

    sent_path = mock_post.call_args.kwargs["json"]["physical_path"]
    assert Path(sent_path).is_absolute()


def test_spoken_display_name_uses_the_first_words():
    from service.registration import spoken_display_name

    assert spoken_display_name("Hello and welcome to the show.", ".wav") == "Hello and welcome to the show.wav"
    long = "one two three four five six seven eight nine ten"
    assert spoken_display_name(long, ".wav") == "one two three four five six seven eight.wav"


def test_spoken_display_name_drops_characters_files_refuses():
    from service.registration import spoken_display_name

    assert spoken_display_name('Is it "a/b"?\n<yes>', ".mp3") == "Is it a b yes.mp3"
    assert spoken_display_name("", ".wav") == "Voice.wav"
    assert spoken_display_name(None, ".wav") == "Voice.wav"
    assert spoken_display_name("?!...", ".wav") == "Voice.wav"


def test_spoken_display_name_caps_length_at_a_word():
    from service.registration import spoken_display_name

    name = spoken_display_name("Supercalifragilistic " * 8, ".wav")
    assert len(name) <= 60 + len(".wav")
    assert not name.startswith(" ") and "  " not in name


def test_register_output_sends_subfolder_and_display_name(tmp_path):
    result = _make_result(tmp_path)
    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json.return_value = {"data": {"id": 3}}

    with patch("service.registration.httpx.post", return_value=fake_response) as mock_post:
        register_output(result, subfolder="Voice", filename="Hello there.wav")
        sent = mock_post.call_args.kwargs["json"]
        assert sent["subfolder_name"] == "Voice"
        assert sent["filename"] == "Hello there.wav"

        register_output(result)
        sent = mock_post.call_args.kwargs["json"]
        assert "subfolder_name" not in sent and "filename" not in sent


def _ok_response():
    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json.return_value = {"success": True, "data": {"id": 1}}
    return fake_response


def test_a_song_asks_the_backend_to_name_it_with_its_title(tmp_path):
    with patch("service.registration.httpx.post", return_value=_ok_response()) as mock_post:
        register_output(_make_result(tmp_path), backend_url="http://b", name_as_song=True,
                        song_title="Harbour Lights")

    payload = mock_post.call_args.kwargs["json"]
    assert payload["name_as"] == "song"
    assert payload["title"] == "Harbour Lights"
    assert "filename" not in payload


def test_a_song_without_a_title_still_asks_to_be_named_as_a_song(tmp_path):
    with patch("service.registration.httpx.post", return_value=_ok_response()) as mock_post:
        register_output(_make_result(tmp_path), backend_url="http://b", name_as_song=True)

    payload = mock_post.call_args.kwargs["json"]
    assert payload["name_as"] == "song"
    assert "title" not in payload


def test_a_display_name_wins_over_song_naming(tmp_path):
    with patch("service.registration.httpx.post", return_value=_ok_response()) as mock_post:
        register_output(_make_result(tmp_path), backend_url="http://b", filename="Take (cover).wav",
                        name_as_song=True, song_title="Ignored")

    payload = mock_post.call_args.kwargs["json"]
    assert payload["filename"] == "Take (cover).wav"
    assert "name_as" not in payload and "title" not in payload
