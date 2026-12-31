"""Tests for the RealLoraTrainer subprocess protocol.

NOTE: The actual training-loop correctness inside run_trainer.py is untestable 
without a GPU. These tests verify the JSON protocol and error propagation of the 
parent driver class without actually spawning the torch subprocess.
"""
import pytest
from pathlib import Path
from plugins.lora_trainer.real_trainer import RealLoraTrainer

def test_real_trainer_is_available_returns_false_when_no_venv(monkeypatch):
    monkeypatch.setattr("pathlib.Path.exists", lambda self: False)
    assert not RealLoraTrainer.is_available()

def test_real_trainer_train_calls_send_with_correct_params(tmp_path, monkeypatch):
    trainer = RealLoraTrainer()
    
    # Bypass subprocess spawn
    monkeypatch.setattr(trainer, "_ensure_proc", lambda backend="sdxl": None)
    # Bypass backend path resolution: venv-torch is CUDA-only and absent on Macs.
    monkeypatch.setattr(trainer, "_backend_paths", lambda backend: ("python", "runner", "stub-model"))
    
    sends = []
    def fake_send(msg, timeout_s):
        sends.append(msg)
        if msg["op"] == "load":
            return {"ok": True}
        if msg["op"] == "train":
            # The driver validates that a real LoRA file was written; fake one.
            out = Path(msg["params"]["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"\0" * 4096)
            return {"ok": True, "lora_path": msg["params"]["output_path"], "lora_version": 1}
        return {"ok": True}
        
    monkeypatch.setattr(trainer, "_send", fake_send)
    
    res = trainer.train_subject_lora(
        subject_id=42,
        subject_name="Test Subject",
        ref_image_paths=["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg", "/tmp/d.jpg"],
        output_dir=str(tmp_path)
    )
    
    assert res["status"] == "ok"
    assert len(sends) == 2
    assert sends[0]["op"] == "load"
    assert sends[1]["op"] == "train"
    
    params = sends[1]["params"]
    assert params["subject_id"] == 42
    assert params["subject_name"] == "Test Subject"
    assert params["steps"] == 400  # min capped
    assert "Test_Subject_v1.safetensors" in params["output_path"]

def test_real_trainer_propagates_daemon_failure(tmp_path, monkeypatch):
    trainer = RealLoraTrainer()
    
    monkeypatch.setattr(trainer, "_ensure_proc", lambda backend="sdxl": None)
    monkeypatch.setattr(trainer, "_backend_paths", lambda backend: ("python", "runner", "stub-model"))
    
    def fake_send(msg, timeout_s):
        if msg["op"] == "load":
            return {"ok": True}
        if msg["op"] == "train":
            return {"ok": False, "error": "OOM"}
        return {"ok": True}
        
    monkeypatch.setattr(trainer, "_send", fake_send)
    
    res = trainer.train_subject_lora(
        subject_id=42,
        subject_name="Test Subject",
        ref_image_paths=["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg", "/tmp/d.jpg"],
        output_dir=str(tmp_path)
    )
    
    assert res["status"] == "failed"
    assert res["error"] == "OOM"


def _fake_trainer(monkeypatch, sends, train_reply=None):
    trainer = RealLoraTrainer()
    monkeypatch.setattr(trainer, "_ensure_proc", lambda backend="sdxl": None)
    monkeypatch.setattr(trainer, "_backend_paths", lambda backend: ("python", "runner", "stub-model"))

    def fake_send(msg, timeout_s):
        sends.append((msg, timeout_s))
        if msg["op"] == "train":
            out = Path(msg["params"]["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"\0" * 4096)
            return {"ok": True, **(train_reply or {})}
        return {"ok": True}

    monkeypatch.setattr(trainer, "_send", fake_send)
    return trainer


def test_zimage_run_sends_the_installed_adapter_and_the_recipe(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.cast_train_adapter.adapter_path",
                        lambda base: "/models/adapter.safetensors")
    monkeypatch.setattr(RealLoraTrainer, "_IS_APPLE_SILICON", False)
    sends = []
    trainer = _fake_trainer(monkeypatch, sends, {"train_adapter": "adapter.safetensors"})

    res = trainer.train_subject_lora(
        subject_id=7, subject_name="Mara", ref_image_paths=[f"/tmp/{i}.jpg" for i in range(31)],
        output_dir=str(tmp_path), base_model_id="zimage-turbo", resolution=1024, rank=32, alpha=32,
        lora_targets="attention_ffn", base_storage="float8",
    )

    assert res["status"] == "ok"
    (load, _), (train, train_timeout) = sends
    assert load["train_adapter"] == "/models/adapter.safetensors"
    assert train["params"]["steps"] == 1500
    assert train["params"]["lora_targets"] == "attention_ffn"
    assert train["params"]["base_storage"] == "float8"
    assert train_timeout == 27000

    import json
    sidecar = json.loads((tmp_path / "Mara_v1.json").read_text())
    assert sidecar["train_adapter"] == "adapter.safetensors"
    assert sidecar["lora_targets"] == "attention_ffn"


def test_no_adapter_on_disk_sends_none(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.cast_train_adapter.adapter_path", lambda base: None)
    sends = []
    trainer = _fake_trainer(monkeypatch, sends)
    trainer.train_subject_lora(
        subject_id=7, subject_name="Mara", ref_image_paths=["/tmp/a.jpg"] * 4,
        output_dir=str(tmp_path), base_model_id="zimage-turbo",
    )
    assert "train_adapter" not in sends[0][0]


def test_a_short_run_gets_a_short_budget(monkeypatch):
    monkeypatch.setattr(RealLoraTrainer, "_IS_APPLE_SILICON", False)
    assert RealLoraTrainer._train_budget_s("zimage-turbo", 400, 512) == 1800
    assert RealLoraTrainer._train_budget_s("zimage-turbo", 600, 1024) == 10800
    # No pace was measured for SDXL, so only the ceiling and the stall limit end it.
    assert RealLoraTrainer._train_budget_s("sdxl-legacy", 1500, 1024) == RealLoraTrainer._TRAIN_TIMEOUT_S


def test_a_moss_image_run_on_a_card_half_as_fast_fits_its_budget(monkeypatch):
    monkeypatch.setattr(RealLoraTrainer, "_IS_APPLE_SILICON", False)
    assert RealLoraTrainer._train_budget_s("moss-image", 2200, 1024) > 2 * 2200 * 3.2


def test_step_lines_reach_the_callback_only_while_one_is_set():
    trainer = RealLoraTrainer()
    seen = []
    trainer._report_step("[run_zimage_trainer] step 451/1500 loss=0.23730")
    trainer._on_step = lambda step, total: seen.append((step, total))
    trainer._report_step("[run_zimage_trainer] step 451/1500 loss=0.23730")
    trainer._report_step("OOM during Z-Image training (stage=train)")
    assert seen == [(451, 1500)]


def test_a_failing_step_callback_does_not_raise():
    trainer = RealLoraTrainer()

    def boom(step, total):
        raise RuntimeError("progress store unavailable")

    trainer._on_step = boom
    trainer._report_step("step 1/10")


# A stand-in daemon in a real process: answers one request after printing the
# given step lines to stderr, 0.2 s apart, or stops printing and never answers.
_DAEMON = """
import json, sys, time
sys.stdin.readline()
for step in range(1, {printed} + 1):
    print(f"step {{step}}/{total}", file=sys.stderr, flush=True)
    time.sleep(0.2)
if {printed} < {total}:
    time.sleep(60)
time.sleep({saving})
print(json.dumps({{"ok": True}}), flush=True)
"""


def _with_daemon(monkeypatch, stall_s, **run):
    import subprocess
    import sys
    import threading

    monkeypatch.setattr(RealLoraTrainer, "_TRAIN_STALL_S", stall_s)
    trainer = RealLoraTrainer()
    trainer._proc = subprocess.Popen(
        [sys.executable, "-c", _DAEMON.format(**{"saving": 0, **run})],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    proc = trainer._proc
    threading.Thread(target=lambda: [trainer._report_step(line) for line in proc.stderr], daemon=True).start()
    return trainer, proc


def test_a_run_that_keeps_stepping_outlives_the_stall_limit(monkeypatch):
    trainer, _ = _with_daemon(monkeypatch, 1.0, printed=12, total=12)
    assert trainer._send({"op": "train"}, timeout_s=30) == {"ok": True}


def test_saving_after_the_last_step_has_the_stall_limit_to_finish(monkeypatch):
    trainer, _ = _with_daemon(monkeypatch, 2.0, printed=2, total=2, saving=1)
    assert trainer._send({"op": "train"}, timeout_s=30) == {"ok": True}


def test_loading_the_model_is_not_held_to_the_stall_limit(monkeypatch):
    trainer, _ = _with_daemon(monkeypatch, 0.5, printed=0, total=0, saving=2)
    assert trainer._send({"op": "load"}, timeout_s=30) == {"ok": True}


@pytest.mark.parametrize("run", [
    {"printed": 2, "total": 12}, {"printed": 0, "total": 12}, {"printed": 2, "total": 2, "saving": 60},
], ids=["training", "before the first step", "saving"])
def test_a_stuck_run_is_ended_and_says_why(monkeypatch, run):
    trainer, proc = _with_daemon(monkeypatch, 1.0, **run)
    with pytest.raises(RuntimeError, match="made no progress"):
        trainer._send({"op": "train"}, timeout_s=30)
    assert proc.wait(timeout=10) != 0


def test_the_time_limit_still_holds_and_says_so(monkeypatch):
    trainer, proc = _with_daemon(monkeypatch, 60, printed=0, total=12)
    with pytest.raises(RuntimeError, match="did not finish within"):
        trainer._send({"op": "train"}, timeout_s=1)
    assert proc.wait(timeout=10) != 0


@pytest.mark.parametrize("step", [0, 7])
def test_a_stuck_ai_toolkit_run_is_ended_and_says_why(monkeypatch, tmp_path, step):
    import sys

    monkeypatch.setattr(RealLoraTrainer, "_TRAIN_STALL_S", 1.0)
    monkeypatch.setattr(RealLoraTrainer, "_AITK_DIR", tmp_path)
    monkeypatch.setattr(RealLoraTrainer, "_AITK_PYTHON", sys.executable)
    monkeypatch.setattr(RealLoraTrainer, "_gpu_env", staticmethod(lambda: {}))
    run_py = tmp_path / "run.py"
    run_py.write_text(f"import time\nprint(' 50%| | {step}/12 [00:01', flush=True)\ntime.sleep(60)\n")
    result = RealLoraTrainer()._run_ai_toolkit(
        run_py=run_py, config_path=tmp_path / "c.yaml", job_name="stuck", log_file=tmp_path / "log",
        steps=12, start_step=0, picture_count=1, budget=30, can_resume=True,
    )
    assert "made no progress" in result["error"] and f"step {step} of 12" in result["error"]
    assert ("continue from the last save" in result["error"]) == bool(step)
