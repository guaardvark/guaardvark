"""The MOSS-Image training files install reports progress while one large file downloads."""
import sys
import threading
import types

import pytest

try:
    from backend.services import cast_train_adapter as cta
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


def test_progress_moves_while_single_entry_downloads(tmp_path, monkeypatch):
    repo = "org/moss"
    registry = {"big": {"name": "Big encoder", "size_gb": 0.02}}  # 20 MB declared
    state = {"installed": False}
    seen = []

    def fake_download(_entry, folder):
        part = folder / "enc.safetensors.incomplete"
        for _ in range(4):
            with open(part, "ab") as fh:
                fh.write(b"x" * 5_000_000)
            threading.Event().wait(0.25)
            with cta._lock:
                seen.append(dict(cta._installs[repo]))
        part.rename(folder / "enc.safetensors")
        state["installed"] = True

    fake = types.SimpleNamespace(
        VIDEO_MODEL_REGISTRY=registry,
        download_entry_files=fake_download,
        is_model_installed=lambda mid: state["installed"],
        resolve_entry_dir=lambda e: tmp_path,
    )
    monkeypatch.setitem(sys.modules, "backend.services.video_model_registry", fake)

    spec = {"hf_repo": repo, "name": "MOSS", "comfy_models": ["big"]}
    cta._installs[repo] = {"state": "running", "progress": 0, "error": None}
    real_watch = cta._watch_download
    monkeypatch.setattr(cta, "_watch_download",
                        lambda r, f, t, stop, interval=1.5: real_watch(r, f, t, stop, interval=0.05))

    cta._run_comfy_models_install(spec)

    progress = [s["progress"] for s in seen]
    assert any(0 < p < 100 for p in progress), progress
    assert progress == sorted(progress)
    assert max(progress) <= 99
    assert any(s.get("downloaded_gb", 0) > 0 for s in seen)
    assert cta._installs[repo]["state"] == "done"
    assert cta._installs[repo]["progress"] == 100


@pytest.mark.parametrize("system, nvidia", [("Darwin", False), ("Linux", False)])
def test_a_computer_that_cannot_train_is_told_before_any_download(monkeypatch, system, nvidia):
    monkeypatch.setattr("backend.utils.platform.os_name", lambda: system)
    monkeypatch.setattr("backend.utils.gpu_visibility.nvidia_gpu_present", lambda timeout=3: nvidia)
    monkeypatch.setattr("plugins.lora_trainer.real_trainer.RealLoraTrainer.trainer_missing_message",
                        classmethod(lambda cls, base: "not installed"))
    monkeypatch.setattr(cta, "adapter_path", lambda base: None)
    monkeypatch.setattr(cta.na, "require", lambda *a, **k: pytest.fail("asked for the network"))
    monkeypatch.setattr(cta, "_install_all", lambda *a, **k: pytest.fail("started a download"))

    reply = cta.start_install("moss-image")

    assert "needs Linux and an NVIDIA graphics card" in reply["error"]
    assert reply["trainer"]["unsupported"] == reply["error"]
    # A base the built-in trainer handles is not held to that.
    assert cta.trainer_status("zimage-turbo") is None


@pytest.mark.parametrize("trainer_missing", ["not installed", None])
@pytest.mark.parametrize("base, card_mb, refused", [
    ("ideogram4", 12288, True), ("moss-image", 12288, False), ("moss-image", 10240, True), ("ideogram4", 16376, False),
])
def test_a_card_too_small_to_train_is_told_before_any_download(monkeypatch, base, card_mb, refused, trainer_missing):
    monkeypatch.setattr("backend.utils.platform.os_name", lambda: "Linux")
    monkeypatch.setattr("backend.utils.gpu_visibility.nvidia_gpu_present", lambda timeout=3: True)
    monkeypatch.setattr("backend.services.gpu_resource_coordinator.get_gpu_coordinator", lambda: types.SimpleNamespace(
        get_available_vram=lambda: {"success": True, "available_mb": card_mb - 900, "total_mb": card_mb}))
    monkeypatch.setattr("plugins.lora_trainer.real_trainer.RealLoraTrainer.trainer_missing_message",
                        classmethod(lambda cls, b: trainer_missing))
    told = cta.trainer_status(base)["unsupported"]
    assert bool(told) == refused
    if refused:
        monkeypatch.setattr(cta, "adapter_path", lambda b: None)
        monkeypatch.setattr(cta, "_install_all", lambda *a, **k: pytest.fail("started a download"))
        assert cta.start_install(base)["error"] == told
        assert "graphics memory" in told and f"{card_mb / 1024:.1f} GB" in told and "kept for the desktop" in told


def test_the_trainer_counts_as_installed_only_when_its_setup_has_finished(monkeypatch, tmp_path):
    from plugins.lora_trainer.real_trainer import RealLoraTrainer

    monkeypatch.setattr(RealLoraTrainer, "_AITK_DIR", tmp_path)
    monkeypatch.setattr(RealLoraTrainer, "_AITK_PYTHON", tmp_path / "python")
    (tmp_path / "python").touch()
    (tmp_path / "run.py").touch()
    assert "not installed" in RealLoraTrainer.trainer_missing_message("moss-image")
    (tmp_path / ".installed_commit").write_text("69a2be8")
    assert RealLoraTrainer.trainer_missing_message("moss-image") is None
