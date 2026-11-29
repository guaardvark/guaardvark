"""A Stable Audio 3 environment built for one graphics card is not "installed" on another.

setup_sa3.sh picks the torch build per card and records it in the environment's marker.
An RTX 40 card gets the lock's CUDA 12.6 build, which has no kernels for an RTX 50 card;
after such a swap the model must show as needing a reinstall, with a plain reason, rather
than fail mid-render. A marker written before the build was recorded counts as the lock's
build. Nothing is rebuilt or downloaded by the check. nvidia-smi is faked; no GPU, network
or subprocess beyond the fake.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.services import audio_foundry_models as afm
from backend.tests.fixtures.model_files import write_model_file

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "audio_foundry"
CATALOG = json.loads((PLUGIN / "backends" / "stable_audio3_files.json").read_text())
SA3 = "stable-audio-3-medium"
ACE15 = "ace-step-1.5"
RTX_40 = "8.9"
RTX_50 = "12.0"


def _entry(model_id: str = SA3):
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == model_id)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A repo root with SA3's weights in place, and a fake nvidia-smi on PATH whose cards
    the test sets with ``machine.cards(...)``."""
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    ckpt = tmp_path / CATALOG["local_dir"] / "checkpoints"
    for name in CATALOG["files"]:
        write_model_file(ckpt / name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    afm._gpu_caps_cache.clear()

    class Machine:
        root = tmp_path

        @staticmethod
        def cards(*caps: str) -> None:
            smi.write_text("#!/bin/sh\n" + "".join(f"echo {c}\n" for c in caps))
            smi.chmod(0o755)
            afm._gpu_caps_cache.clear()

        @staticmethod
        def build(marker: str) -> None:
            venv = tmp_path / "plugin" / CATALOG["environment"]
            (venv / "bin").mkdir(parents=True, exist_ok=True)
            (venv / "bin" / "python").write_text("")
            (venv / CATALOG["environment_marker"]).write_text(marker)

    yield Machine
    afm._gpu_caps_cache.clear()


def _marker(channel: str | None) -> str:
    if channel is None:
        return CATALOG["source"]["commit"] + "\n"
    return afm._torch_build_module().marker(CATALOG, channel)


def test_the_card_it_was_built_for_keeps_it_installed(machine):
    machine.cards(RTX_40)
    machine.build(_marker("cu126"))
    row = afm._hub_row(_entry())
    assert row["installed"] is True and row["environment_note"] is None
    machine.cards(RTX_50)
    machine.build(_marker("cu128"))
    assert afm._hub_row(_entry())["installed"] is True


@pytest.mark.parametrize("old_marker", [True, False], ids=["marker-without-build", "cu126-marker"])
def test_an_rtx_40_build_on_an_rtx_50_card_needs_a_reinstall(machine, old_marker):
    machine.build(_marker(None if old_marker else "cu126"))
    machine.cards(RTX_50)
    row = afm._hub_row(_entry())
    assert row["installed"] is False
    assert row["missing_files"] == [f"{CATALOG['environment']} (Python environment)"]
    assert row["environment_note"] == (
        "Stable Audio 3 Medium was installed for a different graphics card; "
        "reinstall it from Manage models.")
    assert afm.installed_default_fx_model() == "stable-audio-open"


def test_a_card_no_build_serves_says_so(machine):
    machine.build(_marker("cu128"))
    machine.cards("13.0")
    note = afm._hub_row(_entry())["environment_note"]
    assert "no build for the graphics card" in note and "13.0" in note


def test_no_card_reported_changes_nothing(machine):
    machine.build(_marker(None))
    machine.cards()
    assert afm._hub_row(_entry())["installed"] is True
    (machine.root / "bin" / "nvidia-smi").unlink()
    afm._gpu_caps_cache.clear()
    assert afm._hub_row(_entry())["installed"] is True


def test_an_environment_from_another_commit_gets_no_card_note(machine):
    machine.cards(RTX_50)
    machine.build("0" * 40 + "\n")
    row = afm._hub_row(_entry())
    assert row["installed"] is False and row["environment_note"] is None


def test_the_card_check_never_builds_or_downloads(machine, monkeypatch):
    machine.build(_marker("cu126"))
    machine.cards(RTX_50)
    monkeypatch.setattr(afm, "build_model_environment", lambda e: pytest.fail("no rebuild from a check"))
    monkeypatch.setattr(afm, "_run_install", lambda *a: pytest.fail("no install from a check"))
    afm.list_models()
    afm.missing_parts(SA3)


def test_nvidia_smi_runs_once_per_cache_period(machine, monkeypatch):
    machine.build(_marker("cu126"))
    machine.cards(RTX_40)
    calls = []
    real = afm._torch_build_module().gpu_caps
    monkeypatch.setattr(afm._torch_build_module(), "gpu_caps", lambda: calls.append(1) or real())
    for _ in range(3):
        afm._hub_row(_entry())
    assert len(calls) == 1


def test_install_rebuilds_the_environment_and_keeps_the_weights(machine, monkeypatch):
    machine.build(_marker("cu126"))
    machine.cards(RTX_50)
    calls = []
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    monkeypatch.setattr(afm, "build_model_environment",
                        lambda e: calls.append("env") or machine.build(_marker("cu128")))
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda **kw: calls.append("snapshot"))
    afm.reset_download_state()
    with afm._download_lock:
        afm._download_state.update({"epoch": 3, "is_downloading": True})
    afm._run_install(_entry(), 3)
    assert calls == ["env"]
    assert afm._download_state["status"] == "completed"
    assert afm._hub_row(_entry())["installed"] is True
    afm.reset_download_state()


def test_ace_step_15_on_a_card_its_lock_serves_needs_no_reinstall(machine):
    # Its marker holds the commit alone, which counts as its lock's build (sm_70 to sm_120).
    cat = afm.load_voice_catalog(_entry(ACE15)["required_files_catalog"])
    venv = machine.root / "plugin" / cat["environment"]
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    (venv / ".acestep15-source").write_text(cat["source"]["commit"] + "\n")
    for card in (RTX_40, RTX_50):
        machine.cards(card)
        assert afm.missing_environment(_entry(ACE15)) == []
        assert afm.environment_card_note(_entry(ACE15)) is None


# ---- the generate route ------------------------------------------------------------

def test_the_fx_route_gives_the_reason_instead_of_queuing_a_render(machine, monkeypatch):
    from flask import Flask
    from backend.api import audio_foundry_api as api

    machine.build(_marker("cu126"))
    machine.cards(RTX_50)
    forwarded = []
    monkeypatch.setattr(api, "_proxy_generate", lambda path, data: forwarded.append(path) or ({"ok": True}, 202))
    app = Flask(__name__)
    app.config.update({"TESTING": True})
    app.register_blueprint(api.audio_foundry_bp)
    res = app.test_client().post("/api/audio-foundry/generate/fx", json={"prompt": "rain", "model": SA3})
    body = res.get_json()
    assert res.status_code == 400 and forwarded == []
    assert body["needs_install"] == SA3 and "different graphics card" in body["error"]
