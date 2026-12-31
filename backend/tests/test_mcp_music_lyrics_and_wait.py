"""generate_music: lyrics from ACE-Step 1.5's planner when instrumental=false
comes without them (#698), wait_for_result for the finished song and a warning
when the lyrics outrun the length (#700). Backend calls are faked."""

import pytest

from backend.tools import audio_tools
from backend.tools.audio_tools import GenerateMusicTool, lyrics_fit, sung_lines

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


def test_wait_for_result_returns_the_finished_file(monkeypatch):
    monkeypatch.setattr(audio_tools.time, "sleep", lambda s: None)
    polls = iter([{"status": "running"},
                  {"status": "done", "result": {"path": "/app/data/x/Harbour.wav", "document_id": 77, "duration_s": 60.0}}])
    _backend(monkeypatch, {GEN: {"job_id": "abc123", "status": "queued"},
                           "/api/audio-foundry/jobs/abc123": lambda: next(polls)})
    res = GenerateMusicTool().execute(style="folk", lyrics="[verse]\nhi", wait_for_result=True)
    assert res.success and res.output["status"] == "complete"
    assert res.output["document_id"] == 77 and res.output["job_id"] == "abc123"
    assert res.metadata["audio_url"] == "/api/files/document/77/download"


def test_wait_for_result_reports_a_failed_song(monkeypatch):
    monkeypatch.setattr(audio_tools.time, "sleep", lambda s: None)
    _backend(monkeypatch, {GEN: {"job_id": "abc123"},
                           "/api/audio-foundry/jobs/abc123": {"status": "error", "error": "HIP out of memory"}})
    res = GenerateMusicTool().execute(style="folk", lyrics="hi", wait_for_result=True)
    assert not res.success and "HIP out of memory" in res.error


def test_wait_running_out_answers_with_the_job_id(monkeypatch):
    clock = iter(range(0, 100000, 400))
    monkeypatch.setattr(audio_tools.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(audio_tools.time, "sleep", lambda s: None)
    _backend(monkeypatch, {GEN: {"job_id": "abc123"}, "/api/audio-foundry/jobs/abc123": {"status": "running"}})
    res = GenerateMusicTool().execute(style="folk", lyrics="hi", wait_for_result=True)
    assert res.success and res.output["job_id"] == "abc123"
    assert "Still running" in res.output["next"]


def test_without_wait_it_answers_at_once(monkeypatch):
    sent = _backend(monkeypatch, {GEN: {"job_id": "abc123"}})
    res = GenerateMusicTool().execute(style="folk", lyrics="hi")
    assert res.output["job_id"] == "abc123" and "/api/audio-foundry/jobs/abc123" not in _paths(sent)


def test_the_mcp_call_stays_open_for_the_song():
    from backend.tests._mcp_sdk import use_mcp_sdk
    use_mcp_sdk()
    from backend.mcp.config import MCPConfig
    from backend.mcp.tools_adapter import WAIT_HEADROOM_SECONDS, _call_timeout
    timeout = _call_timeout(MCPConfig(), {"wait_for_result": True}, GenerateMusicTool())
    assert timeout >= audio_tools.MUSIC_MAX_WAIT_S + WAIT_HEADROOM_SECONDS


def test_the_mcp_call_stays_open_while_the_planner_writes_lyrics():
    from backend.tests._mcp_sdk import use_mcp_sdk
    use_mcp_sdk()
    from backend.mcp.config import MCPConfig
    from backend.mcp.tools_adapter import _call_timeout
    config, tool = MCPConfig(), GenerateMusicTool()
    assert _call_timeout(config, {"style": "folk", "instrumental": False}, tool) > audio_tools.MUSIC_PLAN_TIMEOUT_S
    for quick in ({"style": "folk"}, {"instrumental": True}, {"instrumental": False, "lyrics": "la la"}):
        assert _call_timeout(config, quick, tool) == config.timeout_seconds


def test_sung_lines_skip_tags_and_blanks():
    assert sung_lines("[verse]\none\n\ntwo\n[chorus]\nthree\n") == 3


def test_long_lyrics_warn_but_the_song_starts(monkeypatch):
    words = "\n".join(f"line {i}" for i in range(30))
    sent = _backend(monkeypatch, {GEN: {"job_id": "abc123"}})
    res = GenerateMusicTool().execute(style="folk", lyrics=words, seconds=60)
    assert res.success and GEN in _paths(sent)
    assert "30 sung lines" in res.output["warning"] and "started anyway" in res.output["warning"]


def test_lyrics_that_fit_give_no_warning():
    assert lyrics_fit("\n".join(["a"] * 15), 60) is None
    assert "would fit" in lyrics_fit("\n".join(["a"] * 30), 60)
    assert "120 s" in lyrics_fit("\n".join(["a"] * 30), 60)


def test_lyrics_the_planner_wrote_get_no_length_warning(monkeypatch):
    long_plan = {**ARRANGEMENT, "lyrics": "\n".join(f"line {i}" for i in range(30))}
    _backend(monkeypatch, {VERBATIM: {"data": {"enabled": False}},
                           PLAN: {"arrangement": long_plan}, GEN: {"job_id": "abc123"}})
    res = GenerateMusicTool().execute(style="harbour song", seconds=30, instrumental=False)
    assert res.success and "warning" not in res.output
