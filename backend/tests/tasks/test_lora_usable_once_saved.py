"""A saved LoRA is usable as soon as it is on disk (#540).

- The trainer scripts write the sidecar right after the LoRA file, before the
  pipeline is moved back to the CPU (where the run in #540 died).
- A LoRA without a sidecar gets its base from its weight names, and is only
  called SDXL when the names say so.
- The reaper records a LoRA its run saved with a sidecar but never reported.

No GPU, no trainer process: small files in tmp_path and an in-memory database.
"""
from __future__ import annotations

import importlib.util
import json
import struct
from pathlib import Path

import pytest
from flask import Flask

from backend.models import Subject, db

REPO = Path(__file__).resolve().parents[3]


def _write_lora(path: Path, keys) -> str:
    """A well-formed safetensors file with ``keys`` (4 float32 each)."""
    header, offset = {}, 0
    for k in keys:
        header[k] = {"dtype": "F32", "shape": [4], "data_offsets": [offset, offset + 16]}
        offset += 16
    raw = json.dumps(header).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * offset)
    return str(path)


ZIMAGE_KEYS = [f"transformer.layers.{i}.attention.to_{p}.lora_{ab}.weight"
               for i in range(2) for p in ("q", "k") for ab in ("A", "B")]
SDXL_KOHYA_KEYS = [f"lora_unet_down_blocks_{i}_attentions_0_proj_in.lora_{d}.weight"
                   for i in range(2) for d in ("down", "up")]
SDXL_DIFFUSERS_KEYS = [f"unet.down_blocks.{i}.attentions.0.transformer_blocks.0.attn1.to_q.lora_{ab}.weight"
                       for i in range(2) for ab in ("A", "B")]
FLUX_KEYS = [f"lora_unet_double_blocks_{i}_img_attn_qkv.lora_{d}.weight"
             for i in range(2) for d in ("down", "up")]


# ── base from weight names ─────────────────────────────────────────────────

@pytest.mark.parametrize("keys, base", [
    (ZIMAGE_KEYS, "zimage-turbo"),
    (SDXL_KOHYA_KEYS, "sdxl-legacy"),
    (SDXL_DIFFUSERS_KEYS, "sdxl-legacy"),
    (FLUX_KEYS, "flux-dev"),
    (["something.else.weight", "another.one.weight"], None),
])
def test_the_base_is_read_from_the_weight_names(keys, base):
    from backend.services.lora_key_family import base_from_keys
    assert base_from_keys(keys) == base


@pytest.fixture
def library(tmp_path, monkeypatch):
    """tmp_path as ComfyUI's LoRA folder, one of the library roots."""
    monkeypatch.setenv("GUAARDVARK_COMFYUI_LORAS_DIR", str(tmp_path))
    return tmp_path


def test_a_zimage_lora_without_sidecar_is_not_rendered_as_sdxl(library):
    from backend.services.media_model_registry import resolve_inference_for_loras
    lora = _write_lora(library / "Hero_v1.safetensors", ZIMAGE_KEYS)
    assert resolve_inference_for_loras([lora])["base_model_id"] == "zimage-turbo"


def test_a_pre_registry_sdxl_lora_still_renders_as_sdxl(library):
    from backend.services.media_model_registry import resolve_inference_for_loras
    lora = _write_lora(library / "old_sdxl.safetensors", SDXL_KOHYA_KEYS)
    assert resolve_inference_for_loras([lora])["base_model_id"] == "sdxl-legacy"


def test_an_unrecognised_lora_without_sidecar_is_refused_by_name(library):
    from backend.services.media_model_registry import resolve_inference_for_loras
    lora = _write_lora(library / "mystery.safetensors", ["a.b.weight", "c.d.weight"])
    with pytest.raises(ValueError) as e:
        resolve_inference_for_loras([lora])
    assert "mystery.safetensors" in str(e.value) and "mystery.json" in str(e.value)


def test_a_name_with_no_readable_file_keeps_the_old_sdxl_reading(tmp_path):
    # A bare name is ComfyUI's to find, and a missing file is reported by the
    # render's LoRA check: there are no weight names to go on.
    from backend.services.media_model_registry import resolve_inference_for_loras
    assert resolve_inference_for_loras(["sage_v3.safetensors"])["base_model_id"] == "sdxl-legacy"


def test_a_file_outside_the_lora_library_is_not_opened(tmp_path, monkeypatch):
    # The path comes from the request: only the library's files are read.
    import backend.services.lora_key_family as fam
    from backend.services.media_model_registry import resolve_inference_for_loras
    monkeypatch.setenv("GUAARDVARK_COMFYUI_LORAS_DIR", str(tmp_path / "loras"))
    (tmp_path / "loras").mkdir()
    lora = _write_lora(tmp_path / "elsewhere" / "Hero_v1.safetensors", ZIMAGE_KEYS)
    opened = []
    monkeypatch.setattr(fam, "safetensors_keys", lambda p: opened.append(p) or [])
    assert resolve_inference_for_loras([lora])["base_model_id"] == "sdxl-legacy"
    assert opened == []


