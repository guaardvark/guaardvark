"""A new music video's keyframe model is the first one installed on the machine."""

from types import SimpleNamespace

import pytest

from backend.services import music_video_service as mvs


@pytest.fixture
def machine(monkeypatch):
    """What is installed: Images-page catalog ids and video registry plans."""
    state = {"image": set(), "video": set()}
    images = SimpleNamespace(get_available_models=lambda: {
        mid: {"availability": "ready" if mid in state["image"] else "downloadable"}
        for mid in ("zimage-turbo", "sd-xl")
    })
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", lambda: images)
    monkeypatch.setattr("backend.services.video_model_registry.is_plan_installed",
                        lambda mid: mid in state["video"])
    return state


def test_nothing_installed_falls_back_to_the_catalog_default(machine):
    rows = mvs.keyframe_model_rows()
    assert [r["id"] for r in rows] == ["zimage-turbo", "flux-schnell", "flux-dev-lora", "sdxl", "sdxl-lora"]
    assert [r["installed"] for r in rows] == [False, False, False, None, None]
    assert mvs.default_keyframe_model(rows) == mvs.KEYFRAME_CATALOG_DEFAULT == "flux-schnell"


def test_zimage_wins_when_installed(machine):
    machine["image"].add("zimage-turbo")
    machine["video"].add("flux-schnell")
    assert mvs.default_keyframe_model() == "zimage-turbo"


def test_an_installed_model_wins_over_an_earlier_one_that_is_not(machine):
    machine["video"].add("flux-dev")
    assert mvs.default_keyframe_model() == "flux-dev-lora"


def test_an_unreadable_catalog_reads_as_unknown(machine, monkeypatch):
    def broken():
        raise RuntimeError("no catalog")
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", broken)
    machine["video"].add("flux-schnell")
    rows = mvs.keyframe_model_rows()
    assert rows[0] == {"id": "zimage-turbo", "installed": None}
    assert mvs.default_keyframe_model(rows) == "flux-schnell"
