"""CLI configuration — loads/saves ~/.guaardvark/cli.json.

The previous home was ~/.llx/config.json (from the deprecated `llx` command).
Reads fall back to that path; writes always go to the new path. The launch
contract (~/.guaardvark/config.json) is a different file and is not touched.
"""

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

# Environment variables override config file (for scripting/CI)
ENV_SERVER = "GUAARDVARK_SERVER"
ENV_SERVER_ALT = "LLX_SERVER"
ENV_API_KEY = "GUAARDVARK_API_KEY"
ENV_API_KEY_ALT = "LLX_API_KEY"

DEFAULT_CONFIG = {
    "server": "http://localhost:5000",
    "api_key": None,
    "default_output": "table",
    "chat_session_history": 50,
    "timeout": 60,
    "theme": "default",
    "banner": "auto",  # auto | compact | full
    "statusline": ["model", "gpu", "jobs", "git", "cwd"],
}

GUAARDVARK_DIR = Path.home() / ".guaardvark"
CONFIG_DIR = GUAARDVARK_DIR
CONFIG_FILE = GUAARDVARK_DIR / "cli.json"
SESSIONS_FILE = GUAARDVARK_DIR / "sessions.json"
HISTORY_FILE = GUAARDVARK_DIR / "history"

LEGACY_CONFIG_DIR = Path.home() / ".llx"
LEGACY_CONFIG_FILE = LEGACY_CONFIG_DIR / "config.json"
LEGACY_SESSIONS_FILE = LEGACY_CONFIG_DIR / "sessions.json"
LEGACY_HISTORY_FILE = LEGACY_CONFIG_DIR / "history"


def ensure_config_dir():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def load_config() -> dict:
    """Load CLI config. Prefer ~/.guaardvark/cli.json, else ~/.llx/config.json."""
    saved = _read_json(CONFIG_FILE)
    if saved is None:
        saved = _read_json(LEGACY_CONFIG_FILE)
    if saved is None:
        return dict(DEFAULT_CONFIG)
    return {**DEFAULT_CONFIG, **saved}


def save_config(config: dict):
    """Save config to ~/.guaardvark/cli.json (never writes the legacy path)."""
    ensure_config_dir()
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)
    # The file can hold the API key.
    try:
        os.chmod(CONFIG_FILE, 0o600)
    except OSError:
        pass


RUNTIME_FILE = Path.home() / ".guaardvark" / "runtime.json"


def _health_check_port(port: int, timeout: float = 1.5) -> bool:
    """Return True if /api/health responds with status ok on the given port."""
    try:
        import httpx

        resp = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=timeout)
        if resp.status_code != 200:
            return False
        return resp.json().get("status") == "ok"
    except Exception:
        return False


