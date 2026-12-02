"""ACE-Step 1.5 is refused on a graphics card its torch has no kernels for.

Its uv.lock installs torch 2.10.0+cu128, compiled for sm_70 to sm_120 only, so on a
GeForce GTX 10 series card (sm_61) the install used to finish and every render failed
with "no kernel image". The catalog lists those architectures; Install is refused up
front with a plain reason, setup_music15.sh refuses before fetching anything, an
environment built before a card swap shows as not installed, and ACE-Step 1.5 is never
the default music model on such a card. nvidia-smi, git and uv are faked; no GPU,
network or real build.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend.services import audio_foundry_models as afm
from backend.tests.fixtures.model_files import write_model_file

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "audio_foundry"
CATALOG_PATH = PLUGIN / "backends" / "acestep15_files.json"
CATALOG = json.loads(CATALOG_PATH.read_text())
SA3_CATALOG = json.loads((PLUGIN / "backends" / "stable_audio3_files.json").read_text())
ACE15 = "ace-step-1.5"

_spec = importlib.util.spec_from_file_location("torch_build_under_test", PLUGIN / "scripts" / "sa3_torch_build.py")
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)

PASCAL = "6.1"     # GeForce GTX 10 series
TURING = "7.5"     # GeForce GTX 16 / RTX 20 series
ADA = "8.9"        # RTX 40 series
BLACKWELL = "12.0"  # RTX 50 series
SERVED = (TURING, ADA, BLACKWELL)


def _entry(model_id: str = ACE15):
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == model_id)


def _fake(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


# ---- the data -----------------------------------------------------------------------

def test_the_catalog_lists_the_lock_builds_architectures_and_when_they_were_read():
    torch = CATALOG["torch"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", torch["version"])
    build, *others = torch["builds"]
    assert build["source"] == "uv.lock" and "packages" not in build
    assert all(b.get("platform") == "rocm" for b in others)
    assert build["arch_list"] and all(re.fullmatch(r"sm_\d+", a) for a in build["arch_list"])
    assert re.match(r"\d{4}-\d{2}-\d{2}", build["measured"])
    assert f"{torch['version']}+{build['channel']}" in build["measured"]


def test_the_plain_floor_matches_the_architectures():
    lowest = min(tb._arch_cap(a) for a in CATALOG["torch"]["builds"][0]["arch_list"])
    assert lowest == (7, 0)
    cards = CATALOG["torch"]["cards"]
    assert "7.0 or newer" in cards and "GTX 16" in cards and "RTX 20" in cards


def test_the_model_offered_instead_is_a_listed_music_model():
    instead = CATALOG["torch"]["instead"]
    entry = _entry(instead["model"])
    assert entry["group"] == "music" and entry.get("listed", True) and not entry.get("environment_script")
    assert instead["text"] and instead["basis"]
    tb.parse_cap(instead["min_compute_capability"])


@pytest.mark.parametrize("cap,served", [(PASCAL, False), (TURING, True), (ADA, True), (BLACKWELL, True),
                                        ("7.0", True), ("8.6", True), ("9.0", True), ("10.0", True)])
def test_which_cards_the_lock_build_serves(cap, served):
    assert (tb.choose(CATALOG, [tb.parse_cap(cap)]) is not None) is served


# ---- the reason a person reads --------------------------------------------------------

def test_a_gtx_10_card_is_told_what_ace_step_15_needs_and_what_to_use():
    text = tb.refusal(CATALOG, "ACE-Step 1.5", [(6, 1)])
    assert text.startswith("ACE-Step 1.5 needs an NVIDIA graphics card of compute capability 7.0 or newer")
    assert "compute capability 6.1" in text and "ACE-Step v1" in text


def test_a_card_too_old_for_ace_step_v1_is_not_pointed_at_it():
    text = tb.refusal(CATALOG, "ACE-Step 1.5", [(5, 2)])
    assert "compute capability 5.2" in text and "ACE-Step v1" not in text


def test_a_catalog_without_plain_words_keeps_the_stable_audio_3_wording():
    assert tb.refusal(SA3_CATALOG, "Stable Audio 3 Medium", [(13, 0)]) == (
        "Stable Audio 3 Medium has no build for the graphics card in this machine (compute capability 13.0).")


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(PLUGIN / "scripts" / "sa3_torch_build.py"), *args],
                          capture_output=True, text=True)


def test_the_cli_refuses_only_a_card_no_build_serves():
    for cap in SERVED:
        ok = _cli("refusal", str(CATALOG_PATH), "ACE-Step 1.5", cap)
        assert ok.returncode == 0 and ok.stdout == "", cap
    assert _cli("refusal", str(CATALOG_PATH), "ACE-Step 1.5").returncode == 0, "no card known"
    assert _cli("refusal", str(CATALOG_PATH), "ACE-Step 1.5", "[N/A]").returncode == 0
    refused = _cli("refusal", str(CATALOG_PATH), "ACE-Step 1.5", ADA, PASCAL)
    assert refused.returncode == 2 and "6.1" in refused.stdout and "GTX 16" in refused.stdout


# ---- the backend: Install, the row, the default, the route ----------------------------

@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A repo root with nothing installed and a fake nvidia-smi whose cards the test sets."""
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    # MiniMax Music 3 is a ComfyUI model; the default chooser asks it last.
    monkeypatch.setattr(afm, "_minimax_row", lambda: {"installed": False})
    afm._gpu_caps_cache.clear()
    afm.reset_download_state()

    class Machine:
        root = tmp_path

        @staticmethod
        def cards(*caps: str) -> None:
            smi.write_text("#!/bin/sh\n" + "".join(f"echo {c}\n" for c in caps))
            smi.chmod(0o755)
            afm._gpu_caps_cache.clear()

        @staticmethod
        def install_15() -> None:
            venv = tmp_path / "plugin" / CATALOG["environment"]
            (venv / "bin").mkdir(parents=True, exist_ok=True)
            (venv / "bin" / "python").write_text("")
            (venv / ".acestep15-source").write_text(CATALOG["source"]["commit"] + "\n")
            for name in CATALOG["files"]:
                write_model_file(tmp_path / CATALOG["local_dir"] / "checkpoints" / name)

    yield Machine
    afm._gpu_caps_cache.clear()
    afm.reset_download_state()


