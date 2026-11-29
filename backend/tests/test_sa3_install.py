"""Stable Audio 3 Medium is optional: installed only by its Install, then the FX default.

A fresh clone keeps Stable Audio Open as the sound and instrumental model. Stable
Audio 3 Medium counts as installed only when its own Python environment is built
from the pinned source commit and every listed file is in
data/models/stable-audio-3-medium; from then a request that names no model goes to
it. A named model that is not installed is refused rather than answered by the
other. No network, GPU or subprocess: the build, the download and the sidecar are
faked.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from backend.services import audio_foundry_models as afm
from backend.tests.fixtures.model_files import write_model_file

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "audio_foundry"
CATALOG = json.loads((PLUGIN / "backends" / "stable_audio3_files.json").read_text())
SA3 = "stable-audio-3-medium"


def _entry(model_id: str = SA3):
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == model_id)


@pytest.fixture(autouse=True)
def _clean_state():
    afm.reset_download_state()
    yield
    afm.reset_download_state()


@pytest.fixture
def install_root(tmp_path, monkeypatch):
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    # No card known, so this machine's GPU cannot decide a result (test_sa3_card_swap.py covers that).
    monkeypatch.setattr(afm, "_gpu_caps", lambda: [])
    return tmp_path


def _build_env(root: Path, commit: str = CATALOG["source"]["commit"]) -> None:
    venv = root / "plugin" / CATALOG["environment"]
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").write_text("")
    (venv / CATALOG["environment_marker"]).write_text(commit + "\n")


def _place_weights(root: Path) -> None:
    ckpt = root / CATALOG["local_dir"] / "checkpoints"
    for name in CATALOG["files"]:
        write_model_file(ckpt / name)


def test_the_catalog_pins_what_install_and_the_runner_read():
    entry = _entry()
    assert entry["hf_repo"] == CATALOG["hf_repo"] and entry["group"] == "fx"
    assert entry["optional"] is True and entry["gated"] is True
    assert re.fullmatch(r"[0-9a-f]{40}", CATALOG["hf_revision"])
    assert re.fullmatch(r"[0-9a-f]{40}", CATALOG["source"]["commit"])
    assert re.fullmatch(r"[0-9a-f]{64}", CATALOG["flash_attn"]["sha256"])
    assert CATALOG["local_dir"].startswith("data/models/")
    assert CATALOG["environment"].startswith("venv-")
    assert CATALOG["environment_marker"] != ".acestep15-source"
    # Install fetches exactly the files generation reads, not the whole repo.
    assert afm.required_hub_files(entry) == CATALOG["files"] == entry["allow_patterns"]
    for name in ("model.safetensors", "model_config.json", "t5gemma-b-b-ul2/model.safetensors"):
        assert name in CATALOG["files"]
    assert (PLUGIN / entry["environment_script"]).is_file()
    limits = CATALOG["limits"]
    assert limits["single_take_max_s"] <= limits["max_duration_s"] and limits["measured"]
    assert CATALOG["generation"]["steps"] == 8 and CATALOG["generation"]["cfg_scale"] == 1.0


def test_installed_only_with_the_environment_and_every_file(install_root):
    entry = _entry()
    row = afm._hub_row(entry)
    assert row["installed"] is False and row["missing_files"][0].startswith(CATALOG["environment"])

    _place_weights(install_root)
    assert afm._hub_row(entry)["installed"] is False

    _build_env(install_root, commit="0" * 40)
    assert afm.missing_environment(entry), "an environment from another commit is not this one"

    _build_env(install_root)
    row = afm._hub_row(entry)
    assert row["installed"] is True and row["missing_files"] == []


def test_the_row_shows_the_licence_the_limit_and_the_vram_reserve(install_root):
    row = afm._hub_row(_entry())
    assert row["license"] == "Stability AI Community License"
    assert row["license_url"] and "$1M" in row["license_note"]
    assert row["max_duration_s"] == CATALOG["limits"]["max_duration_s"]
    assert f"{CATALOG['vram']['reserve_mb'] / 1000:.1f} GB" in row["vram_note"]
    sao = afm._hub_row(_entry("stable-audio-open"))
    assert sao["max_duration_s"] == 47 and sao["license_note"] is None


def test_ace_step_15_keeps_its_own_environment_marker(install_root):
    ace = _entry("ace-step-1.5")
    cat = afm.load_voice_catalog(ace["required_files_catalog"])
    assert afm.environment_marker(cat) == ".acestep15-source"
    assert afm.max_duration_s(ace) is None


def test_install_builds_the_environment_then_downloads_the_pinned_files(install_root, monkeypatch):
    entry = _entry()
    calls = []
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    monkeypatch.setattr(afm, "build_model_environment",
                        lambda e: calls.append(("env", e["id"])) or _build_env(install_root))

    def fake_snapshot(**kw):
        calls.append(("snapshot", kw))
        _place_weights(install_root)

    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    with afm._download_lock:
        afm._download_state.update({"epoch": 7, "is_downloading": True})
    afm._run_install(entry, 7)

    assert [c[0] for c in calls] == ["env", "snapshot"]
    kw = calls[1][1]
    assert kw["repo_id"] == CATALOG["hf_repo"] and kw["revision"] == CATALOG["hf_revision"]
    assert kw["local_dir"] == str(install_root / CATALOG["local_dir"] / "checkpoints")
    assert kw["allow_patterns"] == CATALOG["files"]
    assert afm._download_state["status"] == "completed"
    assert afm._hub_row(entry)["installed"] is True


def test_install_needs_the_hugging_face_token(install_root, monkeypatch):
    monkeypatch.setattr(afm, "hf_token_present", lambda: False)
    payload, status = afm.start_download(SA3)
    assert status == 400 and "gated" in payload["error"]


def test_install_all_missing_leaves_it_out():
    # The modal's "Install all missing" skips optional rows.
    assert afm._hub_row(_entry())["optional"] is True


# ---- the default -------------------------------------------------------------------

def test_default_fx_model_is_sa3_only_once_installed():
    assert afm.default_fx_model([]) == "stable-audio-open"
    assert afm.default_fx_model(["stable-audio-open"]) == "stable-audio-open"
    assert afm.default_fx_model(["stable-audio-open", SA3]) == SA3
    assert afm.default_fx_model([SA3]) == SA3


def test_list_models_reports_the_fx_default(install_root, monkeypatch):
    monkeypatch.setattr(afm, "_minimax_row", lambda: (_ for _ in ()).throw(RuntimeError("no video")))
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": False, "status": "test"})
    assert afm.list_models()["defaults"]["fx"] == "stable-audio-open"
    _place_weights(install_root)
    _build_env(install_root)
    assert afm.list_models()["defaults"]["fx"] == SA3


def test_installed_default_fx_model_follows_missing_parts(monkeypatch):
    monkeypatch.setattr(afm, "missing_parts", lambda m: ["x"])
    assert afm.installed_default_fx_model() == "stable-audio-open"
    monkeypatch.setattr(afm, "missing_parts", lambda m: [] if m == SA3 else ["x"])
    assert afm.installed_default_fx_model() == SA3


# ---- the runner --------------------------------------------------------------------

def _runner():
    spec = importlib.util.spec_from_file_location("run_sa3_under_test", PLUGIN / "scripts" / "run_sa3.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_runner_refuses_missing_weights_before_stable_audio_can_download(tmp_path, monkeypatch):
    runner = _runner()
    monkeypatch.setattr(runner, "_REPO_ROOT", tmp_path)
    reply = runner._do_load()
    assert reply["ok"] is False
    assert "not on this machine" in reply["error"] and "Manage models" in reply["error"]


def test_the_runner_points_the_text_encoder_at_the_local_folder(tmp_path):
    runner = _runner()
    config = {"model": {"conditioning": {"configs": [
        {"id": "prompt", "type": "t5gemma",
         "config": {"repo_id": CATALOG["hf_repo"], "subfolder": "t5gemma-b-b-ul2", "max_length": 256}},
        {"id": "seconds_total", "type": "number", "config": {"max_val": 384}},
    ]}}}
    out = runner.local_model_config(config, tmp_path)
    t5 = out["model"]["conditioning"]["configs"][0]["config"]
    assert t5 == {"max_length": 256, "model_path": str(tmp_path / "t5gemma-b-b-ul2")}


def test_the_runner_continues_past_the_single_take_limit():
    runner = _runner()
    assert runner.plan_takes(180, 240, 5) == [{"seconds": 180.0, "seed": 5}]
    assert runner.plan_takes(240, 240, 5) == [{"seconds": 240.0, "seed": 5}]
    assert runner.plan_takes(330, 240, 5) == [
        {"seconds": 240.0, "seed": 5},
        {"from_s": 240.0, "seconds": 330.0, "seed": 6},
    ]


# ---- the generate route ------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from flask import Flask
    from backend.api import audio_foundry_api as api

    forwarded = []
    monkeypatch.setattr(api, "_proxy_generate",
                        lambda path, data: (forwarded.append((path, data)) or ({"ok": True}, 202)))
    app = Flask(__name__)
    app.config.update({"TESTING": True})
    app.register_blueprint(api.audio_foundry_bp)
    return app.test_client(), forwarded


def test_no_model_stays_sao_until_sa3_is_installed(client, monkeypatch):
    c, forwarded = client
    monkeypatch.setattr(afm, "installed_default_fx_model", lambda: "stable-audio-open")
    res = c.post("/api/audio-foundry/generate/fx", json={"prompt": "rain"})
    assert res.status_code == 202 and forwarded == [("/generate/fx", {"prompt": "rain"})]

    monkeypatch.setattr(afm, "installed_default_fx_model", lambda: SA3)
    res = c.post("/api/audio-foundry/generate/fx", json={"prompt": "rain"})
    assert res.status_code == 202 and forwarded[-1] == ("/generate/fx", {"prompt": "rain", "model": SA3})


def test_sa3_is_refused_until_installed(client, monkeypatch):
    c, forwarded = client
    monkeypatch.setattr(afm, "missing_parts", lambda m: ["venv-sa3 (Python environment)"])
    res = c.post("/api/audio-foundry/generate/fx", json={"prompt": "rain", "model": SA3})
    body = res.get_json()
    assert res.status_code == 400 and body["needs_install"] == SA3 and "Manage models" in body["error"]
    assert forwarded == []


def test_an_unknown_fx_model_is_refused(client):
    c, forwarded = client
    res = c.post("/api/audio-foundry/generate/fx", json={"prompt": "rain", "model": "stable-audio-9"})
    assert res.status_code == 400 and forwarded == []


# ---- making a sound again ----------------------------------------------------------

def test_a_sound_is_made_again_by_the_model_that_made_it():
    from backend.services.song_recipe import audio_kind, audio_regenerate_request

    sa3 = {"backend": "stable_audio_3_medium", "prompt": "rain", "seed": 9, "requested_duration_s": 300}
    assert audio_kind(sa3) == "sound"
    assert audio_regenerate_request(sa3, same_seed=True) == (
        "fx", {"prompt": "rain", "async": True, "model": SA3, "duration_s": 300, "seed": 9})
    sao = {"backend": "stable_audio_open_1.0", "prompt": "rain", "seed": 9}
    assert audio_regenerate_request(sao, same_seed=False)[1]["model"] == "stable-audio-open"