def test_a_sidecar_still_wins_over_the_weight_names(tmp_path):
    from backend.services.media_model_registry import resolve_inference_for_loras
    lora = _write_lora(tmp_path / "x.safetensors", SDXL_KOHYA_KEYS)
    (tmp_path / "x.json").write_text(json.dumps({"base_model_id": "zimage-turbo"}))
    assert resolve_inference_for_loras([lora])["base_model_id"] == "zimage-turbo"


# ── sidecar written right after the save ───────────────────────────────────

def _script(name):
    path = REPO / "plugins" / "lora_trainer" / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"_t_{name[:-3]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_zimage_script_writes_the_sidecar_with_what_the_run_used(tmp_path):
    z = _script("run_zimage_trainer.py")
    lora = Path(_write_lora(tmp_path / "Hero_v1.safetensors", ZIMAGE_KEYS))
    sidecar = {"subject_id": 7, "base_model_id": "zimage-turbo", "job_id": "job-9", "rank": 32}

    z._write_sidecar(lora, sidecar, {"resolution": 768, "lora_targets": "attention"})

    written = json.loads(lora.with_suffix(".json").read_text())
    assert written == {**sidecar, "resolution": 768, "lora_targets": "attention"}
    assert not list(tmp_path.glob("*.part"))


def test_the_zimage_script_writes_it_before_tidying_the_pipeline():
    src = (REPO / "plugins/lora_trainer/scripts/run_zimage_trainer.py").read_text()
    save = src.index("# ── save diffusers-compatible LoRA")
    after = src[save:]
    assert after.index("_write_sidecar(out,") < after.index("_move_pipeline_to_cpu()")


def test_the_trainer_hands_the_script_its_sidecar_and_job_id():
    src = (REPO / "plugins/lora_trainer/real_trainer.py").read_text()
    assert 'train_params["sidecar"] = lora_sidecar_payload(' in src
    assert '"job_id": job_id' in src


def test_the_sidecar_payload_matches_what_write_lora_sidecar_writes(tmp_path):
    from backend.services.media_model_registry import lora_sidecar_payload, write_lora_sidecar
    kw = dict(subject_id=1, subject_name="Hero", trigger_word="hero", base_model_id="zimage-turbo",
              ref_count=4, steps=800, extra={"job_id": "job-1"})
    out = write_lora_sidecar(tmp_path / "Hero_v1.safetensors", **kw)
    assert json.loads(out.read_text()) == lora_sidecar_payload(**kw)


# ── reaper records a LoRA its run never reported ───────────────────────────

@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "LORA_OUTPUT_DIR": str(tmp_path / "loras")})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _training_member(job_id="job-1"):
    s = Subject(name="Hero", kind="character", training_status="training",
                current_training_job_id=job_id, ref_image_paths=[])
    db.session.add(s)
    db.session.commit()
    return s


def _reap_past_cap(monkeypatch):
    from backend.tasks import lora_trainer_tasks as t
    monkeypatch.setattr(t, "_past_train_cap",
                        lambda: Subject.query.filter(Subject.training_status == "training").all())
    return t.reap_stuck_training_subjects()


def _saved_by_run(folder: Path, subject_id: int, job_id: str, name="Hero_v1"):
    lora = _write_lora(folder / f"{name}.safetensors", ZIMAGE_KEYS)
    (folder / f"{name}.json").write_text(json.dumps(
        {"subject_id": subject_id, "base_model_id": "zimage-turbo", "job_id": job_id}))
    return lora


def test_the_reaper_records_a_lora_saved_with_its_sidecar(app, tmp_path, monkeypatch):
    from backend.tasks.lora_trainer_tasks import NOTE_LORA_RECORDED, TRAINING_NOTE_KEY
    s = _training_member()
    lora = _saved_by_run(tmp_path / "loras", s.id, "job-1")

    result = _reap_past_cap(monkeypatch)

    db.session.expire_all()
    s = db.session.get(Subject, s.id)
    assert result["trained"] == 1 and result["failed"] == 0
    assert s.training_status == "trained" and s.lora_path == lora
    assert s.training_settings_json[TRAINING_NOTE_KEY]["code"] == NOTE_LORA_RECORDED
    from backend.models import SubjectLora
    rows = SubjectLora.query.filter_by(subject_id=s.id).all()
    assert [r.lora_path for r in rows] == [lora]


def test_the_reaper_ignores_another_runs_lora(app, tmp_path, monkeypatch):
    s = _training_member(job_id="job-2")
    _saved_by_run(tmp_path / "loras", s.id, "job-1")  # an older run

    result = _reap_past_cap(monkeypatch)

    db.session.expire_all()
    assert result["failed"] == 1
    assert db.session.get(Subject, s.id).training_status == "failed"


def test_the_reaper_ignores_a_lora_cut_short(app, tmp_path, monkeypatch):
    s = _training_member()
    lora = Path(_saved_by_run(tmp_path / "loras", s.id, "job-1"))
    lora.write_bytes(lora.read_bytes()[:-8])  # truncated

    result = _reap_past_cap(monkeypatch)

    assert result["failed"] == 1
