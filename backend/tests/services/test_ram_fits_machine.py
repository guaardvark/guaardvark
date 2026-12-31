"""Image jobs against the RAM this machine has (#445, #446).

A job whose RAM need plus the admission floor is more than all the RAM the
system sees can never be admitted, so it is refused at once with a RAM reason
(not after a 10-minute VRAM wait), and the same answer decides the model cards'
warning, the first-install suggestion and Auto's pick. Under WSL the advice is
the .wslconfig memory= line. The render-time RAM stop scales with total RAM the
way the admission floor does.

Nothing here loads a pipeline or touches a GPU; total RAM is passed in or
patched on system_load_gate.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from backend.services import gpu_resource_policy as grp
from backend.services import system_load_gate as slg
from backend.services.job_operation_gate import (
    GpuCapacityError,
    SystemLoadBusyError,
    SystemRamCapacityError,
    classify_render_exception,
)
from backend.services.job_types import JobKind, RenderErrorKind


@pytest.fixture(autouse=True)
def _not_wsl(monkeypatch):
    monkeypatch.setattr(slg, "running_under_wsl", lambda: False)
    monkeypatch.delenv("GUAARDVARK_RAM_HARD_MIN_GB", raising=False)
    monkeypatch.delenv("GUAARDVARK_MIN_FREE_RAM_GB", raising=False)


# --- the shared answer -------------------------------------------------------

def test_a_need_fits_when_it_and_the_floor_are_within_total_ram():
    # The reported WSL default: 15 GB seen, floor 1.5 GB.
    assert slg.ram_fits_machine(21.0, 15.0) is False      # Z-Image
    assert slg.ram_fits_machine(6.0, 15.0) is True        # Realistic Vision
    assert slg.ram_fits_machine(10.0, 15.0) is True       # SDXL
    # memory=24GB: 21 + 2.4 = 23.4 fits; one GB less does not.
    assert slg.ram_fits_machine(21.0, 24.0) is True
    assert slg.ram_fits_machine(21.0, 23.0) is False
    assert slg.ram_fits_machine(21.0, 64.0) is True
    assert slg.ram_fits_machine(None, 15.0) is None


def test_a_model_is_offered_only_where_it_starts_beside_the_app():
    # What Ubuntu gets by default on a 16 GB PC: the smallest picture model passed the
    # check against all the RAM, and admission then refused it at 5.4 GB free (2026-12-30).
    assert slg.ram_fits_machine(6.0, 7.75) is True
    assert slg.ram_fits_beside_app(6.0, 7.75) is False
    assert slg.ram_fits_beside_app(6.0, 7.75, available_gb=5.4) is False
    # RAM that is really free now decides over the estimate.
    assert slg.ram_fits_beside_app(6.0, 7.75, available_gb=7.0) is True
    # A job too big for all the RAM is not rescued by any reading.
    assert slg.ram_fits_beside_app(21.0, 15.0, available_gb=40.0) is False
    assert slg.ram_fits_beside_app(None, 15.0) is None


@pytest.mark.parametrize("total", [30.8, 31.0, 46.8, 59.2, 62.0, 125.5])
def test_bigger_machines_keep_their_recommended_model(total):
    # 30.8 GB is the least a 32 GB machine reports. Z-Image is what they are offered.
    assert slg.ram_fits_beside_app(21.0, total) is True


def test_the_size_advised_for_wslconfig_is_one_the_job_starts_under():
    for need in (6.0, 10.0, 16.0, 21.0, 27.0):
        size = slg.wsl_memory_for_gb(need)
        assert slg.ram_fits_beside_app(need, size * slg.WSL_SEEN_SHARE) is True
        assert slg.ram_fits_beside_app(need, (size - 1) * slg.WSL_SEEN_SHARE) is False
    assert slg.wsl_memory_for_gb(6.0) == 11


def test_unreadable_ram_never_refuses(monkeypatch):
    monkeypatch.setattr(slg, "total_ram_gb", lambda: None)
    assert slg.ram_fits_machine(500.0) is None
    assert slg.ram_capacity_refusal(500.0) is None


def test_the_refusal_names_system_ram_and_the_numbers():
    text = slg.ram_capacity_refusal(21.0, 15.0)
    assert "21.0 GB of system RAM (not VRAM)" in text
    assert "1.5 GB floor" in text
    assert "15.0 GB in all" in text
    assert "waiting will not help" in text
    assert "add system RAM" in text
    assert slg.ram_capacity_refusal(6.0, 15.0) is None


def test_under_wsl_the_advice_is_the_wslconfig_memory_line(monkeypatch):
    monkeypatch.setattr(slg, "running_under_wsl", lambda: True)
    text = slg.ram_capacity_refusal(21.0, 15.0)
    assert "15.0 GB in all" in text and "give Ubuntu more RAM" in text
    assert f"memory={slg.wsl_memory_for_gb(21.0)}GB" in text
    assert "memory=" in text and "[wsl2]" in text and ".wslconfig" in text
    assert "wsl --shutdown" in text
    # The transient refusal carries the same advice.
    monkeypatch.setattr(slg, "total_ram_gb", lambda: 15.0)
    assert "memory=" in slg.ram_advice()


def test_the_admission_floor_is_unchanged():
    assert slg.effective_ram_hard_min_gb(15.0) == pytest.approx(1.5)
    assert slg.effective_ram_hard_min_gb(32.0) == pytest.approx(3.2)
    assert slg.effective_ram_hard_min_gb(128.0) == pytest.approx(6.0)


# --- the render-time stop ----------------------------------------------------

@pytest.mark.parametrize("total, stop", [
    (15.0, 2.25),
    (32.0, 4.8),
    (59.2, 8.0),       # the 60 GB box both figures were set on, as psutil reads it
    (128.0, 8.0),      # big boxes keep 8 GB
    (256.0, 0.06 * 256),
])
def test_render_stop_scales_like_the_admission_floor(total, stop):
    assert slg.render_ram_stop_gb(total) == pytest.approx(stop)


def test_render_stop_stays_above_the_admission_floor():
    for total in (8.0, 15.0, 24.0, 32.0, 48.0, 64.0):
        assert slg.render_ram_stop_gb(total) > slg.effective_ram_hard_min_gb(total)


def test_render_stop_override(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_MIN_FREE_RAM_GB", "5")
    assert slg.render_ram_stop_gb(128.0) == 5.0


def test_the_watchdog_uses_the_scaled_stop(monkeypatch):
    from backend.services import offline_image_generator as offline
    psutil = pytest.importorskip("psutil")
    gb = 1024 ** 3
    monkeypatch.setattr(psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=15 * gb, available=3 * gb))
    gen = offline.OfflineImageGenerator.__new__(offline.OfflineImageGenerator)
    cb = gen._ram_watchdog_callback()
    # 3 GB free on a 15 GB machine is above its 2.25 GB stop: the render goes on.
    assert cb(None, 0, None, {"k": 1}) == {"k": 1}
    monkeypatch.setattr(psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=15 * gb, available=1.5 * gb))
    with pytest.raises(offline.RamWatchdogAbort, match=r"floor 2\.2GB"):
        cb(None, 3, None, {})


# --- admission ---------------------------------------------------------------

def test_a_job_that_can_never_fit_is_refused_before_the_claim(monkeypatch):
    monkeypatch.setattr(slg, "total_ram_gb", lambda: 15.0)
    claimed = []
    from backend.services import job_arbiter
    monkeypatch.setattr(job_arbiter, "gpu_admission", lambda *a, **k: claimed.append("arbiter"))
    monkeypatch.setattr(grp, "reclaim_gpu", lambda *a, **k: claimed.append("reclaim"))
    from backend.services.job_operation_gate import get_gate

    with pytest.raises(SystemRamCapacityError) as caught:
        with grp.gpu_session(JobKind.VIDEO_RENDER, "ImageBatch_ram", vram_estimate_mb=11000,
                             ram_estimate_gb=21.0, require_fit=True, evict_ollama=True):
            pass  # pragma: no cover

    err = caught.value
    # Terminal for every retry loop, and still read as a system-load refusal.
    assert isinstance(err, GpuCapacityError) and isinstance(err, SystemLoadBusyError)
    assert str(err).startswith("Not enough system RAM — this job needs 21.0 GB")
    assert classify_render_exception(err) is RenderErrorKind.RAM_TOO_SMALL
    assert claimed == []
    assert get_gate().snapshot()["gpu_busy"] is False


def test_a_job_that_fits_is_not_refused_by_the_capacity_check(monkeypatch):
    monkeypatch.setattr(slg, "total_ram_gb", lambda: 15.0)
    grp._raise_if_ram_can_never_fit(6.0)  # must not raise


def _refused_admission(monkeypatch, *, total, free):
    monkeypatch.setattr(slg, "total_ram_gb", lambda: total)
    monkeypatch.setattr(slg, "available_ram_gb", lambda: free)
    gate = slg.GlobalLoadGate()
    monkeypatch.setattr(gate, "read", lambda: slg.LoadReading(free, 0.0, 0.0, None))
    monkeypatch.setattr(slg, "get_load_gate", lambda: gate)
    with pytest.raises(SystemLoadBusyError) as caught:
        grp._load_admit_or_busy("stills:test", ram_gb=6.0)
    return caught.value


def test_a_ram_refusal_that_waiting_cannot_change_is_final_and_says_so(monkeypatch):
    err = _refused_admission(monkeypatch, total=7.75, free=5.4)
    assert isinstance(err, SystemRamCapacityError)
    text = str(err)
    assert "6.0 GB of free system RAM (not VRAM)" in text and "5.4 GB of them are free" in text
    assert "waiting will not help" in text and "add system RAM" in text


def test_a_ram_refusal_on_a_machine_that_can_hold_the_job_stays_a_wait(monkeypatch):
    err = _refused_admission(monkeypatch, total=15.0, free=5.4)
    assert not isinstance(err, SystemRamCapacityError)
    assert err.detail.startswith("system RAM too low")


# --- the image batch's final text --------------------------------------------

def _batch(monkeypatch, tmp_path, refusal):
    from backend.services.batch_image_generator import (
        BatchGenerationStatus, BatchImageGenerator, BatchImageRequest, BatchPrompt,
    )
    monkeypatch.setattr(grp, "vram_probe_snapshot", lambda **_kw: {"free_mb": 10807})
    monkeypatch.setattr(grp, "compositor_vram_reserve_mb", lambda: 0)

    @contextmanager
    def refusing_session(*_a, **_kw):
        raise refusal
        yield  # pragma: no cover

    monkeypatch.setattr(grp, "gpu_session", refusing_session)
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = None
    gen.image_generator = SimpleNamespace(_device="cuda")
    gen.cancel_events = {}
    gen._kept_model_for_batch = lambda _req: None
    gen._batch_resource_estimates = lambda _req, _reuse: (11000, 21.0)
    gen._save_batch_metadata = lambda *_a, **_kw: None
    request = BatchImageRequest(
        batch_id="ImageBatch_ram",
        prompts=[BatchPrompt(id="p1", prompt="a lighthouse at dusk")],
        output_dir=str(tmp_path),
        save_metadata=False,
    )
    status = BatchGenerationStatus(batch_id="ImageBatch_ram", status="running",
                                   total_images=1, completed_images=0, failed_images=0)
    gen._run_batch_job(request, status, tmp_path)
    return status


def test_a_batch_that_can_never_fit_fails_at_once_naming_ram(monkeypatch, tmp_path):
    status = _batch(monkeypatch, tmp_path, SystemRamCapacityError(slg.ram_capacity_refusal(21.0, 15.0)))
    assert status.status == "error"
    assert status.error.startswith("Not enough system RAM — this job needs 21.0 GB")
    assert "VRAM after waiting" not in status.error
    assert status.error_kind == "ram_too_small"


def test_a_ram_wait_that_runs_out_names_ram_not_vram(monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_IMAGE_VRAM_WAIT_S", "0")
    detail = "system RAM too low (not VRAM): 8.3 GB available (reserved 0.0 GB), need 6.0 GB + 1.5 GB floor."
    status = _batch(monkeypatch, tmp_path, SystemLoadBusyError(detail))
    assert status.status == "error"
    assert status.error == f"The system did not free up after waiting 0s: {detail}"


# --- Auto among installed models ---------------------------------------------

def _gen(monkeypatch, *, downloaded, total_ram):
    from backend.services import media_model_registry as mmr
    from backend.services import offline_image_generator as offline
    gen = offline.OfflineImageGenerator.__new__(offline.OfflineImageGenerator)
    gen.available_models = {
        "zimage-turbo": "Tongyi-MAI/Z-Image-Turbo",
        "comfyui": "comfy:comfyui",
        "krea2-turbo": "krea/Krea-2-Turbo",
        "sd-xl": "stabilityai/stable-diffusion-xl-base-1.0",
        "realistic-vision": "SG161222/Realistic_Vision_V5.1_noVAE",
    }
    gen.comfy_only_models = {"comfyui"}
    gen.user_entries, gen.user_files, gen.family_overrides = {}, {}, {}
    gen._device = "cuda"
    on_disk = {gen.available_models[k] for k in downloaded}
    monkeypatch.setattr(gen, "_is_model_downloaded", lambda model_id: model_id in on_disk)
    monkeypatch.setattr(gen, "_cuda_total_vram_gb", lambda: 12.0)
    monkeypatch.setattr(gen, "detect_content_type", lambda prompt: {})
    monkeypatch.setattr(mmr, "configured_stills_default", lambda: None)
    monkeypatch.setattr(slg, "total_ram_gb", lambda: total_ram)
    monkeypatch.setattr(slg, "available_ram_gb", lambda: None)
    return gen


def test_auto_skips_an_installed_model_this_machine_cannot_hold(monkeypatch):
    gen = _gen(monkeypatch, downloaded={"zimage-turbo", "realistic-vision"}, total_ram=15.0)
    assert gen.model_ram_need_gb("zimage-turbo") == pytest.approx(21.0)
    assert gen.model_fits_ram("zimage-turbo", 15.0) is False
    assert gen._auto_select_model("a portrait of a woman") == "realistic-vision"


def test_auto_is_unchanged_where_the_ram_is_there(monkeypatch):
    gen = _gen(monkeypatch, downloaded={"zimage-turbo", "realistic-vision"}, total_ram=64.0)
    assert gen._auto_select_model("a portrait of a woman") == "zimage-turbo"


def test_auto_skips_an_installed_model_that_needs_a_missing_card(monkeypatch):
    from backend.services import gpu_resource_coordinator as coord
    monkeypatch.setattr(coord, "no_gpu_hardware", lambda: True)
    gen = _gen(monkeypatch, downloaded={"zimage-turbo", "realistic-vision"}, total_ram=64.0)
    assert gen.model_needs_missing_card("zimage-turbo") is True
    assert gen.model_needs_missing_card("realistic-vision") is False
    assert gen._auto_select_model("a portrait of a woman") == "realistic-vision"


def test_auto_keeps_the_first_installed_when_nothing_fits(monkeypatch):
    # The refusal then says why, instead of Auto reporting nothing installed.
    gen = _gen(monkeypatch, downloaded={"zimage-turbo", "krea2-turbo"}, total_ram=15.0)
    assert gen._auto_select_model("a lighthouse") == "zimage-turbo"


def test_zimage_sent_to_comfyui_keeps_the_answer_it_had(monkeypatch):
    # Admitted there at comfyui_ram_gb, 11 GB, not at the 21 GB the row lists.
    gen = _gen(monkeypatch, downloaded={"zimage-turbo", "realistic-vision"}, total_ram=24.0)
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert gen.model_fits_ram("zimage-turbo", 24.0) is True
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI")
    assert gen.model_fits_ram("zimage-turbo", 24.0) is False


def test_the_router_row_has_no_ram_figure(monkeypatch):
    gen = _gen(monkeypatch, downloaded=set(), total_ram=15.0)
    assert gen.model_ram_need_gb("comfyui") is None
    assert gen.model_fits_ram("comfyui", 15.0) is True


# --- the ComfyUI router row's reason (#449) -----------------------------------

@pytest.mark.parametrize("object_info, availability", [(None, "comfyui_down"), ({}, "no_engine"),
                                                       ({"UNETLoader": {}}, "no_engine")])
def test_router_row_says_whether_comfyui_is_down_or_has_no_engine(monkeypatch, object_info, availability):
    from backend.services import comfyui_image_generator as cig
    from backend.services.offline_image_generator import OfflineImageGenerator
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_object_info",
                        lambda self, fresh=False: object_info)
    assert OfflineImageGenerator._comfyui_router_availability() == availability


def test_in_the_windows_app_the_advice_is_its_memory_menu(monkeypatch):
    monkeypatch.setattr(slg, "running_under_wsl", lambda: True)
    monkeypatch.setenv("GUAARDVARK_APP_MEMORY_GB", "11")

    offered = slg.ram_advice(7.75, 6.0)
    assert "press Alt" in offered and "Memory for Guaardvark" in offered and "11 GB" in offered

    already_on = slg.ram_advice(10.7)
    assert "press Alt" not in already_on and "already has the 11 GB" in already_on

    too_big = slg.ram_advice(7.75, 16.0)
    assert "pick a lighter model" in too_big and "22 GB" in too_big and "11 GB" in too_big

    for text in (offered, already_on, too_big, slg.ram_capacity_refusal(21.0, 7.75)):
        assert "wslconfig" not in text


@pytest.mark.parametrize("value", ["", "0", "x"])
def test_without_that_menu_the_hand_edit_stays(monkeypatch, value):
    monkeypatch.setattr(slg, "running_under_wsl", lambda: True)
    monkeypatch.setenv("GUAARDVARK_APP_MEMORY_GB", value)
    assert slg.app_memory_gb() is None
    assert ".wslconfig" in slg.ram_advice(7.75, 6.0)


def test_the_menu_figure_counts_under_wsl_only(monkeypatch):
    monkeypatch.setattr(slg, "running_under_wsl", lambda: False)
    monkeypatch.setenv("GUAARDVARK_APP_MEMORY_GB", "11")
    assert slg.app_memory_gb() is None
