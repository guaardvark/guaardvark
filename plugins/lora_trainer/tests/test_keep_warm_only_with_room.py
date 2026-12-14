"""After a Z-Image run the trainer keeps its pipeline warm only when there is room (#540).

Moving the pipeline back to the CPU adds what sits on the card to the trainer's
RAM: +8.8 GB on a 28 GB machine (RX 7900 XTX, 768 px), which ran it out of
memory. run_zimage_trainer now prices that move at the bytes on the card and
unloads the pipeline instead when it would leave less than the RAM floor; the
caller then sends a load before the next run.

No GPU: the script's helpers are stubbed and the daemon is faked.
"""
import importlib.util
from pathlib import Path

import pytest

from plugins.lora_trainer.real_trainer import RealLoraTrainer

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_zimage_trainer.py"
GB = 1024**3


@pytest.fixture
def zt():
    spec = importlib.util.spec_from_file_location("_zt_keep_warm", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Module:
    def __init__(self):
        self.moved_to = None

    def to(self, device):
        self.moved_to = device
        return self


class _Pipeline:
    def __init__(self):
        self.vae, self.text_encoder, self.transformer = _Module(), _Module(), _Module()


def _machine(zt, monkeypatch, on_card_gb, available_gb, floor_gb=2.8):
    zt._pipeline = _Pipeline()
    zt._model_id = "Tongyi-MAI/Z-Image-Turbo"
    monkeypatch.setattr(zt, "_bytes_on_accelerator", lambda: int(on_card_gb * GB))
    monkeypatch.setattr(zt, "_mem_available_bytes", lambda: int(available_gb * GB))
    monkeypatch.setattr(zt, "_ram_floor_bytes", lambda: int(floor_gb * GB))
    return zt._pipeline


def test_a_machine_with_room_keeps_the_pipeline_on_the_cpu(zt, monkeypatch):
    pipe = _machine(zt, monkeypatch, on_card_gb=12.3, available_gb=40)
    zt._move_pipeline_to_cpu()
    assert zt._pipeline is pipe
    assert pipe.transformer.moved_to == "cpu"


def test_the_measured_case_unloads_instead(zt, monkeypatch):
    # #540: 9.2 GB available after the save, about 8.8 GB to come back.
    pipe = _machine(zt, monkeypatch, on_card_gb=8.8, available_gb=9.2)
    zt._move_pipeline_to_cpu()
    assert zt._pipeline is None
    assert pipe.transformer.moved_to is None


def test_nothing_on_the_card_moves_as_before(zt, monkeypatch):
    pipe = _machine(zt, monkeypatch, on_card_gb=0, available_gb=1)
    zt._move_pipeline_to_cpu()
    assert zt._pipeline is pipe


def test_without_meminfo_the_move_is_kept(zt, monkeypatch):
    pipe = _machine(zt, monkeypatch, on_card_gb=12.3, available_gb=1)
    monkeypatch.setattr(zt, "_mem_available_bytes", lambda: None)
    zt._move_pipeline_to_cpu()
    assert zt._pipeline is pipe


def test_the_train_reply_says_whether_the_pipeline_is_still_loaded(zt, monkeypatch):
    monkeypatch.setattr(zt, "_do_train", lambda cmd: {"ok": True})
    zt._pipeline = None
    assert zt.OPS["train"]({"op": "train"}) == {"ok": True, "pipeline_loaded": False}
    zt._pipeline = _Pipeline()
    assert zt.OPS["train"]({"op": "train"})["pipeline_loaded"] is True


def test_the_caller_loads_again_after_an_unload(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.cast_train_adapter.adapter_path", lambda base: None)
    monkeypatch.setattr(RealLoraTrainer, "_IS_APPLE_SILICON", False)
    trainer = RealLoraTrainer()
    monkeypatch.setattr(trainer, "_ensure_proc", lambda backend="sdxl": None)
    monkeypatch.setattr(trainer, "_backend_paths", lambda backend: ("python", "runner", "stub-model"))
    sends = []

    def fake_send(msg, timeout_s):
        sends.append(msg["op"])
        if msg["op"] == "train":
            out = Path(msg["params"]["output_path"])
            out.write_bytes(b"\0" * 4096)
            return {"ok": True, "pipeline_loaded": False}
        return {"ok": True}

    monkeypatch.setattr(trainer, "_send", fake_send)
    for _ in range(2):
        res = trainer.train_subject_lora(
            subject_id=7, subject_name="Mara", ref_image_paths=["/tmp/a.jpg"],
            output_dir=str(tmp_path), base_model_id="zimage-turbo", steps=10,
        )
        assert res["status"] == "ok"
    assert sends == ["load", "train", "load", "train"]
