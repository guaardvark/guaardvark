"""A clip the Art Director could not watch is said to be unwatched, and is not kept as a reading."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from service import art_director, jobs_pipeline
from service.crew_interface import ClipAnalysis, LocalArtDirector
from service.jobs_pipeline import BinClip, PlanRequest


def _ollama(monkeypatch, models: dict[str, tuple[int, list[str]]], down: bool = False):
    """Stand in for Ollama's model list: {name: (size, capabilities)}."""
    request = httpx.Request("GET", "http://ollama.test")

    def get(url, **_kw):
        if down:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"models": [{"name": n, "size": s} for n, (s, _c) in models.items()]}, request=request)

    def post(url, json=None, **_kw):
        return httpx.Response(200, json={"capabilities": models[json["model"]][1]}, request=request)

    monkeypatch.setattr(art_director.httpx, "get", get)
    monkeypatch.setattr(art_director.httpx, "post", post)


def test_the_preferred_model_is_used_when_installed(monkeypatch):
    _ollama(monkeypatch, {"gemma4:e4b": (9, ["vision"]), "tiny:1b": (1, ["vision"])})
    assert art_director.resolve_vision_model("http://ollama.test", "gemma4:e4b") == ("gemma4:e4b", "")


def test_without_the_preferred_model_its_family_wins_then_the_smallest(monkeypatch):
    _ollama(monkeypatch, {
        "words:7b": (1, ["completion"]),
        "other:2b": (2, ["completion", "vision"]),
        "gemma4:12b": (8, ["completion", "vision"]),
        "gemma4:e2b": (4, ["completion", "vision"]),
    })
    assert art_director.resolve_vision_model("http://ollama.test", "gemma4:e4b") == ("gemma4:e2b", "")
    _ollama(monkeypatch, {"big:27b": (17, ["vision"]), "small:2b": (2, ["vision"])})
    assert art_director.resolve_vision_model("http://ollama.test", "gemma4:e4b") == ("small:2b", "")


def test_no_model_that_sees_and_no_ollama_each_say_why(monkeypatch):
    _ollama(monkeypatch, {"words:7b": (1, ["completion"])})
    model, why = art_director.resolve_vision_model("http://ollama.test")
    assert model is None and "can read pictures" in why
    _ollama(monkeypatch, {}, down=True)
    model, why = art_director.resolve_vision_model("http://ollama.test")
    assert model is None and "did not answer" in why


def test_a_clip_with_no_frames_is_not_watched():
    out = art_director.analyze_frames([], available_filter_slugs=[])
    assert out["problem"] and out["subject"] == "abstract"


def test_an_unwatched_clip_says_so_and_a_watched_one_does_not(monkeypatch):
    _ollama(monkeypatch, {"words:7b": (1, ["completion"])})
    analysis = LocalArtDirector(ollama_url="http://ollama.test").analyze_clip(frames=[], clip_id="c0", source_path="/x/c0.mp4")
    assert analysis.to_dict()["watched"] is False and "can read pictures" in analysis.problem
    assert ClipAnalysis(clip_id="c1").to_dict()["watched"] is True


class _Crew:
    def __init__(self, problem: str):
        self.problem = problem
        self.asked = 0

    def analyze_clip(self, frames, clip_id, source_path, recipe=None):
        self.asked += 1
        return ClipAnalysis(clip_id=clip_id, source_path=source_path, problem=self.problem)


@pytest.fixture
def one_clip(tmp_path: Path, monkeypatch):
    clip = tmp_path / "stored_name.mp4"
    clip.write_bytes(b"not a real video")
    monkeypatch.setattr(jobs_pipeline, "sample_frames", lambda *_a, **_k: [])
    return PlanRequest(bin_clips=[BinClip(clip_id="c0", source_path=str(clip), name="Shown name.mp4")], song_path="")


def test_an_unwatched_clip_is_not_cached_and_is_named_in_a_warning(tmp_path: Path, one_clip):
    cache = tmp_path / "cache"
    crew = _Crew("the model x is not installed in Ollama")
    for _ in range(2):
        analyses = jobs_pipeline._vision_analyze_all_clips(req=one_clip, crew=crew, cache_dir=cache, progress_cb=None)
    assert crew.asked == 2, "nothing was cached, so the clip is watched again"
    warnings = jobs_pipeline._not_watched_warnings(one_clip.bin_clips, analyses)
    assert warnings == ["The Art Director did not watch Shown name.mp4: the model x is not installed in Ollama. It is placed without a reading."]


def test_a_watched_clip_is_cached_and_an_old_neutral_file_is_not_trusted(tmp_path: Path, one_clip):
    cache = tmp_path / "cache"
    crew = _Crew("")
    for _ in range(2):
        analyses = jobs_pipeline._vision_analyze_all_clips(req=one_clip, crew=crew, cache_dir=cache, progress_cb=None)
    assert crew.asked == 1 and analyses[0].cached
    assert jobs_pipeline._not_watched_warnings(one_clip.bin_clips, analyses) == []

    stored = jobs_pipeline.cache_path_for(one_clip.bin_clips[0].source_path, cache)
    old = {key: value for key, value in json.loads(stored.read_text()).items() if key not in ("watched", "problem")}
    stored.write_text(json.dumps(old))
    jobs_pipeline._vision_analyze_all_clips(req=one_clip, crew=crew, cache_dir=cache, progress_cb=None)
    assert crew.asked == 2


def test_kept_ranges_are_cut_down_to_the_part_kept_by_hand():
    within = jobs_pipeline.within
    assert within([(0.0, 5.0)], 1.0, 3.0) == [(1.0, 3.0)]
    assert within([(0.0, 1.5), (2.0, 5.0)], 1.0, None) == [(1.0, 1.5), (2.0, 5.0)]
    # The scan kept nothing inside the part: the part itself is used.
    assert within([(0.0, 1.0)], 2.0, 4.0) == [(2.0, 4.0)]
    assert within([(0.0, 5.0)], 5.0, None) == [(5.0, 5.0)]
