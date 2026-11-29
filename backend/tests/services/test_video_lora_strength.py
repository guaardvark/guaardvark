"""A video LoRA picked by name renders at its own strength unless one is sent.

No ComfyUI or GPU: the generators are built with __new__ and the catalog is
stubbed in VIDEO_MODEL_REGISTRY."""
import queue
import threading

import pytest

from backend.services import video_model_registry as vmr
from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoRequest, _optional_strength
from backend.services.comfyui_video_generator import ComfyUIVideoGenerator, VideoGenerationRequest
from backend.services.user_video_models import DEFAULT_ADAPTER_STRENGTH


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setitem(vmr.VIDEO_MODEL_REGISTRY, "user-own", {
        "type": "lora", "applies_to": ["wan22-5b"], "strength": 0.45,
        "files": [{"src": "a.safetensors", "dst": "loras/own.safetensors"}],
    })
    monkeypatch.setitem(vmr.VIDEO_MODEL_REGISTRY, "user-plain", {
        "type": "lora", "applies_to": ["wan22-5b"],
        "files": [{"src": "b.safetensors", "dst": "loras/plain.safetensors"}],
    })
    monkeypatch.setattr(vmr, "is_model_installed", lambda mid: True)


def _strengths(**fields):
    gen = ComfyUIVideoGenerator.__new__(ComfyUIVideoGenerator)
    out, err = gen._resolve_adapters(VideoGenerationRequest(model="wan22-5b", **fields), "wan22-5b")
    assert err is None, err
    return [a["strength"] for a in out]


def test_no_strength_is_the_default():
    assert VideoGenerationRequest(model="wan22-5b").lora_strength is None
    assert BatchVideoRequest(batch_id="b", items=[], output_dir="o").lora_strength is None


def test_a_catalog_lora_by_name_renders_at_its_own_strength(catalog):
    assert _strengths(lora_name="own.safetensors") == [0.45]
    assert _strengths(lora_name="user-plain") == [DEFAULT_ADAPTER_STRENGTH]


def test_a_sent_strength_wins_even_when_it_is_one(catalog):
    assert _strengths(lora_name="user-own", lora_strength=1.0) == [1.0]
    assert _strengths(lora_name="user-own", lora_strength=0.3) == [0.3]


def test_a_file_that_is_not_in_the_catalog_is_still_left_out(catalog):
    assert _strengths(lora_name="someone_sdxl.safetensors") == []


def test_the_api_reads_a_missing_strength_as_none():
    from backend.api.batch_video_generation_api import _render_params

    assert _render_params({}, "wan22-5b")["lora_strength"] is None
    assert _render_params({"lora_strength": ""}, "wan22-5b")["lora_strength"] is None
    assert _render_params({"lora_strength": None}, "wan22-5b")["lora_strength"] is None
    assert _render_params({"lora_strength": "1"}, "wan22-5b")["lora_strength"] == 1.0


def test_saved_params_parse_the_same_way():
    assert _optional_strength(None) is None
    assert _optional_strength("") is None
    assert _optional_strength("0.5") == 0.5
    assert _optional_strength(1) == 1.0


@pytest.mark.parametrize("sent,expected", [({}, None), ({"lora_strength": 0.4}, 0.4), ({"lora_strength": 1.0}, 1.0)])
def test_the_batch_keeps_and_saves_what_was_sent(tmp_path, monkeypatch, sent, expected):
    gen = BatchVideoGenerator.__new__(BatchVideoGenerator)
    gen.base_output_dir = tmp_path
    gen.batch_lock = threading.Lock()
    gen.active_batches, gen.cancel_events, gen.queue_order = {}, {}, []
    gen.batch_queue = queue.Queue()
    monkeypatch.setattr(gen, "_save_metadata", lambda status: None, raising=False)
    status = gen.start_batch_from_prompts(prompts=["a cat"], model="wan22-5b", lora_name="user-own", **sent)
    request, _ = gen.batch_queue.get_nowait()
    assert request.lora_strength == expected
    assert status.retry_data["params"]["lora_strength"] == expected


def test_retry_data_records_each_adapter_at_the_strength_it_renders_at(catalog):
    from backend.services.batch_video_generator import _recorded_adapters

    assert _recorded_adapters([
        {"id": "user-own"},
        "user-plain",
        {"id": "user-own", "strength": 0.3},
        {"id": "user-plain", "scale": 0.2},
        {"id": "user-gone"},
        {"id": " "},
    ]) == [
        {"id": "user-own", "strength": 0.45},
        {"id": "user-plain", "strength": DEFAULT_ADAPTER_STRENGTH},
        {"id": "user-own", "strength": 0.3},
        {"id": "user-plain", "strength": 0.2},
        {"id": "user-gone"},
    ]
    assert _recorded_adapters(None) == []
