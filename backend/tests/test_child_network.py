"""Network Access for the programs Guaardvark starts: backend/utils/child_network.py,
scripts/lib/network_access.sh, and the places that use them."""
import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.utils import child_network as cn
from backend.utils import network_access as na

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "network_access.sh"
PROXY_KEYS = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
              "NO_PROXY", "no_proxy", "PIP_NO_INDEX", "npm_config_offline", "HF_HUB_OFFLINE",
              "TRANSFORMERS_OFFLINE"}


def _bash(script: str, env: dict) -> subprocess.CompletedProcess:
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
    return subprocess.run(["bash", "-c", f'. "{LIB}"; {script}'], capture_output=True, text=True,
                          env={**base, **env}, timeout=30)


# ---- the environment -------------------------------------------------------------------

def test_internet_adds_nothing():
    assert cn.offline_env(na.INTERNET) == {}


@pytest.mark.parametrize("mode", [na.OFF, na.LOCAL])
def test_below_internet_points_every_proxy_at_the_closed_port(mode):
    env = cn.offline_env(mode)
    for name in cn.PROXY_NAMES:
        assert env[name] == env[name.lower()] == cn.CLOSED_PROXY
    assert env["PIP_NO_INDEX"] == "1" and env["npm_config_offline"] == "true"
    assert set(env["NO_PROXY"].split(",")) >= set(cn.LOOPBACK_NO_PROXY)


def test_local_leaves_the_local_network_out_of_the_proxy():
    assert "192.168.0.0/16" not in cn.offline_env(na.OFF)["NO_PROXY"]
    assert "192.168.0.0/16" in cn.offline_env(na.LOCAL)["NO_PROXY"]


def test_child_env_keeps_the_base_and_follows_the_mode():
    env = cn.child_env({"PATH": "/usr/bin", "HTTPS_PROXY": "http://corp:3128"}, mode=na.OFF)
    assert env["PATH"] == "/usr/bin" and env["HTTPS_PROXY"] == cn.CLOSED_PROXY
    assert cn.child_env({"HTTPS_PROXY": "http://corp:3128"}, mode=na.INTERNET)["HTTPS_PROXY"] == "http://corp:3128"


@pytest.mark.parametrize("mode", [na.OFF, na.LOCAL, na.INTERNET])
def test_shell_and_python_give_the_same_environment(mode):
    out = _bash(f"gv_network_offline_env {mode}; env", {}).stdout
    shell = {k: v for k, v in (line.split("=", 1) for line in out.splitlines() if "=" in line) if k in PROXY_KEYS}
    assert shell == cn.offline_env(mode)


@pytest.mark.parametrize("mode", [na.OFF, na.LOCAL])
@pytest.mark.parametrize("needed", [na.LOCAL, na.INTERNET])
def test_shell_refusals_read_as_the_backend_words_them(mode, needed):
    out = _bash(f'gv_network_refusal {mode} {needed} "download the chat model"', {}).stdout.strip()
    assert out == na.blocked_message("", mode, needed, action="download the chat model")


def test_shell_honours_the_pin_without_a_venv(tmp_path):
    r = _bash("gv_network_mode; gv_network_allows local && echo yes",
              {"GV_NETWORK_ROOT": str(tmp_path), "GUAARDVARK_NETWORK_ACCESS_MODE": " Local "})
    assert r.stdout.split() == ["local", "yes"]


def test_shell_reads_off_when_nothing_can_be_read(tmp_path):
    r = _bash("set -euo pipefail; gv_network_mode; gv_may_download x || echo refused",
              {"GV_NETWORK_ROOT": str(tmp_path)})
    assert r.stdout.split() == ["off", "refused"]
    assert "Network Access is off" in r.stderr


# ---- start.sh's rule -------------------------------------------------------------------

def _checkout(tmp_path, stored, finished=True):
    """A stand-in checkout whose venv python answers `stored` as given."""
    py = tmp_path / "backend" / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/bash\n" + ("exit 1\n" if stored is None else f"echo {stored}\n"))
    py.chmod(0o755)
    if finished:
        (tmp_path / "backend" / "venv" / ".guaardvark_bootstrap_ts").write_text("1")
    return tmp_path


@pytest.mark.parametrize("stored,allowed", [("internet", True), ("none", True), ("off", False),
                                            ("local", False), (None, False)])
def test_start_downloads_follow_the_stored_mode(tmp_path, stored, allowed):
    root = _checkout(tmp_path, stored)
    r = _bash("gv_may_download 'the chat model' && echo allowed",
              {"GV_NETWORK_ROOT": str(root), "GV_START_CONTEXT": "1", "DATABASE_URL": "x"})
    assert ("allowed" in r.stdout) is allowed
    if not allowed:
        assert "--allow-downloads" in r.stderr


