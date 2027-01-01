"""Shell helpers the native install runs on a fresh machine.

Each test runs the real script with bash. Only the system commands the
script calls (sudo, apt-get) are replaced, by stubs placed first on PATH.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
APT_SH = REPO / "scripts" / "lib" / "apt_install.sh"
UI_SH = REPO / "scripts" / "lib" / "terminal_ui.sh"
VERIFY_SH = REPO / "scripts" / "verify_gpu_stack.sh"
DETECTOR = REPO / "backend" / "services" / "hardware_detector.py"


def _bash(script: str, env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged.pop("_GV_APT_REFRESHED", None)
    if env:
        merged.update(env)
    return subprocess.run(["bash", "-c", script], cwd=str(cwd or REPO), env=merged,
                          text=True, capture_output=True, timeout=30)


def _stub_bin(tmp_path: Path, lists_present: bool) -> tuple[Path, Path]:
    """sudo runs its arguments; apt-get logs each call and finds packages only
    once `apt-get update` has run (or when the lists were there already)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "apt-calls.log"
    lists = tmp_path / "lists-ready"
    if lists_present:
        lists.touch()
    (bin_dir / "sudo").write_text('#!/bin/bash\nexec "$@"\n')
    (bin_dir / "apt-get").write_text(textwrap.dedent(f"""\
        #!/bin/bash
        echo "$*" >> "{calls}"
        case "$1" in
          update) touch "{lists}"; exit 0 ;;
          install) [ -e "{lists}" ] && exit 0
                   echo "E: Unable to locate package ${{@: -1}}" >&2; exit 100 ;;
        esac
        exit 1
        """))
    for f in ("sudo", "apt-get"):
        (bin_dir / f).chmod(0o755)
    return bin_dir, calls


def test_apt_install_refreshes_empty_lists_once_and_retries(tmp_path):
    bin_dir, calls = _stub_bin(tmp_path, lists_present=False)
    r = _bash(f'. "{APT_SH}"; gv_apt_install zstd && gv_apt_install postgresql-16-pgvector',
              env={"PATH": f"{bin_dir}:{os.environ['PATH']}"})
    assert r.returncode == 0, r.stderr
    assert calls.read_text().splitlines() == [
        "install -y zstd", "update -qq", "install -y zstd",
        "install -y postgresql-16-pgvector",
    ]


def test_apt_install_does_not_refresh_when_lists_are_present(tmp_path):
    bin_dir, calls = _stub_bin(tmp_path, lists_present=True)
    r = _bash(f'. "{APT_SH}"; gv_apt_install zstd', env={"PATH": f"{bin_dir}:{os.environ['PATH']}"})
    assert r.returncode == 0, r.stderr
    assert calls.read_text().splitlines() == ["install -y zstd"]


def test_apt_install_reports_failure_for_a_missing_package(tmp_path):
    bin_dir, calls = _stub_bin(tmp_path, lists_present=False)
    # The refresh does not make an unknown package appear: the stub keeps failing.
    (bin_dir / "apt-get").write_text(f'#!/bin/bash\necho "$*" >> "{calls}"\n[ "$1" = update ] && exit 0\nexit 100\n')
    r = _bash(f'. "{APT_SH}"; gv_apt_install no-such-pkg; echo "rc=$?"; gv_apt_install other; echo "rc=$?"',
              env={"PATH": f"{bin_dir}:{os.environ['PATH']}"})
    assert "rc=100" in r.stdout and r.stdout.count("rc=") == 2
    assert "rc=0" not in r.stdout
    # One refresh per run, not one per package.
    assert calls.read_text().splitlines().count("update -qq") == 1


DETECT_SH = REPO / "scripts" / "platform" / "detect.sh"
LINUX_SH = REPO / "scripts" / "platform" / "linux.sh"


def _node_env(tmp_path: Path, candidate: str) -> tuple[str, Path]:
    """A PATH with no node or npm, where apt offers nodejs `candidate`.
    The ~/.local/node download is the seam replaced: it only records the call."""
    bin_dir = tmp_path / "nodebin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    for tool in ("awk", "true"):
        (bin_dir / tool).symlink_to(shutil.which(tool))
    (bin_dir / "sudo").write_text('#!/bin/bash\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"\n')
    (bin_dir / "apt-get").write_text(f'#!/bin/bash\necho "apt-get $*" >> "{calls}"\nexit 0\n')
    (bin_dir / "apt-cache").write_text(
        f'#!/bin/bash\necho "nodejs:"\necho "  Installed: (none)"\necho "  Candidate: {candidate}"\n')
    for f in ("sudo", "apt-get", "apt-cache"):
        (bin_dir / f).chmod(0o755)
    script = textwrap.dedent(f"""\
        export PATH="{bin_dir}"
        HOME="{tmp_path}"
        vader_info() {{ echo "INFO $*"; }}; vader_warn() {{ echo "WARN $*"; }}
        vader_error() {{ echo "ERROR $*"; }}; vader_success() {{ echo "OK $*"; }}
        . "{DETECT_SH}"
        . "{LINUX_SH}"
        _linux_ensure_node_via_binary() {{ echo "binary" >> "{calls}"; return 0; }}
        ensure_node_npm; echo "rc=$?"
        """)
    return script, calls


