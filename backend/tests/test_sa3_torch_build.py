"""Stable Audio 3's environment gets the torch build the card has kernels for.

stable-audio-3 pins torch 2.7.1 and its uv.lock records the CUDA 12.6 build, compiled
for sm_50..sm_90 only, so an RTX 50 card (sm_120) cannot run it. setup_sa3.sh keeps the
lock's build for every card it serves and installs the hash-pinned CUDA 12.8 build of
the same torch for the rest. The choice is tested in Python; the script itself runs in
bash against a copy of the plugin with git, uv and nvidia-smi faked, so nothing is
fetched, built or run on a GPU.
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
CATALOG_PATH = PLUGIN / "backends" / "stable_audio3_files.json"
CATALOG = json.loads(CATALOG_PATH.read_text())

_spec = importlib.util.spec_from_file_location("sa3_torch_build", PLUGIN / "scripts" / "sa3_torch_build.py")
tb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tb)


def _channel(*caps: str) -> str | None:
    chosen = tb.choose(CATALOG, [tb.parse_cap(c) for c in caps])
    return chosen and chosen["channel"]


# ---- the choice ---------------------------------------------------------------------

@pytest.mark.parametrize("cap", ["7.5", "8.0", "8.6", "8.7", "8.9", "9.0"])
def test_cards_the_lock_serves_keep_the_lock_build(cap):
    assert _channel(cap) == "cu126"


@pytest.mark.parametrize("cap", ["10.0", "12.0"])
def test_blackwell_gets_the_cuda_12_8_build(cap):
    assert _channel(cap) == "cu128"


def test_one_build_has_to_serve_every_card():
    assert _channel("8.9", "12.0") == "cu128"
    assert _channel("8.6", "8.9") == "cu126"


def test_no_capability_known_keeps_the_lock_build():
    assert _channel() == "cu126"


def test_a_card_no_build_serves_is_refused():
    assert _channel("13.0") is None
    assert _channel("12.0", "13.0") is None


def test_kernels_run_up_a_minor_version_never_across_a_major():
    assert tb.serves(["sm_86"], (8, 9))
    assert not tb.serves(["sm_89"], (8, 6))
    assert not tb.serves(["sm_90"], (10, 0))
    assert tb.serves(["sm_90a"], (9, 0))
    assert tb.serves(["sm_100"], (10, 3)) and tb.serves(["sm_120"], (12, 0))
    assert not tb.serves(["compute_90"], (9, 0))


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(PLUGIN / "scripts" / "sa3_torch_build.py"), *args],
                          capture_output=True, text=True)


def test_the_cli_ignores_what_nvidia_smi_prints_for_an_unknown_capability():
    assert _cli("choose", str(CATALOG_PATH), "[N/A]").stdout.strip() == "cu126"
    assert _cli("choose", str(CATALOG_PATH), "[N/A]", "12.0").stdout.strip() == "cu128"
    refused = _cli("choose", str(CATALOG_PATH), "13.0")
    assert refused.returncode == 2 and "13.0" in refused.stderr and refused.stdout == ""


# ---- the marker: which build an environment holds ------------------------------------

def test_the_marker_records_the_commit_the_build_and_its_architectures():
    text = _cli("marker", str(CATALOG_PATH), "cu128").stdout
    lines = text.splitlines()
    assert lines[0] == CATALOG["source"]["commit"]
    assert lines[1] == f"torch {CATALOG['torch']['version']}+cu128"
    assert lines[2] == "arch " + " ".join(tb.build(CATALOG, "cu128")["arch_list"])
    record = tb.read_marker(text)
    assert record["commit"] == CATALOG["source"]["commit"]
    assert record["arch_list"] == tb.build(CATALOG, "cu128")["arch_list"]


def test_a_marker_from_before_the_choice_counts_as_the_lock_build():
    record = tb.read_marker(CATALOG["source"]["commit"] + "\n")
    assert record == {"commit": CATALOG["source"]["commit"], "torch": None, "arch_list": None}
    assert tb.installed_arch(CATALOG, record) == tb.build(CATALOG, "cu126")["arch_list"]
    assert tb.read_marker("")["commit"] == ""


def _record(channel: str | None) -> dict:
    return tb.read_marker(tb.marker(CATALOG, channel) if channel else CATALOG["source"]["commit"])


@pytest.mark.parametrize("channel", [None, "cu126", "cu128"])
def test_a_build_that_serves_the_cards_fits(channel):
    assert tb.card_fit(CATALOG, _record(channel), [(8, 9)]) is None
    assert tb.card_fit(CATALOG, _record(channel), []) is None, "no card known: nothing to say"


@pytest.mark.parametrize("channel", [None, "cu126"])
def test_a_lock_build_on_a_card_swapped_for_an_rtx_50_needs_a_reinstall(channel):
    assert tb.card_fit(CATALOG, _record(channel), [(12, 0)]) == "other_card"
    assert tb.card_fit(CATALOG, _record(channel), [(8, 9), (12, 0)]) == "other_card"
    assert tb.card_fit(CATALOG, _record("cu128"), [(12, 0)]) is None


def test_a_card_no_build_serves_is_unsupported_not_a_reinstall():
    assert tb.card_fit(CATALOG, _record("cu128"), [(13, 0)]) == "unsupported"
    assert tb.card_fit(CATALOG, _record(None), [(13, 0)]) == "unsupported"


def test_gpu_caps_reads_every_card_and_nothing_it_cannot_parse(tmp_path):
    smi = tmp_path / "nvidia-smi"
    _fake(smi, 'printf "8.9\\n[N/A]\\n12.0\\n"\n')
    assert tb.gpu_caps(str(smi)) == [(8, 9), (12, 0)]
    _fake(smi, "exit 9\n")
    assert tb.gpu_caps(str(smi)) == []
    assert tb.gpu_caps(str(tmp_path / "absent")) == []


# ---- the data -----------------------------------------------------------------------

def test_the_lock_build_comes_first_and_installs_nothing_of_its_own():
    first = CATALOG["torch"]["builds"][0]
    assert first["channel"] == "cu126" and "packages" not in first
    assert _cli("skip", str(CATALOG_PATH), "cu126").stdout.strip() == ""
    assert _cli("requirements", str(CATALOG_PATH), "cu126").stdout == ""


def test_every_build_records_its_architectures_and_when_they_were_measured():
    for b in CATALOG["torch"]["builds"]:
        # CUDA builds list sm_ architectures, the ROCm build gfx targets.
        arch = r"gfx[0-9a-f]+" if b.get("platform") == "rocm" else r"sm_\d+"
        assert b["arch_list"] and all(re.fullmatch(arch, a) for a in b["arch_list"])
        assert re.match(r"\d{4}-\d{2}-\d{2}", b["measured"])


def test_only_the_rocm_build_goes_without_flash_attention():
    for b in CATALOG["torch"]["builds"]:
        want = "no" if b.get("platform") == "rocm" else "yes"
        assert tb.uses_flash_attn(b) is (want == "yes")
        assert _cli("flash-attn", str(CATALOG_PATH), b["channel"]).stdout.strip() == want


def test_the_cuda_12_8_build_pins_torch_and_its_cuda_libraries_by_hash():
    b = tb.build(CATALOG, "cu128")
    names = [p["name"] for p in b["packages"]]
    assert len(names) == len(set(names))
    assert {"torch", "torchaudio", "nvidia-cudnn-cu12", "nvidia-cublas-cu12"} <= set(names)
    version = CATALOG["torch"]["version"]
    for p in b["packages"]:
        assert re.fullmatch(r"[0-9a-f]{64}", p["sha256"]) and p["url"].startswith("https://")
        assert p["url"].endswith(".whl")
        assert "cp312-cp312-manylinux" in p["url"] or "py3-none-manylinux" in p["url"]
    for name in ("torch", "torchaudio"):
        url = next(p["url"] for p in b["packages"] if p["name"] == name)
        assert f"{name}-{version}%2Bcu128-" in url
    lines = _cli("requirements", str(CATALOG_PATH), "cu128").stdout.splitlines()
    assert len(lines) == len(names)
    assert all(re.fullmatch(r"\S+ @ https://\S+\.whl --hash=sha256:[0-9a-f]{64}", line) for line in lines)


def test_flash_attention_has_kernels_for_every_card_a_build_is_chosen_for():
    fa = CATALOG["flash_attn"]
    for cap in ("8.0", "8.6", "8.9", "9.0", "10.0", "12.0"):
        assert tb.serves(fa["arch_list"], tb.parse_cap(cap)), cap


# ---- setup_sa3.sh, in bash --------------------------------------------------------

def _fake(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


@pytest.fixture
def setup_run(tmp_path):
    """Run a copy of setup_sa3.sh with fake git, uv and nvidia-smi; return (result, uv calls)."""
    if sys.version_info[:2] != tuple(int(x) for x in CATALOG["source"]["python"].split(".")):
        pytest.skip(f"setup_sa3.sh insists on Python {CATALOG['source']['python']}")
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    plugin = root / "plugins" / "audio_foundry"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "backends").mkdir()
    for name in ("setup_sa3.sh", "sa3_torch_build.py"):
        shutil.copy2(PLUGIN / "scripts" / name, plugin / "scripts" / name)
    shutil.copy2(CATALOG_PATH, plugin / "backends" / CATALOG_PATH.name)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    _fake(bin_dir / "nvidia-smi", 'printf "%s\\n" $FAKE_CAPS\n')
    _fake(bin_dir / "git", """