def test_the_installation_itself_downloads(tmp_path):
    assert "allowed" in _bash("gv_may_download x && echo allowed",
                              {"GV_NETWORK_ROOT": str(tmp_path), "GV_START_CONTEXT": "1"}).stdout
    unfinished = _checkout(tmp_path / "half", "off", finished=False)
    assert "allowed" in _bash("gv_may_download x && echo allowed",
                              {"GV_NETWORK_ROOT": str(unfinished), "GV_START_CONTEXT": "1"}).stdout


def test_allow_downloads_lets_one_start_through(tmp_path):
    root = _checkout(tmp_path, "off")
    r = _bash("gv_may_download x && echo allowed",
              {"GV_NETWORK_ROOT": str(root), "GV_START_CONTEXT": "1", "GV_START_ALLOW_DOWNLOADS": "1"})
    assert "allowed" in r.stdout


def test_start_sh_never_inherits_allow_downloads():
    text = (REPO / "start.sh").read_text()
    reset = text.index("GV_START_ALLOW_DOWNLOADS=0")
    assert reset < text.index("--allow-downloads) GV_START_ALLOW_DOWNLOADS=1")


def test_the_automatic_downloads_ask_first():
    text = (REPO / "start.sh").read_text()
    for what in ('gv_may_download "the chat model', 'gv_may_download "the embedding model',
                 'gv_may_download "Ollama (ollama.com/install.sh)"', 'gv_may_download "FFmpeg"',
                 'gv_may_download "the Python packages Guaardvark needs"'):
        assert what in text, what
    assert 'gv_may_download "system packages' in (REPO / "scripts/lib/apt_install.sh").read_text()


# ---- the stored mode, read without recording one --------------------------------------

@pytest.fixture
def sqlite_engine(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    monkeypatch.setitem(na._engine, "engine", engine)
    monkeypatch.setitem(na._engine, "pid", os.getpid())
    monkeypatch.delenv(na.PIN_ENV, raising=False)
    return engine


def test_stored_mode_records_nothing(sqlite_engine, capsys):
    assert na.stored_mode() is None  # no settings table yet
    with sqlite_engine.begin() as c:
        c.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP)"))
    assert na.main(["stored"]) == 0 and capsys.readouterr().out.strip() == "none"
    with sqlite_engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM settings")).scalar() == 0
    with sqlite_engine.begin() as c:
        c.execute(text("INSERT INTO settings (key, value) VALUES ('network_access_mode', 'local')"))
    assert na.stored_mode() == "local"


def test_stored_mode_reports_an_unreadable_database(monkeypatch, capsys):
    class Broken:
        def connect(self):
            raise OSError("connection refused")
    monkeypatch.setitem(na._engine, "engine", Broken())
    monkeypatch.setitem(na._engine, "pid", os.getpid())
    monkeypatch.delenv(na.PIN_ENV, raising=False)
    assert na.main(["stored"]) == 1
    assert capsys.readouterr().out == ""


# ---- programs that use them ------------------------------------------------------------

def test_comfyui_runs_with_the_offline_environment():
    text = (REPO / "plugins/comfyui/scripts/start.sh").read_text()
    assert text.index("gv_network_offline_env") < text.index("main.py --listen")
    assert text.index("network_access.sh") < text.index("install_comfyui_python_deps")
    router = (REPO / "backend/services/video_generation_router.py").read_text()
    assert "**offline_env()" in router


def test_audio_foundry_runs_with_the_offline_environment():
    text = (REPO / "plugins/audio_foundry/scripts/start.sh").read_text()
    assert text.index("gv_network_offline_env") < text.index("python -m uvicorn service.app:app")


def test_ollama_starts_without_cloud_models():
    for path in ("start.sh", "plugins/ollama/scripts/start.sh"):
        assert 'export OLLAMA_NO_CLOUD="${OLLAMA_NO_CLOUD:-1}"' in (REPO / path).read_text(), path
    assert 'Environment="OLLAMA_NO_CLOUD=1"' in (REPO / "scripts/ollama-systemd-dropin.conf").read_text()


def test_agent_firefox_gets_its_block_before_a_backend_launch(tmp_path, monkeypatch):
    from backend.utils import agent_web_gate

    monkeypatch.setattr(na, "web_search_allowed", lambda: False)
    assert agent_web_gate.apply_before_launch(str(tmp_path)) is False
    assert agent_web_gate.gate_state(str(tmp_path)) is False

    def unreadable():
        raise RuntimeError("database down")
    monkeypatch.setattr(na, "web_search_allowed", unreadable)
    assert agent_web_gate.apply_before_launch(str(tmp_path)) is False
