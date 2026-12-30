"""generate_music: lyrics from ACE-Step 1.5's planner when instrumental=false
comes without them (#698). Backend calls are faked."""

import pytest

from backend.tools.audio_tools import GenerateMusicTool

PLAN = "/api/audio-foundry/plan-music"
GEN = "/api/audio-foundry/generate/music"
VERBATIM = "/api/settings/verbatim_prompts"
ARRANGEMENT = {"caption": "warm folk ballad, acoustic guitar, male vocals", "bpm": 84,
               "keyscale": "G major", "timesignature": "4", "vocal_language": "en",
               "lyrics": "[verse]\nThe harbour lights are low\nThe boats come home slow\n[chorus]\nHome, home"}


def _backend(monkeypatch, answers):
    from backend.utils import backend_http
    sent = []

    def fake(method, path, payload=None, **kwargs):
        sent.append((method, path, payload))
        answer = answers[path]
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        return backend_http.BackendResponse(status=200, body=answer, data=answer.get("data", answer))

    monkeypatch.setattr(backend_http, "request_json", fake)
    return sent


def _paths(sent):
    return [p for _, p, _ in sent]


def _generated(sent):
    return next(payload for _, p, payload in sent if p == GEN)


def test_left_out_and_no_lyrics_stays_an_instrumental_without_the_planner(monkeypatch):
    sent = _backend(monkeypatch, {GEN: {"job_id": "abc123", "status": "queued"}})
    GenerateMusicTool().execute(style="ambient pads")
    assert PLAN not in _paths(sent)
    assert _generated(sent)["instrumental_only"] is True


def test_instrumental_false_without_lyrics_has_the_planner_write_them(monkeypatch):
    sent = _backend(monkeypatch, {VERBATIM: {"data": {"enabled": False}},
                                  PLAN: {"arrangement": ARRANGEMENT},
                                  GEN: {"job_id": "abc123", "status": "queued"}})
    res = GenerateMusicTool().execute(style="a song about a harbour at night", seconds=60, instrumental=False)

    assert res.success
    plan_payload = next(payload for _, p, payload in sent if p == PLAN)
    assert plan_payload["lyrics"] == "" and plan_payload["instrumental_only"] is False
    assert plan_payload["duration_s"] == 60
    body = _generated(sent)
    assert body["instrumental_only"] is False
    assert body["lyrics"] == ARRANGEMENT["lyrics"]
    assert body["style_prompt"] == ARRANGEMENT["caption"]
    assert body["arrangement_accepted"] is True and body["model"] == "ace-step-1.5"
    assert body["bpm"] == 84 and body["keyscale"] == "G major"
    assert res.output["lyrics_written"] == ARRANGEMENT["lyrics"]


@pytest.mark.parametrize("value", [False, "false"])
def test_false_as_text_counts_too(monkeypatch, value):
    sent = _backend(monkeypatch, {VERBATIM: {"data": {"enabled": False}},
                                  PLAN: {"arrangement": ARRANGEMENT}, GEN: {"job_id": "abc123"}})
    GenerateMusicTool().execute(style="harbour song", instrumental=value)
    assert PLAN in _paths(sent)


def test_given_lyrics_skip_the_planner(monkeypatch):
    sent = _backend(monkeypatch, {GEN: {"job_id": "abc123"}})
    GenerateMusicTool().execute(style="folk", lyrics="[verse]\nmy own words", instrumental=False)
    assert PLAN not in _paths(sent)
    assert _generated(sent)["lyrics"] == "[verse]\nmy own words"


def test_v1_has_no_planner_and_asks_for_lyrics(monkeypatch):
    sent = _backend(monkeypatch, {})
    res = GenerateMusicTool().execute(style="folk", instrumental=False, model="ace-step")
    assert not res.success and "pass lyrics" in res.error and "ACE-Step v1" in res.error
    assert sent == []


def test_verbatim_prompts_on_asks_for_lyrics(monkeypatch):
    sent = _backend(monkeypatch, {VERBATIM: {"data": {"enabled": True}}})
    res = GenerateMusicTool().execute(style="folk", instrumental=False)
    assert not res.success and "Verbatim Prompts" in res.error
    assert PLAN not in _paths(sent) and GEN not in _paths(sent)


def test_ace15_not_installed_and_no_model_named_asks_for_lyrics(monkeypatch):
    from backend.utils.backend_http import BackendError
    refusal = BackendError("http", "400", status=400, body={"needs_install": "ace-step-1.5", "error": "not installed"})
    sent = _backend(monkeypatch, {VERBATIM: {"data": {"enabled": False}}, PLAN: refusal})
    res = GenerateMusicTool().execute(style="folk", instrumental=False)
    assert not res.success and "not installed" in res.error and "pass lyrics" in res.error
    assert GEN not in _paths(sent)
