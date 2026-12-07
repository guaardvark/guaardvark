"""ACE-Step 1.5 on AMD cards: a ROCm torch build in its catalog.

ACE-Step 1.5 builds its own environment from the upstream uv.lock, whose torch is a CUDA
build. On an AMD card the catalog's ROCm build replaces the lock's torch, its CUDA-only
triton and NVIDIA libraries with pinned ROCm wheels (sha256 checked). Stable Audio 3
Medium has no ROCm build (it needs flash-attention); on an AMD card it is refused plainly. The AMD card is read
from the ROCm driver's topology (/sys/class/kfd), not nvidia-smi; only the card models
render on (cuda:0) has to be served, because an integrated GPU often sits beside it.
nvidia-smi, git, uv and the topology are faked; no GPU, network or download.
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

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "audio_foundry"
ACE_PATH = PLUGIN / "backends" / "acestep15_files.json"
SA3_PATH = PLUGIN / "backends" / "stable_audio3_files.json"
ACE = json.loads(ACE_PATH.read_text())
SA3 = json.loads(SA3_PATH.read_text())

_spec = importlib.util.spec_from_file_location("torch_build_rocm_test", PLUGIN / "scripts" / "sa3_torch_build.py")
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)

# The machine this was written on: a 7900 XTX (gfx1100) and the Radeon 780M of its
# processor (gfx1103); node 0 is the CPU.
XTX_AND_780M = {"0": 0, "1": 110000, "2": 110003}
# A card no ROCm wheel here carries kernels for (RX 5700, gfx1010).
UNSERVED = {"0": 0, "1": 100100}


def _kfd(tmp_path: Path, nodes: dict[str, int]) -> Path:
    root = tmp_path / "kfd"
    for node, version in nodes.items():
        (root / node).mkdir(parents=True)
        (root / node / "properties").write_text(
            f"cpu_cores_count 0\ngfx_target_version {version}\nvendor_id 4098\n")
    return root


def _rocm(cat: dict) -> dict:
    return next(b for b in tb.builds(cat) if b.get("platform") == "rocm")


# ---- reading the AMD card ---------------------------------------------------------------

def test_the_render_card_is_the_first_gpu_the_driver_lists(tmp_path):
    assert tb.amd_render_card(str(_kfd(tmp_path, XTX_AND_780M)), environ={}) == "gfx1100"


def test_hip_visible_devices_picks_the_render_card(tmp_path):
    nodes = str(_kfd(tmp_path, XTX_AND_780M))
    assert tb.amd_render_card(nodes, environ={"HIP_VISIBLE_DEVICES": "1"}) == "gfx1103"
    assert tb.amd_render_card(nodes, environ={"ROCR_VISIBLE_DEVICES": "0,1"}) == "gfx1100"


# What torch 2.14.1+rocm7.2 reported as its device 0 on a 7900 XTX beside a 780M,
# with these variables set (2026-12-02).
MEASURED = [
    ({}, "gfx1100"),
    ({"CUDA_VISIBLE_DEVICES": "1"}, "gfx1103"),
    ({"HIP_VISIBLE_DEVICES": "1"}, "gfx1103"),
    ({"ROCR_VISIBLE_DEVICES": "1"}, "gfx1103"),
    ({"HIP_VISIBLE_DEVICES": "0", "CUDA_VISIBLE_DEVICES": "1"}, "gfx1100"),
    ({"ROCR_VISIBLE_DEVICES": "1", "HIP_VISIBLE_DEVICES": "0"}, "gfx1103"),
    ({"ROCR_VISIBLE_DEVICES": "1,0", "CUDA_VISIBLE_DEVICES": "1"}, "gfx1100"),
    ({"ROCR_VISIBLE_DEVICES": "1,0"}, "gfx1103"),
    ({"CUDA_VISIBLE_DEVICES": ""}, None),
]


@pytest.mark.parametrize("environ,card", MEASURED)
def test_the_render_card_follows_the_visibility_variables_as_torch_does(tmp_path, environ, card):
    assert tb.amd_render_card(str(_kfd(tmp_path, XTX_AND_780M)), environ=environ) == card


def test_a_lock_package_listed_twice_is_skipped_once():
    skip = _rocm(ACE)["skip"]
    assert len(skip) == len(set(skip))


def test_the_version_is_decimal_with_hex_minor_and_stepping(tmp_path):
    assert tb.amd_render_card(str(_kfd(tmp_path, {"0": 0, "1": 90010})), environ={}) == "gfx90a"


def test_no_driver_or_only_a_cpu_node_is_no_card(tmp_path):
    assert tb.amd_render_card(str(tmp_path / "absent"), environ={}) is None
    assert tb.amd_render_card(str(_kfd(tmp_path, {"0": 0})), environ={}) is None


def test_nvidia_cards_win_and_the_amd_card_is_the_fallback(tmp_path):
    nodes = str(_kfd(tmp_path, XTX_AND_780M))
    smi = tmp_path / "nvidia-smi"
    smi.write_text("#!/bin/sh\necho 8.9\n")
    smi.chmod(0o755)
    # environ={}: the visibility variables of the test run (CI sets CUDA_VISIBLE_DEVICES="")
    # must not decide which card this test sees.
    assert tb.gpu_caps(str(smi), kfd_nodes=nodes, environ={}) == [(8, 9)]
    assert tb.gpu_caps(str(tmp_path / "no-nvidia-smi"), kfd_nodes=nodes, environ={}) == ["gfx1100"]
    assert tb.gpu_caps(str(tmp_path / "no-nvidia-smi"), kfd_nodes=str(tmp_path / "none"), environ={}) == []
    # And the variables still count when they are passed.
    assert tb.gpu_caps(str(tmp_path / "no-nvidia-smi"), kfd_nodes=nodes,
                       environ={"CUDA_VISIBLE_DEVICES": ""}) == []


# ---- choosing a build -------------------------------------------------------------------

def test_an_amd_card_gets_the_rocm_build_and_nvidia_cards_keep_theirs():
    cat = ACE
    assert tb.choose(cat, ["gfx1100"])["channel"] == _rocm(cat)["channel"]
    assert tb.choose(cat, [(8, 9)])["channel"] == tb.lock_build(cat)["channel"]


def test_a_rocm_kernel_serves_only_its_own_target():
    cat = ACE
    assert tb.serves(_rocm(cat)["arch_list"], "gfx1100")
    assert not tb.serves(_rocm(cat)["arch_list"], "gfx1010")
    assert not tb.serves(tb.lock_build(cat)["arch_list"], "gfx1100")
    assert tb.choose(cat, ["gfx1010"]) is None


def test_the_refusal_names_the_amd_target_not_a_compute_capability():
    text = tb.refusal(ACE, "ACE-Step 1.5", ["gfx1010"])
    assert text.endswith("the graphics card in this machine is gfx1010.")
    assert "AMD" in text and ACE["torch"]["instead"]["text"] not in text
    assert "compute capability 6.1" in tb.refusal(ACE, "ACE-Step 1.5", [(6, 1)])


def test_the_cli_takes_gfx_targets_like_capabilities(tmp_path):
    out = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "sa3_torch_build.py"),
                          "choose", str(ACE_PATH), "gfx1100"], capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip() == _rocm(ACE)["channel"]


# ---- the ROCm builds in the catalogs ----------------------------------------------------

@pytest.mark.parametrize("cat", [ACE, SA3], ids=["ace-step-1.5", "stable-audio-3"])
def test_the_rocm_build_pins_every_wheel_by_hash_and_leaves_out_the_cuda_ones(cat):
    b = _rocm(cat)
    names = [p["name"] for p in b["packages"]]
    assert "torch" in names and len(set(names)) == len(names)
    for p in b["packages"]:
        assert p["url"].startswith("https://download-r2.pytorch.org/whl/")
        assert re.fullmatch(r"[0-9a-f]{64}", p["sha256"])
    torch_url = next(p["url"] for p in b["packages"] if p["name"] == "torch")
    assert f"torch-{cat['torch']['version']}%2B{b['channel']}-cp312" in torch_url
    assert "triton" in b["skip"] and all(n.startswith(("nvidia-", "cuda-")) or n == "triton" for n in b["skip"])
    assert not set(b["skip"]) & set(names)
    assert tb.skip_names(b) == names + b["skip"]


def test_the_lock_builds_still_leave_nothing_out():
    for cat in (ACE, SA3):
        assert tb.skip_names(tb.lock_build(cat)) == []


def test_stable_audio_3_gets_its_rocm_build_on_an_rx_7900_and_refuses_a_780m(monkeypatch):
    assert tb.choose(SA3, ["gfx1100"])["channel"] == "rocm6.3"
    assert tb.choose(SA3, ["gfx1103"]) is None
    # The ROCm build leaves flash-attention out: its ROCm backend ignores window_size.
    assert not tb.uses_flash_attn(_rocm(SA3))
    assert all(tb.uses_flash_attn(b) for b in tb.builds(SA3) if b.get("platform") != "rocm")
    from backend.services import audio_foundry_models as afm
    entry = next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == "stable-audio-3-medium")
    monkeypatch.setattr(afm, "_gpu_caps", lambda: ["gfx1100"])
    assert afm.card_refusal(entry) is None
    monkeypatch.setattr(afm, "_gpu_caps", lambda: ["gfx1103"])
    assert afm.card_refusal(entry) == (
        "Stable Audio 3 Medium has no build for the graphics card in this machine (gfx1103).")


# ---- the environment script on an AMD card ---------------------------------------------

def _fake(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


@pytest.fixture
def setup_run(tmp_path):
    """Run a copy of an environment script with no NVIDIA driver, a faked ROCm topology,
    fake git and uv; return (result, calls)."""
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    plugin = root / "plugins" / "audio_foundry"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "backends").mkdir()
    for name in ("setup_music15.sh", "setup_sa3.sh", "sa3_torch_build.py"):
        shutil.copy2(PLUGIN / "scripts" / name, plugin / "scripts" / name)
    for path in (ACE_PATH, SA3_PATH):
        shutil.copy2(path, plugin / "backends" / path.name)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    # A machine without the NVIDIA driver: nvidia-smi is not there.
    _fake(bin_dir / "nvidia-smi", "exit 127\n")
    _fake(bin_dir / "git", """