case "$1" in
  init) mkdir -p "${@: -1}" ;;
  -C) [ "$3" = rev-parse ] && echo "$FAKE_COMMIT" ;;
esac
exit 0
""")
    # uv: log every call; sync leaves a venv whose python passes the environment check;
    # a -r file is copied into the log so the test sees what would be installed.
    _fake(bin_dir / "uv", """
[ "$1" = --version ] && { echo "uv $FAKE_UV_VERSION"; exit 0; }
echo "$*" >> "$FAKE_UV_LOG"
if [ "$1" = sync ]; then
  mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
  printf '#!/bin/sh\\ncat >/dev/null\\nexit 0\\n' > "$UV_PROJECT_ENVIRONMENT/bin/python"
  chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python"
fi
prev=""
for a in "$@"; do [ "$prev" = -r ] && sed 's/^/  req: /' "$a" >> "$FAKE_UV_LOG"; prev="$a"; done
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
            "FAKE_UV_LOG": str(log),
        }
        if log.exists():
            log.unlink()
        result = subprocess.run(["bash", str(plugin / "scripts" / "setup_sa3.sh")],
                                capture_output=True, text=True, env=env)
        calls = log.read_text().splitlines() if log.exists() else []
        # Paths differ per run; compare the shape.
        calls = [c.replace(str(root), "<repo>").replace(sys.executable, "<py>") for c in calls]
        return result, calls

    run.marker = lambda: (root / MARKER).read_text()
    return run