def test_install_on_a_gtx_10_card_is_refused_before_anything_starts(machine, monkeypatch):
    machine.cards(PASCAL)
    monkeypatch.setattr(afm, "_run_install", lambda *a: pytest.fail("no install on a card it cannot run on"))
    payload, status = afm.start_download(ACE15)
    assert status == 400 and payload["success"] is False
    assert "7.0 or newer" in payload["error"] and "6.1" in payload["error"]
    assert afm.download_status()["is_downloading"] is False


@pytest.mark.parametrize("cap", SERVED)
def test_install_starts_on_a_card_it_serves(machine, monkeypatch, cap):
    machine.cards(cap)
    started = []
    monkeypatch.setattr(afm, "_run_install", lambda entry, epoch: started.append(entry["id"]))
    payload, status = afm.start_download(ACE15)
    assert status == 200 and payload["status"] == "started"
    afm.reset_download_state()


def test_no_card_reported_leaves_the_decision_to_the_build(machine, monkeypatch):
    machine.cards()
    monkeypatch.setattr(afm, "_run_install", lambda *a: None)
    assert afm.start_download(ACE15)[1] == 200
    assert afm.card_refusal(_entry()) is None


def test_the_row_says_why_before_any_install(machine):
    machine.cards(PASCAL)
    row = afm._hub_row(_entry())
    assert row["installed"] is False
    assert row["environment_note"].startswith("ACE-Step 1.5 needs an NVIDIA graphics card")
    assert "GTX 16 or RTX 20" in row["description"]
    machine.cards(ADA)
    assert afm._hub_row(_entry())["environment_note"] is None


@pytest.mark.parametrize("cap", SERVED)
def test_installed_15_is_the_default_on_a_card_it_serves(machine, cap):
    machine.install_15()
    machine.cards(cap)
    assert afm._hub_row(_entry())["installed"] is True
    assert afm.installed_default_music_model() == ACE15


def test_an_environment_built_before_a_swap_to_a_gtx_10_card_is_never_the_default(machine):
    machine.install_15()
    machine.cards(PASCAL)
    row = afm._hub_row(_entry())
    assert row["installed"] is False
    assert row["missing_files"] == [f"{CATALOG['environment']} (Python environment)"]
    assert "6.1" in row["environment_note"]
    assert afm.installed_default_music_model() != ACE15
    assert afm.default_music_model([]) == afm.MUSIC_CATALOG_DEFAULT != ACE15


