"""A new music video's keyframe model is the first one installed on the machine."""

from types import SimpleNamespace

import pytest

from backend.services import music_video_service as mvs
# The real checks, named before the suite's conftest stubs them for other tests.
from backend.services.music_video_service import keyframe_install_problem, melt_problem


@pytest.fixture
def machine(monkeypatch):
    """What is installed: Images-page catalog ids and video registry plans."""
    state = {"image": set(), "video": set(), "sdxl": False}
    images = SimpleNamespace(get_available_models=lambda: {
        mid: {"availability": "ready" if mid in state["image"] else "downloadable"}
        for mid in ("moss-image", "zimage-turbo", "sd-xl")
    })
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", lambda: images)
    monkeypatch.setattr("backend.services.video_model_registry.is_plan_installed",
                        lambda mid: mid in state["video"])
    monkeypatch.setattr(
        "backend.services.comfyui_image_generator.sdxl_lora_graph_problem",
        lambda key: None if state["sdxl"] else "SDXL Base is not installed.")
    return state


def test_nothing_installed_falls_back_to_the_catalog_default(machine):
    rows = mvs.keyframe_model_rows()
    assert [r["id"] for r in rows] == [
        "moss-image", "zimage-turbo", "flux-schnell", "flux-dev-lora", "sdxl", "sdxl-lora"]
    assert [r["installed"] for r in rows] == [False, False, False, False, False, False]
    assert mvs.default_keyframe_model(rows) == mvs.KEYFRAME_CATALOG_DEFAULT == "flux-schnell"


def test_moss_wins_when_installed(machine):
    machine["image"].update({"moss-image", "zimage-turbo"})
    machine["video"].add("flux-schnell")
    assert mvs.default_keyframe_model() == "moss-image"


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
    assert [(r["id"], r["installed"]) for r in rows[:2]] == [("moss-image", None), ("zimage-turbo", None)]
    assert mvs.default_keyframe_model(rows) == "flux-schnell"


def test_only_moss_renders_as_an_images_page_still():
    assert mvs.stills_keyframe_model("moss-image") == "moss-image"
    assert mvs.stills_keyframe_model(" MOSS-Image ") == "moss-image"
    for other in ("zimage-turbo", "flux-schnell", "flux-dev-lora", "sdxl", "sdxl-lora", "from-lora", "", None):
        assert mvs.stills_keyframe_model(other) is None


def test_sdxl_reads_as_installed_when_its_graph_can_render(machine):
    machine["sdxl"] = True
    rows = {r["id"]: r for r in mvs.keyframe_model_rows()}
    assert rows["sdxl"]["installed"] is True and rows["sdxl-lora"]["installed"] is True
    assert mvs.default_keyframe_model() == "sdxl"


def test_each_row_says_how_the_page_installs_it(machine):
    rows = {r["id"]: r for r in mvs.keyframe_model_rows()}
    assert rows["moss-image"]["install"] == {"kind": "image", "body": {"model_path": "moss-image"}}
    assert rows["zimage-turbo"]["install"] == {"kind": "image", "body": {"model_path": "zimage-turbo"}}
    assert rows["flux-schnell"]["install"] == {"kind": "video", "body": {"model_id": "flux-schnell"}}
    assert rows["flux-dev-lora"]["install"] == {"kind": "video", "body": {"model_id": "flux-dev"}}
    assert rows["sdxl"]["install"] == rows["sdxl-lora"]["install"] == {
        "kind": "image", "body": {"model_path": "sd-xl"}}
    assert rows["flux-schnell"]["name"] == "FLUX.1 Schnell"


def test_install_targets_are_ids_the_downloaders_know():
    """The ids the page posts must be ones the two install routes accept."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    source = (mvs.Path(mvs.__file__).parent / "offline_image_generator.py").read_text()
    for entry in mvs.KEYFRAME_MODELS:
        install = mvs._keyframe_install(entry)
        if install["kind"] == "video":
            assert install["body"]["model_id"] in VIDEO_MODEL_REGISTRY
        else:
            assert f'"{install["body"]["model_path"]}":' in source


def test_an_uninstalled_keyframe_model_is_refused_with_the_way_to_get_it(machine):
    machine["image"].add("zimage-turbo")
    problem = keyframe_install_problem({"keyframe_model": "flux-schnell"})
    assert problem["keyframe_model"] == "flux-schnell"
    assert problem["install"] == {"kind": "video", "body": {"model_id": "flux-schnell"}}
    assert problem["error"] == (
        "The keyframe model FLUX.1 Schnell is not installed, so no keyframe can be drawn. "
        "Pick it under Keyframe model on the Music Video page to install it (or Install it in "
        "Manage Video Models), or use an installed keyframe model: Z-Image Turbo.")


def test_with_nothing_installed_the_refusal_offers_no_other_model(machine):
    problem = keyframe_install_problem({"keyframe_model": "SDXL"})
    assert problem["install"]["kind"] == "image"
    assert problem["error"].endswith("(or Install it in Manage Image Models).")


def test_an_installed_or_unreadable_keyframe_model_is_let_through(machine, monkeypatch):
    machine["video"].add("flux-schnell")
    assert keyframe_install_problem({"keyframe_model": "flux-schnell"}) is None
    assert keyframe_install_problem({"keyframe_model": "from-lora"}) is None
    assert keyframe_install_problem({}) is None

    def broken():
        raise RuntimeError("no catalog")
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", broken)
    assert keyframe_install_problem({"keyframe_model": "moss-image"}) is None


def test_flux_files_of_the_person_s_own_are_not_refused(machine, monkeypatch):
    """The FLUX graphs load the files GUAARDVARK_FLUX_* or the video's own
    flux_* settings name; the install plan only knows the catalog's names."""
    for name in (*mvs._FLUX_FILE_ENV["flux-schnell"], *mvs._FLUX_FILE_ENV["flux-dev"]):
        monkeypatch.delenv(name, raising=False)
    assert keyframe_install_problem({"keyframe_model": "flux-schnell"})
    assert keyframe_install_problem({"keyframe_model": "flux-schnell", "flux_unet": "mine.gguf"}) is None
    assert keyframe_install_problem({"keyframe_model": "sdxl", "flux_unet": "mine.gguf"})

    monkeypatch.setenv("GUAARDVARK_FLUX_UNET", "mine.gguf")
    rows = {r["id"]: r["installed"] for r in mvs.keyframe_model_rows()}
    assert rows["flux-schnell"] is None and rows["flux-dev-lora"] is False
    assert keyframe_install_problem({"keyframe_model": "flux-schnell"}) is None
    assert keyframe_install_problem({"keyframe_model": "flux-dev-lora"})
    # Unknown is never picked for a new video.
    assert mvs.default_keyframe_model() == mvs.KEYFRAME_CATALOG_DEFAULT
    machine["image"].add("zimage-turbo")
    assert mvs.default_keyframe_model() == "zimage-turbo"


