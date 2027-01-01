"""An Auto picture starts from the settings of the model that renders it.

On a machine that holds only Realistic Vision, every Auto path sent it Z-Image's
9 steps, guidance 0 and 1024x1024, and the picture came out malformed
(2026-12-31). A value somebody typed still wins. No model is loaded here: what
Auto picks for a prompt is patched where every path asks for it.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.services import stills_pipeline
from backend.services.stills_defaults import fit_auto_canvas, resolve_stills_defaults

RV = "realistic-vision"
OWN = (512, 512, 20, 7.5)          # the "sd" row of media_model_registry
ZIMAGE = (1024, 1024, 9, 0.0)


@pytest.fixture
def auto(monkeypatch):
    """Auto's pick: Realistic Vision, or what ``picks`` says for a prompt."""
    picks = {}
    monkeypatch.setattr(stills_pipeline, "auto_render_model", lambda prompt="": picks.get(prompt, RV))
    return picks


def _values(p):
    get = p.get if isinstance(p, dict) else lambda k: getattr(p, k)
    return tuple(get(k) for k in ("width", "height", "steps", "guidance"))


def test_defaults_are_those_of_the_model_that_renders(auto):
    assert _values(resolve_stills_defaults("auto", prompt="a teapot")) == OWN
    # Without a prompt nobody asked what renders here: the product's default family.
    assert _values(resolve_stills_defaults("auto")) == ZIMAGE


def test_nothing_changes_where_auto_renders_with_zimage(auto):
    auto["a teapot"] = "zimage-turbo"
    assert _values(resolve_stills_defaults("auto", prompt="a teapot")) == ZIMAGE
    typed = resolve_stills_defaults("auto", prompt="a teapot", width=1344, height=768, steps=6, guidance=0.0)
    assert _values(typed) == (1344, 768, 6, 0.0)


def test_when_auto_names_no_model_the_old_defaults_stay(auto):
    auto["a teapot"] = None
    assert _values(resolve_stills_defaults("auto", prompt="a teapot")) == ZIMAGE


def test_a_typed_value_wins(auto):
    typed = resolve_stills_defaults(
        "auto", prompt="a teapot", width=640, height=512, steps=9, steps_explicit=True, guidance=9.0)
    assert _values(typed) == (640, 512, 9, 9.0)


def test_values_saved_for_the_default_model_do_not_follow_to_another(auto):
    # A batch saved before, or a client that fills in Z-Image's numbers.
    assert _values(resolve_stills_defaults(
        "auto", prompt="a teapot", width=1024, height=1024, steps=9, guidance=0.0)) == OWN


def test_a_canvas_the_model_cannot_hold_keeps_its_shape_at_the_models_size():
    assert fit_auto_canvas(RV, 1024, 1024) == (512, 512)
    w, h = fit_auto_canvas(RV, 1344, 768)
    assert abs(w / h - 1344 / 768) < 0.08 and w * h <= 1.1 * 512 * 512
    assert fit_auto_canvas(RV, 768, 512) == (768, 512)
    assert fit_auto_canvas("zimage-turbo", 1536, 1024) == (1536, 1024)
    assert fit_auto_canvas(RV, None, None) == (None, None)


@pytest.mark.parametrize("body", [
    {},                                                                                     # CLI, MCP, API
    {"width": 1024, "height": 1024},                                                        # the chat tool's default size
    {"width": 512, "height": 512, "steps": 20, "guidance": 7.5, "sampling_model": RV},      # the page
])
def test_the_batch_request_gets_the_models_own_settings(auto, body):
    from backend.api.batch_image_generation_api import _parse_generation_params
    params, _ = _parse_generation_params({"model": "auto", **body})
    assert _values(params) == OWN and params["model"] == "auto"


def _generator():
    from backend.services.batch_image_generator import BatchImageGenerator
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.image_generator = None
    gen._generate_batch_id = lambda kind="image": "ImageBatch_auto"
    gen._create_output_directory = lambda batch_id: "/nonexistent"
    return gen


def test_each_row_of_a_batch_gets_the_settings_of_its_own_model(auto):
    auto["a red barn"] = "sd-xl"
    request = _generator().create_batch_from_prompts(
        ["a teapot", "a red barn"], model="auto", width=512, height=512, steps=20, guidance=7.5)
    assert [_values(p) for p in request.prompts] == [OWN, (1024, 1024, 25, 7.0)]
    assert [p.model for p in request.prompts] == ["auto", "auto"]


def test_a_csv_row_keeps_what_its_cells_say(auto):
    auto["a red barn"] = "sd-xl"
    rows = _generator()._parse_csv_prompts(
        "prompt,steps,model\na teapot,,\na red barn,30,\na red barn,,\na cup,,realistic-vision\n",
        form_model="auto", form_width=512, form_height=512, form_steps=20, form_guidance=7.5)
    assert [_values(p) for p in rows] == [OWN, (1024, 1024, 30, 7.0), (1024, 1024, 25, 7.0), OWN]


def test_the_chat_pipeline_prices_and_renders_with_the_models_own_settings(auto, monkeypatch):
    auto["a red barn"] = "sd-xl"
    asked = []

    def one(**kw):
        asked.append((kw["model"], kw["width"], kw["height"], kw["steps"], kw["guidance"]))
        return stills_pipeline.StillResult(success=True, steps=kw["steps"])

    monkeypatch.setattr(stills_pipeline, "_generate_one", one)
    results = stills_pipeline.run_stills_pipeline(
        ["a teapot", "a red barn"], model="auto", width=1024, height=1024, enhance="none", verbatim=True,
        replace_legacy_sd_markers=False)
    assert len(results) == 2
    # The model is named, so its own RAM figure is what admission is asked for.
    assert asked == [(RV, *OWN), ("sd-xl", 1024, 1024, 25, 7.0)]


def test_a_page_set_for_another_model_is_squared_size_included(auto, monkeypatch):
    from backend.api import batch_image_generation_api as api
    gen = SimpleNamespace(configured_default_for_auto=lambda: None,
                          _auto_select_model=lambda prompt, style="realistic": RV)
    params, _ = api._parse_generation_params({
        "model": "auto", "width": 1024, "height": 1024, "steps": 9, "guidance": 0.0,
        "sampling_model": "zimage-turbo"})
    api._fit_auto_sampling("zimage-turbo", params, gen)
    assert _values(params) == OWN
    assert "steps 9 → 20" in params["steps_notice"]


def test_the_scheduler_gives_each_prompt_its_own_models_settings(auto, monkeypatch):
    from backend.services import batch_image_generator as batch
    from backend.services.task_handlers.batch_image_handler import BatchImageHandler
    auto["a red barn"] = "sd-xl"
    started = []
    generator = SimpleNamespace(
        start_batch_generation=lambda request: started.append(request) or request.batch_id,
        get_batch_status=lambda _: SimpleNamespace(
            status="completed", completed_images=2, failed_images=0, results=[], error=None),
        image_generator=object(), refusal_before_start=lambda prompts: None,
        _prompt_offline_model=lambda prompt: "repo/x")
    monkeypatch.setattr(batch, "get_batch_image_generator", lambda: generator)
    BatchImageHandler().execute(
        SimpleNamespace(id=1),
        {"model": "auto", "prompts": ["a teapot", {"prompt": "a red barn"}, {"prompt": "a teapot", "guidance": 9.0}]},
        lambda *a: None)
    (request,) = started
    assert [_values(p) for p in request.prompts] == [OWN, (1024, 1024, 25, 7.0), (512, 512, 20, 9.0)]
