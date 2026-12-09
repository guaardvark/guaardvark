"""Continuing an interrupted ai-toolkit run, its pre-run checks and its progress text."""
import time

import numpy as np
import pytest
from safetensors.numpy import save_file

from plugins.lora_trainer import real_trainer as rt
from backend.services.character_identity_prompt import (
    short_marks_from_subject,
    strip_transient_marks,
)
from backend.tasks.lora_trainer_tasks import _time_left


def _save(path):
    save_file({"w": np.zeros((4,), dtype=np.float32)}, str(path))
    return path


def test_resumes_from_the_newest_whole_save(tmp_path):
    _save(tmp_path / "duck_v1_000000250.safetensors")
    whole = _save(tmp_path / "duck_v1_000000500.safetensors").read_bytes()
    cut = tmp_path / "duck_v1_000000750.safetensors"
    cut.write_bytes(whole[: len(whole) // 2])

    assert rt._resumable_step(tmp_path, "duck_v1") == 500
    assert not cut.exists()


def test_nothing_to_resume_without_a_save(tmp_path):
    assert rt._resumable_step(tmp_path, "duck_v1") is None


def test_a_final_save_only_needs_collecting(tmp_path):
    _save(tmp_path / "duck_v1_000000250.safetensors")
    _save(tmp_path / "duck_v1.safetensors")
    assert rt._resumable_step(tmp_path, "duck_v1") == -1


def test_fingerprint_follows_pictures_captions_and_settings(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"one")
    base = rt._run_fingerprint({"steps": 100}, [str(img)], ["caption"])

    assert rt._run_fingerprint({"steps": 100}, [str(img)], ["caption"]) == base
    assert rt._run_fingerprint({"steps": 200}, [str(img)], ["caption"]) != base
    assert rt._run_fingerprint({"steps": 100}, [str(img)], ["other"]) != base
    img.write_bytes(b"another picture")
    assert rt._run_fingerprint({"steps": 100}, [str(img)], ["caption"]) != base


def test_scratch_cleanup_keeps_config_and_captions(tmp_path):
    work = tmp_path / "duck_v1"
    (work / "output" / "duck_v1").mkdir(parents=True)
    (work / "output" / "duck_v1" / "optimizer.pt").write_bytes(b"x")
    (work / "dataset" / "_latent_cache").mkdir(parents=True)
    (work / "dataset" / "000.txt").write_text("caption")
    (work / "dataset" / "000.png").symlink_to(tmp_path / "missing.png")
    (work / "config.yaml").write_text("job: extension")

    rt._clear_run_scratch(work)

    assert not (work / "output").exists()
    assert sorted(p.name for p in (work / "dataset").iterdir()) == ["000.txt"]
    assert (work / "config.yaml").is_file()


def test_refuses_a_run_the_disk_cannot_hold(tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10**12, 10**12, 500 * 1024 * 1024))
    msg = rt.RealLoraTrainer.scratch_space_message("ideogram4", tmp_path / "not" / "made" / "yet")
    assert msg and "0.5 GB free" in msg

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10**12, 0, 10**12))
    assert rt.RealLoraTrainer.scratch_space_message("ideogram4", tmp_path) is None
    # A base that declares no scratch need is never refused.
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10**12, 10**12, 0))
    assert rt.RealLoraTrainer.scratch_space_message("zimage-turbo", tmp_path) is None


def test_names_a_missing_ai_toolkit_before_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.RealLoraTrainer, "_AITK_PYTHON", tmp_path / "venv" / "bin" / "python")
    assert "Install on the Cast page" in rt.RealLoraTrainer.trainer_missing_message("ideogram4")
    assert rt.RealLoraTrainer.trainer_missing_message("zimage-turbo") is None


def test_cancel_without_a_run_does_nothing():
    trainer = rt.RealLoraTrainer()
    trainer.cancel()
    assert trainer._cancel_requested is False


@pytest.mark.parametrize("marks, kept", [
    ("white feathers, weary expression, orange beak", "white feathers, orange beak"),
    ("wide smile, long neck", "long neck"),
    ("heavy drooping eyelids, red scarf", "heavy drooping eyelids, red scarf"),
    ("", ""),
])
def test_marks_drop_expressions_and_moods(marks, kept):
    assert strip_transient_marks(marks) == kept


def test_prompt_marks_from_vision_tags_drop_expressions():
    class Member:
        training_settings_json = {"bible_vision_tags": ["white feathers", "grumpy expression", "orange beak"]}

    assert short_marks_from_subject(Member()) == "white feathers, orange beak"


def test_time_left_waits_for_a_pace_then_reports_it():
    assert _time_left(time.monotonic(), 0, 5, 2700) == ""
    assert _time_left(time.monotonic() - 380, 0, 100, 2700) == ", about 2 h 44 min left"
    # A continued run measures from the step it started at.
    assert _time_left(time.monotonic() - 380, 2500, 2600, 2700) == ", about 6 min left"
    assert _time_left(time.monotonic() - 380, 0, 2700, 2700) == ""