def _windows_pid_running(pid: int) -> bool:
    """Windows has no signal 0: os.kill(pid, 0) sends CTRL_C_EVENT to a process
    group. Open the process and ask whether it has exited instead."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        synchronize, query_limited = 0x00100000, 0x1000
        handle = kernel32.OpenProcess(synchronize | query_limited, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: it exists
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - cannot tell: never signal, report not running
        return False


def _pid_running(pid: int) -> bool:
    """True while ``pid`` runs. Signal 0 also succeeds for a zombie (exited,
    not yet collected by its parent), which has stopped running."""
    if os.name == "nt":
        return _windows_pid_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("ascii", "replace")
        state = stat[stat.rfind(")") + 1:].split()[0]
    except (OSError, IndexError):
        try:
            state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                                   text=True, timeout=5).stdout.strip()[:1]
        except (OSError, subprocess.SubprocessError):
            return True
    return state not in ("Z", "X")


def _discover_runtime_server() -> str | None:
    """Auto-discover the running Guaardvark backend from runtime state file."""
    if not RUNTIME_FILE.exists():
        return None
    try:
        with open(RUNTIME_FILE) as f:
            runtime = json.load(f)
        port = runtime.get("backend_port")
        if not port:
            return None
        port = int(port)
        # Prefer a live health probe — stale PIDs are common after restarts.
        if _health_check_port(port):
            return f"http://localhost:{port}"
        pid = runtime.get("backend_pid", 0)
        if pid and pid > 0:
            if not _pid_running(pid):
                return None
            return f"http://localhost:{port}"
        return None
    except (json.JSONDecodeError, OSError, KeyError, ValueError, TypeError):
        return None


def _saved_config() -> tuple[dict, str | None]:
    """(the saved CLI config, the file it came from), or ({}, None)."""
    for path in (CONFIG_FILE, LEGACY_CONFIG_FILE):
        saved = _read_json(path)
        if saved is not None:
            return saved, str(path)
    return {}, None


def _saved_or_default(key: str) -> tuple[Any, str]:
    saved, path = _saved_config()
    if key in saved:
        return saved[key], f"saved file ({path})"
    return DEFAULT_CONFIG.get(key), "default"


def resolve_server_url() -> tuple[str, str]:
    """(server URL, where it came from). Resolution order:
    1. GUAARDVARK_SERVER / LLX_SERVER env var
    2. A saved server on another machine (~/.guaardvark/cli.json)
    3. Auto-discovery from ~/.guaardvark/runtime.json (written by start.sh)
    4. FLASK_PORT from repo .env via backend_bootstrap
    5. ~/.guaardvark/cli.json (or legacy ~/.llx/config.json) user config

    A saved local URL comes after discovery because the CLI writes one itself
    (after bringing up a backend, after `launch --lite`, and as the default on
    any config save), so it can name a port nothing listens on any more. A
    saved remote URL is only ever typed by a person, and discovery cannot find
    it. server_choice_note() says when a saved local URL was passed over.
    """
    for name in (ENV_SERVER, ENV_SERVER_ALT):
        url = os.environ.get(name)
        if url:
            return url.rstrip("/"), f"env {name}"
    saved, saved_path = _saved_config()
    saved_url = str(saved.get("server") or "").rstrip("/")
    if saved_url and not _is_loopback_url(saved_url):
        return saved_url, f"saved file ({saved_path})"
    discovered = _discover_runtime_server()
    if discovered:
        return discovered, f"runtime file ({RUNTIME_FILE}, written by start.sh)"
    try:
        from llx.backend_bootstrap import read_flask_port_from_env, resolve_guaardvark_root

        root = resolve_guaardvark_root()
        env_port = read_flask_port_from_env(root)
        if env_port is not None and _health_check_port(env_port):
            return f"http://localhost:{env_port}", f"install .env FLASK_PORT ({root}/.env)"
    except Exception:
        pass
    value, source = _saved_or_default("server")
    return value, source


def get_server_url() -> str:
    """Get the server URL (see resolve_server_url for the order)."""
    return resolve_server_url()[0]


def _same_server(a: str, b: str) -> bool:
    from urllib.parse import urlparse

    def key(url: str) -> tuple[str, int | None]:
        parsed = urlparse(url.rstrip("/"))
        host = (parsed.hostname or "").lower()
        return ("loopback" if host in ("localhost", "127.0.0.1", "::1") else host), parsed.port

    try:
        return key(a) == key(b)
    except ValueError:
        return a.rstrip("/") == b.rstrip("/")


def server_choice_note() -> str | None:
    """One line naming the server in use when a saved local server was passed
    over for a discovered one, else None. Only reads the network when a
    non-default server is saved."""
    saved, path = _saved_config()
    saved_url = str(saved.get("server") or "").rstrip("/")
    if not saved_url or saved_url == DEFAULT_CONFIG["server"]:
        return None
    url, source = resolve_server_url()
    if source.startswith("saved") or _same_server(url, saved_url):
        return None
    return (f"Using {url} ({source}); the saved server {saved_url} in {path} is not used. "
            f"--server or {ENV_SERVER} picks a server for one command or shell.")


def resolve_timeout() -> tuple[float, str]:
    """(request timeout in seconds, where it came from)."""
    for name in ("GUAARDVARK_TIMEOUT", "LLX_TIMEOUT"):
        env_val = os.environ.get(name)
        if env_val:
            try:
                return float(env_val), f"env {name}"
            except ValueError:
                pass
    value, source = _saved_or_default("timeout")
    try:
        seconds = float(value if value is not None else 60)
    except (TypeError, ValueError):
        # A bad saved value must not stop every command, the one that fixes it included.
        return 60.0, f"default (saved value {value!r} is not a number)"
    return (seconds, source) if seconds > 0 else (60.0, "default (saved value was not above zero)")


def get_timeout() -> float:
    """Get request timeout in seconds from env or config."""
    return resolve_timeout()[0]


def _is_loopback_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1")


def running_install_root(server_url: str | None = None) -> Path | None:
    """The folder of the install whose backend start.sh last started, from the
    runtime file. With a server URL, only when that file's port is the URL's:
    a second install on another port keeps its own key and logs."""
    try:
        runtime = json.loads(RUNTIME_FILE.read_text())
        root = Path(runtime.get("root") or "")
        if not runtime.get("root") or not root.is_dir():
            return None
        if server_url:
            from urllib.parse import urlparse

            if urlparse(server_url).port != int(runtime.get("backend_port") or 0):
                return None
        return root
    except (OSError, ValueError, TypeError):
        return None


def install_root(server_url: str | None = None) -> Path | None:
    """The install this CLI works with: GUAARDVARK_ROOT when set, else the one
    running the server, else the one found from this file or the saved config.
    The running install comes first because a CLI started from another folder
    (a pip install, a second checkout) would otherwise read the wrong .env."""
    from llx.launch_config import resolve_guaardvark_root

    if os.environ.get("GUAARDVARK_ROOT"):
        return resolve_guaardvark_root()
    return running_install_root(server_url) or resolve_guaardvark_root()


def _install_env_api_key(server_url: str | None = None) -> str | None:
    """GUAARDVARK_API_KEY from the local install's .env, where start.sh and
    Settings → Access keep it."""
    try:
        root = install_root(server_url)
        if root is None:
            return None
        value = None
        for line in (root / ".env").read_text().splitlines():
            if line.startswith(f"{ENV_API_KEY}="):
                value = line.split("=", 1)[1].strip().strip("'\"")
        return value or None
    except (OSError, ValueError):
        return None


def resolve_api_key(server_url: str | None = None) -> tuple[str | None, str]:
    """(API key, where it came from): env vars, then the CLI config, then (for
    a server on this machine) the local install's .env, so a key created in
    Settings works here without copying it."""
    for name in (ENV_API_KEY, ENV_API_KEY_ALT):
        key = os.environ.get(name)
        if key:
            return key, f"env {name}"
    saved, path = _saved_config()
    if saved.get("api_key"):
        return saved["api_key"], f"saved file ({path})"
    if _is_loopback_url(server_url):
        key = _install_env_api_key(server_url)
        if key:
            return key, "install .env (GUAARDVARK_API_KEY)"
    return None, "not set"


def get_api_key(server_url: str | None = None) -> str | None:
    """Get the API key (see resolve_api_key for the order)."""
    return resolve_api_key(server_url)[0]


def mask_secret(value: Any) -> str:
    """A secret as it may be shown on screen: its first and last four
    characters when it is long enough for that to hide most of it, else
    just "set". Never the whole value."""
    text = str(value or "")
    if not text:
        return "not set"
    return f"{text[:4]}…{text[-4:]}" if len(text) >= 16 else "set"


def effective_settings(server_url: str | None = None, server_source: str | None = None) -> list[tuple[str, str, str]]:
    """(name, value as shown, source) for the settings the CLI actually uses.
    server_url/server_source override the resolution when the caller was
    given a server another way (the --server option). The API key is masked."""
    if server_url is None:
        server_url, server_source = resolve_server_url()
    key, key_source = resolve_api_key(server_url)
    timeout, timeout_source = resolve_timeout()
    rows = [("server", server_url, server_source or "command line"),
            ("api_key", mask_secret(key), key_source),
            ("timeout", f"{timeout:g}", timeout_source)]
    saved, _ = _saved_config()
    for name in [k for k in DEFAULT_CONFIG if k not in ("server", "api_key", "timeout")] + \
                [k for k in saved if k not in DEFAULT_CONFIG]:
        value, source = _saved_or_default(name)
        rows.append((name, mask_secret(value) if "key" in name or "token" in name else str(value), source))
    return rows


# --- Session persistence ---

def get_frontend_url() -> str:
    """Resolve the web UI origin.

    Order: GUAARDVARK_FRONTEND env, ~/.guaardvark/runtime.json frontend_port,
    VITE_PORT env, then http://localhost:5173.
    """
    explicit = os.environ.get("GUAARDVARK_FRONTEND")
    if explicit:
        return explicit.rstrip("/")
    if RUNTIME_FILE.exists():
        try:
            with open(RUNTIME_FILE) as f:
                runtime = json.load(f)
            port = runtime.get("frontend_port")
            if port:
                return f"http://localhost:{int(port)}"
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            pass
    vite = os.environ.get("VITE_PORT")
    if vite:
        try:
            return f"http://localhost:{int(vite)}"
        except ValueError:
            if vite.startswith("http"):
                return vite.rstrip("/")
    return "http://localhost:5173"


def ensure_history_file() -> Path:
    """Return the REPL history path, copying ~/.llx/history once if needed."""
    ensure_config_dir()
    if not HISTORY_FILE.exists() and LEGACY_HISTORY_FILE.exists():
        try:
            HISTORY_FILE.write_text(LEGACY_HISTORY_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass
    # Typed lines can hold a key (/config api_key ...): the owner's eyes only.
    try:
        HISTORY_FILE.touch(mode=0o600, exist_ok=True)
        os.chmod(HISTORY_FILE, 0o600)
    except OSError:
        pass
    return HISTORY_FILE


def load_sessions() -> list[dict]:
    """Load chat session history. Prefer the new path, else the legacy file."""
    for path in (SESSIONS_FILE, LEGACY_SESSIONS_FILE):
        if path.exists():
            try:
                with open(path) as f:
                    data = json.load(f)
                return data if isinstance(data, list) else []
            except (json.JSONDecodeError, OSError):
                return []
    return []


def save_session(session_id: str, preview: str, message_count: int = 1, working_memory: dict | None = None):
    """Save a chat session to history."""
    ensure_config_dir()
    sessions = load_sessions()
    # Find existing entry to preserve the higher message_count
    existing = next((s for s in sessions if s["id"] == session_id), None)
    if existing:
        prev_count = existing.get("message_count", 0)
        message_count = max(message_count, prev_count)
    entry = {
        "id": session_id,
        "preview": preview[:80],
        "timestamp": time.time(),
        "message_count": message_count,
    }
    if working_memory is not None:
        entry["working_memory"] = working_memory
    elif existing and existing.get("working_memory"):
        entry["working_memory"] = existing["working_memory"]

    sessions = [s for s in sessions if s["id"] != session_id]
    sessions.insert(0, entry)
    config = load_config()
    max_history = config.get("chat_session_history", 50)
    sessions = sessions[:max_history]
    with open(SESSIONS_FILE, "w") as f:
        json.dump(sessions, f, indent=2)
    # Chat previews are private: the owner's eyes only.
    try:
        os.chmod(SESSIONS_FILE, 0o600)
    except OSError:
        pass


def get_last_session_id() -> str | None:
    """Get the most recent session ID."""
    sessions = load_sessions()
    return sessions[0]["id"] if sessions else None


def get_recent_session(max_age_seconds: float = 3600.0) -> dict | None:
    """Return the most recent session if its timestamp is within max_age_seconds.

    Returns None if no sessions exist or the most recent is too old.
    """
    sessions = load_sessions()
    if not sessions:
        return None
    latest = sessions[0]
    ts = latest.get("timestamp")
    if ts is None:
        return None
    if (time.time() - ts) > max_age_seconds:
        return None
    return latest


# --- Project scope persistence ---

def get_project_scope() -> dict | None:
    """Read the current project scope from config.

    Returns a dict with 'id' and optional 'name', or None if unset.
    """
    config = load_config()
    scope = config.get("project_scope")
    if not scope or scope.get("id") is None:
        return None
    return scope


def set_project_scope(project_id: int | None, project_name: str | None = None):
    """Set or clear the active project scope in config.

    Pass project_id=None to clear the scope.
    """
    config = load_config()
    if project_id is None:
        config.pop("project_scope", None)
    else:
        config["project_scope"] = {"id": project_id, "name": project_name}
    save_config(config)


# --- Theme persistence ---

def get_theme_name() -> str:
    """Get the saved theme name from config."""
    return load_config().get("theme", "default")


def set_theme_name(name: str):
    """Save the theme name to config."""
    config = load_config()
    config["theme"] = name
    save_config(config)