echo "git $*" >> "$FAKE_LOG"
case "$1" in
  init) mkdir -p "${@: -1}"; exit 0 ;;
  clone) mkdir -p "${@: -1}"; exit 0 ;;
esac
for a in "$@"; do [ "$a" = clone ] && { mkdir -p "${@: -1}"; exit 0; }; done
[ "$1" = -C ] && [ "$3" = rev-parse ] && echo "$FAKE_COMMIT"
exit 0
""")
    _fake(bin_dir / "uv", """
[ "$1" = --version ] && { echo "uv $FAKE_UV_VERSION"; exit 0; }
echo "uv $*" >> "$FAKE_LOG"
if [ "$1" = sync ]; then
  mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
  printf '#!/bin/sh\\ncat >/dev/null\\nexit 0\\n' > "$UV_PROJECT_ENVIRONMENT/bin/python"
  chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python"
fi
prev=""
for a in "$@"; do [ "$prev" = -r ] && sed 's/^/  req: /' "$a" >> "$FAKE_LOG"; prev="$a"; done
if [ "$1 $2" = "pip check" ] && [ -n "$FAKE_CHECK" ]; then printf '%s\n' "$FAKE_CHECK"; exit 1; fi
exit 0
""")

    def run(script: str, cat: dict, nodes: dict[str, int] | None, check: str = ""):
        kfd = _kfd(tmp_path / script, nodes) if nodes else tmp_path / "no-kfd"
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "PYTHON_CMD": sys.executable,
            "UV_BIN": str(bin_dir / "uv"),
            "GUAARDVARK_KFD_NODES": str(kfd),
            "FAKE_COMMIT": cat["source"]["commit"],
            "FAKE_UV_VERSION": cat["source"]["uv"],
            "FAKE_LOG": str(log),
            "FAKE_CHECK": check,
        }
        if log.exists():
            log.unlink()
        result = subprocess.run(["bash", str(plugin / "scripts" / script)], capture_output=True, text=True, env=env)
        calls = log.read_text().splitlines() if log.exists() else []
        calls = [c.replace(str(root), "<repo>").replace(sys.executable, "<py>") for c in calls]
        return result, calls

    run.root = root
    return run


def _needs_python(cat):
    if sys.version_info[:2] != tuple(int(x) for x in cat["source"]["python"].split(".")):
        pytest.skip(f"the script insists on Python {cat['source']['python']}")


# What `uv pip check` printed in the built ACE-Step 1.5 environment (2026-12-01): ace-step's
# own metadata pins the lock's torch with its +cu128 label.
ACE_LABEL_PINS = "\n".join([
    "Checked 124 packages in 3ms",
    "Found 3 incompatibilities",
    "The package `ace-step` requires `torch==2.10.0+cu128 ; platform_machine == 'x86_64' and sys_platform == 'linux'`, but `2.10.0+rocm7.1` is installed",
    "The package `ace-step` requires `torchaudio==2.10.0+cu128 ; platform_machine == 'x86_64' and sys_platform == 'linux'`, but `2.10.0+rocm7.1` is installed",
    "The package `ace-step` requires `torchvision==0.25.0+cu128 ; platform_machine == 'x86_64' and sys_platform == 'linux'`, but `0.25.0+rocm7.1` is installed",
])


def test_a_pin_on_the_locks_torch_label_is_the_only_mismatch_accepted():
    b = _rocm(ACE)
    assert tb.check_problems(b, ACE_LABEL_PINS) == []
    other = "The package `foo` requires `numpy==2.0`, but `1.26.4` is installed"
    assert tb.check_problems(b, ACE_LABEL_PINS + "\n" + other) == [other]
    older = "The package `ace-step` requires `torch==2.9.0+cu128`, but `2.10.0+rocm7.1` is installed"
    assert tb.check_problems(b, older) == [older]
    cuda = ACE_LABEL_PINS.replace("+rocm7.1", "+cu126")
    assert len(tb.check_problems(b, cuda)) == 3


def test_ace_step_15_on_an_amd_card_installs_the_rocm_wheels_in_place_of_the_locks(setup_run):
    _needs_python(ACE)
    result, calls = setup_run("setup_music15.sh", ACE, XTX_AND_780M, check=ACE_LABEL_PINS)
    assert result.returncode == 0, result.stdout + result.stderr
    b = _rocm(ACE)
    venv_py = f"<repo>/plugins/audio_foundry/{ACE['environment']}/bin/python"
    uv = [c for c in calls if c.startswith("uv ")]
    sync = next(c for c in uv if c.startswith("uv sync"))
    assert sync.endswith("".join(f" --no-install-package {n}" for n in tb.skip_names(b)))
    assert uv[-2] == (f"uv pip install --python {venv_py} --no-deps --require-hashes "
                      f"-r <repo>/data/cache/acestep15-build/torch-{b['channel']}.txt")
    assert uv[-1] == f"uv pip check --python {venv_py}"
    reqs = [c[len("  req: "):] for c in calls if c.startswith("  req:")]
    assert reqs == tb.requirements(b).splitlines()
    assert f"with torch {b['channel']}" in result.stdout
    assert "Accepted: the lock pins the same torch version under its own label" in result.stdout
    marker = setup_run.root / "plugins" / "audio_foundry" / ACE["environment"] / ".acestep15-source"
    assert marker.read_text() == tb.marker(ACE, b["channel"])


def test_any_other_mismatch_still_fails_the_build(setup_run):
    _needs_python(ACE)
    other = "The package `foo` requires `numpy==2.0`, but `1.26.4` is installed"
    result, _ = setup_run("setup_music15.sh", ACE, XTX_AND_780M, check=ACE_LABEL_PINS + "\n" + other)
    assert result.returncode != 0
    assert "FAILED: the environment's dependencies do not agree" in result.stdout


def test_stable_audio_3_on_an_amd_card_installs_the_rocm_wheels_and_no_flash_attention(setup_run):
    _needs_python(SA3)
    result, calls = setup_run("setup_sa3.sh", SA3, XTX_AND_780M)
    assert result.returncode == 0, result.stdout + result.stderr
    b = _rocm(SA3)
    venv_py = f"<repo>/plugins/audio_foundry/{SA3['environment']}/bin/python"
    uv = [c for c in calls if c.startswith("uv ")]
    assert uv[0].startswith("uv sync") and uv[0].endswith(
        "".join(f" --no-install-package {n}" for n in tb.skip_names(b)))
    assert uv[1:] == [
        f"uv pip install --python {venv_py} --no-deps --require-hashes "
        f"-r <repo>/data/cache/sa3-build/torch-{b['channel']}.txt",
        f"uv pip check --python {venv_py}",
    ]
    reqs = [c[len("  req: "):] for c in calls if c.startswith("  req:")]
    assert reqs == tb.requirements(b).splitlines()
    assert "flash-attn" not in "\n".join(calls)
    assert f"No flash-attention for torch {b['channel']}" in result.stdout
    marker = setup_run.root / "plugins" / "audio_foundry" / SA3["environment"] / SA3["environment_marker"]
    assert marker.read_text() == tb.marker(SA3, b["channel"])


@pytest.mark.parametrize("script,cat", [("setup_music15.sh", ACE), ("setup_sa3.sh", SA3)],
                         ids=["ace-step-1.5", "stable-audio-3"])
def test_an_amd_card_no_build_serves_is_refused_before_anything_is_fetched(setup_run, script, cat):
    _needs_python(cat)
    result, calls = setup_run(script, cat, UNSERVED)
    assert result.returncode != 0 and calls == []
    assert "FAILED" in result.stdout and "gfx1010" in result.stdout


@pytest.mark.parametrize("script,cat", [("setup_music15.sh", ACE), ("setup_sa3.sh", SA3)],
                         ids=["ace-step-1.5", "stable-audio-3"])
def test_no_gpu_at_all_is_refused_with_both_vendors_named(setup_run, script, cat):
    _needs_python(cat)
    result, calls = setup_run(script, cat, None)
    assert result.returncode != 0 and calls == []
    assert "NVIDIA or AMD" in result.stdout


# ---- reading the environment back -------------------------------------------------------

def _sidecar_acestep15(monkeypatch, plugin_root: Path):
    sys.path.insert(0, str(PLUGIN))
    try:
        from backends import music_gen_acestep15 as m
    finally:
        sys.path.remove(str(PLUGIN))
    monkeypatch.setattr(m, "_PLUGIN_ROOT", plugin_root)
    return m


def test_the_sidecar_reads_a_rocm_marker_as_built_from_the_pinned_commit(tmp_path, monkeypatch):
    m = _sidecar_acestep15(monkeypatch, tmp_path)
    venv = tmp_path / ACE["environment"]
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    (venv / m.ENV_MARKER).write_text(tb.marker(ACE, _rocm(ACE)["channel"]))
    assert m.environment_ready(ACE)

    module = m._torch_build()
    monkeypatch.setattr(m, "_torch_build", lambda: module)
    monkeypatch.setattr(module, "gpu_caps", lambda: ["gfx1100"])
    assert m.environment_card_note(ACE) is None
    monkeypatch.setattr(module, "gpu_caps", lambda: [(8, 9)])
    assert "reinstall" in m.environment_card_note(ACE)


def test_the_backend_refuses_an_amd_card_no_build_serves(monkeypatch):
    from backend.services import audio_foundry_models as afm
    entry = next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == "ace-step-1.5")
    monkeypatch.setattr(afm, "_gpu_caps", lambda: ["gfx1100"])
    assert afm.card_refusal(entry) is None
    monkeypatch.setattr(afm, "_gpu_caps", lambda: ["gfx1010"])
    assert "gfx1010" in afm.card_refusal(entry)
