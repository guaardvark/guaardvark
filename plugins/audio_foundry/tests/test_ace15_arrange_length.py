"""Arrange leaves an unset song length to the planner (issue #459).

The page sent the length slider (60 s by default) with every Arrange, so the planner
got a locked 60 s while it wrote lyrics for a whole song, and the render stopped
before the outro. An untouched length now goes out unset and the planner's length
is used; a length the person set stays locked and is said in the planner's prompt.
No GPU, daemon or model here: the planner's answer is faked.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

_spec = importlib.util.spec_from_file_location("run_acestep15_under_test", PLUGIN_ROOT / "scripts" / "run_acestep15.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


# ---- the runner ------------------------------------------------------------------------

def test_a_set_length_is_said_in_the_planners_prompt():
    query = runner._with_length("A German children's lullaby.", {"duration": "60"}, instrumental=False)
    assert query.startswith("A German children's lullaby. The whole song is 60 seconds long")
    assert "as can be sung in 60 seconds" in query


def test_no_length_or_an_instrumental_leaves_the_prompt_alone():
    assert runner._with_length("lofi beat", {}, instrumental=False) == "lofi beat"
    assert runner._with_length("lofi beat", {"duration": "60"}, instrumental=True) == "lofi beat"


def test_the_planners_length_is_used_when_none_was_set():
    arrangement = runner._arrangement_from_metadata({"caption": "x", "duration": "95"}, {"query": "x"})
    assert arrangement["duration_s"] == 95.0
    assert runner._arrangement_from_metadata({"caption": "x", "duration": "nonsense"}, {})["duration_s"] == 60.0
    assert runner._arrangement_from_metadata({"caption": "x", "duration": "95"}, {"duration_s": 60})["duration_s"] == 60.0


# ---- the backend facade ----------------------------------------------------------------

@pytest.fixture
def backend(tmp_path, monkeypatch):
    from backends import music_gen_acestep15 as m

    b = m.ACEStep15Backend(output_root=tmp_path, max_duration_s=240.0)
    monkeypatch.setattr(type(b), "is_loaded", property(lambda self: True))
    sent = []

    def fake_send(message, timeout_s=None):
        sent.append(message["params"])
        return {"ok": True, "arrangement": {"caption": "A lullaby.", "lyrics": "[Verse]\nla", "duration_s": 380.0}}

    monkeypatch.setattr(b, "_send", fake_send)
    b.sent = sent
    return b


def test_an_unset_length_reaches_the_planner_unset_and_its_length_is_kept(backend):
    arrangement = backend.plan(style_prompt="a German children's lullaby")
    assert backend.sent[-1]["duration_s"] is None
    assert arrangement["duration_s"] == 240.0  # the planner's 380 s, held to the model's limit


def test_a_set_length_stays_locked(backend):
    arrangement = backend.plan(style_prompt="a German children's lullaby", duration_s=60)
    assert backend.sent[-1]["duration_s"] == 60.0
    assert arrangement["duration_s"] == 60.0


# ---- the plugin endpoint ---------------------------------------------------------------

def test_the_endpoint_drops_the_models_default_length_only_when_none_was_sent(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import service.app as app_module

    seen = []
    monkeypatch.setattr(app_module._dispatcher, "plan", lambda intent, **params: seen.append(params) or {"caption": "x"})
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8206")
    assert client.post("/plan/music", json={"style_prompt": "lullaby"}).status_code == 200
    assert "duration_s" not in seen[-1]
    assert client.post("/plan/music", json={"style_prompt": "lullaby", "duration_s": 60}).status_code == 200
    assert seen[-1]["duration_s"] == 60.0