def test_the_music_route_gives_the_card_reason(machine, monkeypatch):
    from flask import Flask
    from backend.api import audio_foundry_api as api

    machine.install_15()
    machine.cards(PASCAL)
    forwarded = []
    monkeypatch.setattr(api, "_proxy_generate", lambda path, data: forwarded.append(path) or ({"ok": True}, 202))
    app = Flask(__name__)
    app.config.update({"TESTING": True})
    app.register_blueprint(api.audio_foundry_bp)
    res = app.test_client().post("/api/audio-foundry/generate/music", json={"style_prompt": "x", "model": ACE15})
    body = res.get_json()
    assert res.status_code == 400 and forwarded == []
    assert body["needs_install"] == ACE15 and "7.0 or newer" in body["error"]
    # Naming no model goes to the catalog default, which the sidecar runs as it is.
    res = app.test_client().post("/api/audio-foundry/generate/music", json={"style_prompt": "x"})
    assert res.status_code == 202 and forwarded == ["/generate/music"]


# ---- setup_music15.sh, in bash --------------------------------------------------------

@pytest.fixture
def setup_run(tmp_path):
    """Run a copy of setup_music15.sh with fake nvidia-smi, git and uv; return (result, calls)."""
    if sys.version_info[:2] != tuple(int(x) for x in CATALOG["source"]["python"].split(".")):
        pytest.skip(f"setup_music15.sh insists on Python {CATALOG['source']['python']}")
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    plugin = root / "plugins" / "audio_foundry"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "backends").mkdir()
    for name in ("setup_music15.sh", "sa3_torch_build.py"):
        shutil.copy2(PLUGIN / "scripts" / name, plugin / "scripts" / name)
    shutil.copy2(CATALOG_PATH, plugin / "backends" / CATALOG_PATH.name)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _fake(bin_dir / "nvidia-smi", 'printf "%s\\n" $FAKE_CAPS\n')
    _fake(bin_dir / "git", """
echo "git $*" >> "$FAKE_LOG"
for a in "$@"; do [ "$a" = clone ] && { mkdir -p "${@: -1}"; exit 0; }; done
[ "$1" = -C ] && [ "$3" = rev-parse ] && echo "$FAKE_COMMIT"
exit 0
""")
    # uv sync leaves a venv whose python passes the environment check (the real check
    # needs torch on a GPU; the bash path up to it is what is under test here).
    _fake(bin_dir / "uv", """
[ "$1" = --version ] && { echo "uv $FAKE_UV_VERSION"; exit 0; }
echo "uv $*" >> "$FAKE_LOG"
if [ "$1" = sync ]; then
  mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
  printf '#!/bin/sh\\ncat >/dev/null\\nexit 0\\n' > "$UV_PROJECT_ENVIRONMENT/bin/python"
  chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python"
fi
exit 0
""")

    def run(caps: str):
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "PYTHON_CMD": sys.executable,
            "UV_BIN": str(bin_dir / "uv"),
            "FAKE_CAPS": caps,
            "FAKE_COMMIT": CATALOG["source"]["commit"],
            "FAKE_UV_VERSION": CATALOG["source"]["uv"],
            "FAKE_LOG": str(log),
        }
        if log.exists():
            log.unlink()
        result = subprocess.run(["bash", str(plugin / "scripts" / "setup_music15.sh")],
                                capture_output=True, text=True, env=env)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    run.marker = root / "plugins" / "audio_foundry" / CATALOG["environment"] / ".acestep15-source"
    return run


def test_setup_refuses_a_gtx_10_card_before_fetching_anything(setup_run):
    result, calls = setup_run(PASCAL)
    assert result.returncode != 0 and calls == []
    failed = [ln for ln in result.stdout.splitlines() if "FAILED:" in ln]
    assert len(failed) == 1 and "7.0 or newer" in failed[0] and "6.1" in failed[0]
    assert not setup_run.marker.exists()


def test_setup_refuses_when_any_card_is_below_the_floor(setup_run):
    result, calls = setup_run(f"{ADA} {PASCAL}")
    assert result.returncode != 0 and calls == []


@pytest.mark.parametrize("cap", SERVED)
def test_setup_builds_on_a_card_the_lock_serves(setup_run, cap):
    result, calls = setup_run(cap)
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls[0].startswith("git ") and "clone" in calls[0]
    assert any(c.startswith("uv sync ") and "--frozen" in c for c in calls)
    assert setup_run.marker.read_text().strip() == CATALOG["source"]["commit"]