SYNC = ("sync --project <repo>/data/cache/sa3-build/src --frozen --no-dev --no-editable --python <py>")
VENV_PY = "<repo>/plugins/audio_foundry/venv-sa3/bin/python"
FLASH = f"pip install --python {VENV_PY} --no-deps --require-hashes -r <repo>/data/cache/sa3-build/flash-attn.txt"


MARKER = Path("plugins/audio_foundry") / CATALOG["environment"] / CATALOG["environment_marker"]


def test_a_card_the_lock_serves_is_built_exactly_as_before(setup_run):
    result, calls = setup_run("8.9")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [c for c in calls if not c.startswith("  req:")] == [SYNC, FLASH]
    assert "with torch cu126" in result.stdout
    assert setup_run.marker() == tb.marker(CATALOG, "cu126")


def test_an_rtx_50_card_gets_the_pinned_cuda_12_8_wheels(setup_run):
    result, calls = setup_run("12.0")
    assert result.returncode == 0, result.stdout + result.stderr
    names = [p["name"] for p in tb.build(CATALOG, "cu128")["packages"]]
    commands = [c for c in calls if not c.startswith("  req:")]
    assert commands[0] == SYNC + "".join(f" --no-install-package {n}" for n in names)
    assert commands[1] == (f"pip install --python {VENV_PY} --no-deps --require-hashes "
                           "-r <repo>/data/cache/sa3-build/torch-cu128.txt")
    assert commands[2] == f"pip check --python {VENV_PY}"
    assert commands[3] == FLASH and len(commands) == 4
    reqs = [c[len("  req: "):] for c in calls if c.startswith("  req:")]
    assert reqs[:len(names)] == tb.requirements(tb.build(CATALOG, "cu128")).splitlines()
    assert "with torch cu128" in result.stdout
    assert setup_run.marker() == tb.marker(CATALOG, "cu128")


def test_a_card_no_build_serves_is_refused_before_anything_is_fetched(setup_run):
    result, calls = setup_run("13.0")
    assert result.returncode != 0 and calls == []
    assert "FAILED" in result.stdout and "13.0" in result.stdout