def test_photos_and_a_cast_s_own_model_are_not_checked(machine):
    assert keyframe_install_problem({"keyframe_model": "flux-schnell", "source_photos": ["a.jpg"]}) is None
    cast = {"use_lora_consistency": True, "subject_ids": [3]}
    # The worker replaces the model with the cast LoRA's own family, except FLUX-dev.
    assert keyframe_install_problem({**cast, "keyframe_model": "flux-schnell"}) is None
    assert keyframe_install_problem({**cast, "keyframe_model": "flux-dev-lora"})["keyframe_model"] == "flux-dev-lora"
    # Consistency asked for with no cast or LoRA to reach: the picked model renders.
    assert keyframe_install_problem({"use_lora_consistency": True, "keyframe_model": "flux-schnell"}) is not None


def test_a_new_video_is_refused_on_a_keyframe_model_that_is_not_installed(machine, monkeypatch):
    monkeypatch.setattr(mvs, "keyframe_install_problem", keyframe_install_problem)
    with pytest.raises(ValueError, match="FLUX.1 Schnell is not installed"):
        mvs.MusicVideoService(None).create(
            name="x", song_document_id=1, song_path="/s.wav", style_prompt="x", project_id=None,
            settings={"keyframe_model": "flux-schnell"})


def test_a_video_saved_without_a_model_keeps_schnell_only_while_it_is_installed(machine):
    assert mvs.stored_keyframe_model({"keyframe_model": "sdxl"}) == "sdxl"
    machine["image"].add("zimage-turbo")
    assert mvs.stored_keyframe_model({}) == "zimage-turbo"
    machine["video"].add("flux-schnell")
    assert mvs.stored_keyframe_model({}) == "flux-schnell"


# ── melt ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def melt(monkeypatch, tmp_path):
    """Where melt is: what the plugin's /status says (None: the plugin is
    stopped), and whether the machine search finds it."""
    state = {"status": None, "on_machine": False}

    def get(url, timeout=None):
        if state["status"] is None:
            raise ConnectionError("refused")
        return SimpleNamespace(json=lambda: {"prereqs": {"melt": {"found": state["status"]}}})

    import requests
    monkeypatch.setattr(requests, "get", get)
    registry = SimpleNamespace(get_plugin=lambda pid: SimpleNamespace(
        config=SimpleNamespace(service_url="http://127.0.0.1:8207"), port=8207))
    monkeypatch.setattr("backend.services.plugin_bridge._registry_and_user_prefs", lambda: (registry, {}))
    monkeypatch.setattr("backend.services.varkvid.render.resolve_melt",
                        lambda: "/usr/bin/melt" if state["on_machine"] else None)
    # The plugin's config.yaml names the snap path, which this machine may have.
    monkeypatch.setattr(mvs.os, "access", lambda path, mode: False)
    return state


def test_melt_the_plugin_found_is_enough(melt):
    melt["status"] = True
    assert melt_problem() is None


def test_a_stopped_plugin_is_answered_by_the_machine(melt):
    melt["on_machine"] = True
    assert melt_problem() is None


def test_melt_installed_after_the_plugin_started_is_found(melt):
    # The plugin resolves melt once at start; its render looks again, and so does this.
    melt["status"] = False
    melt["on_machine"] = True
    assert melt_problem() is None


def test_no_melt_anywhere_says_what_to_install(melt):
    for status in (None, False):
        melt["status"] = status
        problem = melt_problem()
        assert problem.startswith("The finished music video is assembled with melt, which is not installed")
        assert "sudo apt-get install -y melt" in problem and "brew install mlt" in problem
