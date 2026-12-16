"""The Cast LoRA strength is set per render from the image generator (#584).

The page sends ``lora_strength`` with a Cast render; the render uses it, the
image records it as ``lora_strength`` and a Regenerate sends it again. Without
it the Settings value for the LoRA's family applies, as before.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from backend.api.batch_image_generation_api import _apply_character_casting, _cast_lora_strength
from backend.api.media_recipe_api import image_regenerate_body
from backend.services import character_still_pipeline as csp
from backend.services.batch_image_generator import BatchImageGenerator, BatchPrompt
from backend.services.stills_pipeline import StillResult


# ── request ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [(None, None), ("", None), ("0.5", 0.5), (0.333, 0.33),
                                       (2, 1.5), (-1, 0.0)])
def test_the_request_value_is_read_and_clamped(raw, want):
    assert _cast_lora_strength(raw) == want


def test_a_value_that_is_no_number_is_refused():
    for raw in ("strong", float("nan")):
        with pytest.raises(ValueError):
            _cast_lora_strength(raw)


class _Subj:
    def __init__(self, sid, path):
        self.id, self.lora_path, self.name, self.trigger_word = sid, path, "Bat", "bat_tok"


def _cast(data):
    params: dict = {}
    with patch("backend.models.db") as db:
        db.session.get.side_effect = lambda _m, sid: _Subj(7, "/data/lora/bat.safetensors")
        _apply_character_casting(data, params)
    return params


def test_casting_keeps_the_strength_the_page_set():
    assert _cast({"subject_ids": [7], "lora_strength": 0.5})["lora_strength"] == 0.5


def test_without_a_strength_the_settings_value_applies():
    assert "lora_strength" not in _cast({"subject_ids": [7]})


def test_the_strength_reaches_the_prompt():
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen._generate_batch_id = lambda: "b1"
    gen._create_output_directory = lambda bid: "/tmp/b1"
    req = gen.create_batch_from_prompts(["a crown"], model="zimage-turbo", subject_ids=[7], lora_strength=0.5)
    assert req.prompts[0].lora_strength == 0.5


# ── render and record ────────────────────────────────────────────────────────

def _still(tmp_path, strength):
    out = tmp_path / "render.png"
    Image.new("RGB", (1024, 1024)).save(out)
    return StillResult(success=True, image_path=str(out), prompt_used="a crown", model_used="zimage+lora",
                       width=1024, height=1024, seed_used=3, steps=9,
                       metadata={"family": "zimage", "lora_strength": strength})


def _render_one(tmp_path, prompt, still):
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = None
    out_dir = tmp_path / "ImageBatch_t"
    (out_dir / "images").mkdir(parents=True)
    status = SimpleNamespace(generate_thumbnails=False, completed_images=0, total_images=1)
    with patch("backend.services.character_still_pipeline.render_character_still", return_value=still) as r:
        result = gen._generate_single_image("ImageBatch_t", prompt, out_dir, status)
    return r, result


def test_the_set_strength_is_used_and_recorded(tmp_path):
    prompt = BatchPrompt(id="prompt_1", prompt="a crown", subject_ids=[7], model="zimage-turbo", lora_strength=0.5)
    render, result = _render_one(tmp_path, prompt, _still(tmp_path, 0.5))
    assert render.call_args.kwargs["lora_strength"] == 0.5
    assert result.success and result.metadata["lora_strength"] == 0.5


def test_the_settings_strength_is_recorded_too(tmp_path):
    prompt = BatchPrompt(id="prompt_1", prompt="a crown", subject_ids=[7], model="zimage-turbo")
    render, result = _render_one(tmp_path, prompt, _still(tmp_path, 0.9))
    assert render.call_args.kwargs["lora_strength"] is None
    assert result.metadata["lora_strength"] == 0.9


# ── regenerate ───────────────────────────────────────────────────────────────

def test_regenerate_sends_the_strength_the_image_was_drawn_at():
    meta = {"original_prompt": "a crown", "seed_used": 3, "lora_strength": 0.5}
    rd = {"params": {"ui_config": {"params": {"model": "zimage-turbo"}, "castSubjectIds": [7]}}}
    assert image_regenerate_body(meta, rd, same_seed=True)["lora_strength"] == 0.5


def test_regenerate_without_a_cast_sends_no_strength():
    meta = {"original_prompt": "a crown", "seed_used": 3, "lora_strength": 0.5}
    rd = {"params": {"ui_config": {"params": {"model": "zimage-turbo"}, "castSubjectIds": []}}}
    assert "lora_strength" not in image_regenerate_body(meta, rd, same_seed=True)


# ── starting value ───────────────────────────────────────────────────────────

def _start(monkeypatch, paths, settings, family="zimage", key="zimage-turbo"):
    subjects = [SimpleNamespace(id=i, lora_path=p, training_settings_json={}) for i, p in enumerate(paths, 1)]
    monkeypatch.setattr(csp, "_subjects_from_ids", lambda ids: subjects)
    monkeypatch.setattr("backend.services.cast_lora_selection.select_cast_loras",
                        lambda s, m, **k: SimpleNamespace(legacy=True))
    monkeypatch.setattr("backend.services.media_model_registry.resolve_inference_for_loras",
                        lambda p: {"family": family, "offline_model_key": key, "comfy_model_tag": None})
    monkeypatch.setattr("backend.services.cast_lock._setting_float", lambda k: settings.get(k))
    return csp.cast_strength_start([s.id for s in subjects])


def test_the_slider_starts_at_the_settings_value(monkeypatch):
    got = _start(monkeypatch, ["/l/a.safetensors"], {"character_lora_strength_zimage": 1.3})
    assert got == {"strength": 1.3, "family": "zimage"}


def test_several_members_start_at_the_shared_out_value(monkeypatch):
    got = _start(monkeypatch, ["/l/a.safetensors", "/l/b.safetensors"], {})
    assert got == {"strength": 0.6, "family": "zimage"}


def test_no_lora_no_starting_value(monkeypatch):
    assert _start(monkeypatch, [None], {}) is None


# ── details ──────────────────────────────────────────────────────────────────

def test_the_details_show_the_strength(monkeypatch):
    from backend.services import media_recipe
    monkeypatch.setattr(media_recipe, "_image_batch", lambda bid: None)
    doc = SimpleNamespace(id=5, filename="crown.png", uploaded_at=None)
    rows = media_recipe._image_recipe(doc, {"original_prompt": "a crown", "lora_strength": 0.5})["rows"]
    assert {"key": "lora_strength", "value": 0.5} in rows
    rows = media_recipe._image_recipe(doc, {"original_prompt": "a crown"})["rows"]
    assert not any(r["key"] == "lora_strength" for r in rows)