def test_node_skips_an_apt_candidate_below_the_floor(tmp_path):
    script, calls = _node_env(tmp_path, "18.19.1+dfsg-6ubuntu5")
    r = _bash(script)
    assert "rc=0" in r.stdout, r.stdout + r.stderr
    log = calls.read_text().splitlines()
    assert not any(line.startswith("apt-get install") for line in log)
    assert log[-1] == "binary"
    assert "ERROR" not in r.stdout
    assert "Node.js 18.19.1" in r.stdout


def test_node_uses_apt_when_it_offers_a_supported_version(tmp_path):
    script, calls = _node_env(tmp_path, "1:22.14.0+dfsg-1")
    r = _bash(script)
    log = calls.read_text().splitlines()
    assert "apt-get install -y nodejs npm" in log


def _ready_card(*args: str) -> str:
    quoted = " ".join(f'"{a}"' for a in args)
    r = _bash(f'. "{UI_SH}"; _VADER_COLOR=0; vader_ready_card {quoted}')
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_ready_card_default_headline_lists_the_studio():
    out = _ready_card("38", "http://localhost:5173", "http://localhost:5000", "", "logs/x.log")
    assert "studio is up" in out
    assert "http://localhost:5173" in out


def test_ready_card_without_a_studio_says_so():
    out = _ready_card("38", "", "http://localhost:5000", "", "logs/x.log", "api is up, studio is not")
    assert "studio is up" not in out
    assert "api is up, studio is not" in out
    assert "5173" not in out


def _verify_tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "backend" / "services").mkdir(parents=True)
    shutil.copy(VERIFY_SH, root / "scripts" / "verify_gpu_stack.sh")
    shutil.copy(DETECTOR, root / "backend" / "services" / "hardware_detector.py")
    return root


def test_verify_gpu_stack_on_a_machine_without_a_gpu(tmp_path):
    root = _verify_tree(tmp_path)
    hw = tmp_path / "hardware.json"
    hw.write_text(json.dumps({"gpu": {"vendor": "none"}}))
    r = _bash(f'bash "{root}/scripts/verify_gpu_stack.sh"', env={"GUAARDVARK_HARDWARE_JSON": str(hw)})
    assert r.returncode == 0
    assert "No GPU found" in r.stdout
    assert "DEGRADED" not in r.stdout and "CUDA" not in r.stdout
    status = json.loads((root / "data" / "gpu_stack_status.json").read_text())
    assert status == {"degraded": False, "cpu_only": True, "components": []}


def test_verify_gpu_stack_still_checks_a_gpu_machine(tmp_path):
    root = _verify_tree(tmp_path)
    hw = tmp_path / "hardware.json"
    hw.write_text(json.dumps({"gpu": {"vendor": "nvidia"}}))
    r = _bash(f'bash "{root}/scripts/verify_gpu_stack.sh"', env={"GUAARDVARK_HARDWARE_JSON": str(hw)})
    assert r.returncode == 0
    assert "No GPU found" not in r.stdout
    assert "GPU stack verification" in r.stdout


START_SH = REPO / "start.sh"


def _npm_cause(tmp_path: Path, debug_log: str, setup_log: str = "") -> str:
    """The real npm_failure_cause from start.sh; npm is stubbed only to name its cache."""
    cache = tmp_path / "npm-cache"
    (cache / "_logs").mkdir(parents=True)
    (cache / "_logs" / "2026-01-01T00_00_00_000Z-debug-0.log").write_text(debug_log)
    (tmp_path / "setup.log").write_text(setup_log)
    bin_dir = tmp_path / "npmbin"
    bin_dir.mkdir()
    (bin_dir / "npm").write_text(f'#!/bin/bash\necho "{cache}"\n')
    (bin_dir / "npm").chmod(0o755)
    r = _bash(textwrap.dedent(f"""\
        export PATH="{bin_dir}:$PATH"
        SETUP_LOG="{tmp_path / 'setup.log'}"
        eval "$(sed -n '/^npm_failure_cause()/,/^}}/p' "{START_SH}")"
        npm_failure_cause
        """))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_npm_cause_names_an_untrusted_certificate(tmp_path):
    log = "http fetch GET https://registry.npmjs.org/x.tgz attempt 3 failed with SELF_SIGNED_CERT_IN_CHAIN\n"
    assert "NODE_EXTRA_CA_CERTS" in _npm_cause(tmp_path, log, "npm error Exit handler never called!\n")


def test_npm_cause_names_a_full_disk(tmp_path):
    assert "disk is full" in _npm_cause(tmp_path, "verbose stack Error: ENOSPC: no space left on device\n")


def test_npm_cause_is_silent_when_unknown(tmp_path):
    assert _npm_cause(tmp_path, "verbose exit 1\n") == ""


def test_board_rows_return_to_column_zero_while_sudo_holds_the_terminal_raw(tmp_path):
    """sudo leaves the terminal raw while its command runs, so a bare newline
    does not return to column 0 and the board staircases across the screen."""
    out = tmp_path / "tty.out"
    r = _bash(f'. "{UI_SH}"; SCRIPT_DIR="{tmp_path}"; _vader_set_mode_start; _VADER_PHASE=4; '
              f'_VADER_LABEL=database; _VADER_ACTIVITY="Installing pgvector"; _vader_status_write; '
              f'_vader_paint_once 9 0 "$_VADER_DIR" "{out}"')
    assert r.returncode == 0, r.stderr
    raw = out.read_bytes()
    assert b"Installing pgvector" in raw
    assert raw.count(b"\n") == raw.count(b"\r\n") > 0
    # Column 0 before moving up over the previous frame.
    assert raw.index(b"\r") < raw.index(b"\x1b[9A")
