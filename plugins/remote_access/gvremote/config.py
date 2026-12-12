"""Where the sidecar keeps its files and which ports it uses."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 8211: phones on the home network, HTTPS. 8213: the same proxy on 127.0.0.1 in plain HTTP, which is where
# `tailscale serve` hands requests over. 8212: the at-the-machine page.
PROXY_PORT = 8211
ADMIN_PORT = 8212
# Where the page and its API listen. tailscaled in userspace-networking mode hands a tailnet device's
# connection to any port to 127.0.0.1:<port>, so the page lives on a loopback address it does not use:
# the first of these that can be bound. 127.0.0.1:<admin port> then answers /health and points at the page.
PAGE_HOSTS = ("127.0.0.2", "::1")
LOOPBACK_PORT = 8213
BACKEND_URL = "http://127.0.0.1:5000"


@dataclass(frozen=True)
class Config:
    data_dir: Path
    proxy_port: int
    admin_port: int
    loopback_port: int
    backend_url: str
    # Folder holding Guaardvark's .env, where the machine's API key is read from.
    guaardvark_root: Path | None
    # False starts no home-network listener: phones then connect through Tailscale alone.
    lan: bool
    # Loopback addresses to try for the page, in order (GUAARDVARK_REMOTE_PAGE_HOST names one).
    page_hosts: tuple[str, ...] = PAGE_HOSTS

    @property
    def bin_dir(self) -> Path:
        return self.data_dir / "bin"

    @property
    def tailscale_dir(self) -> Path:
        return self.data_dir / "tailscale"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def admin_secret_file(self) -> Path:
        return self.data_dir / "admin.secret"


def load(environ=None) -> Config:
    env = os.environ if environ is None else environ
    root = env.get("GUAARDVARK_ROOT")
    return Config(
        data_dir=Path(env.get("GUAARDVARK_REMOTE_DATA") or ROOT / "data"),
        proxy_port=int(env.get("GUAARDVARK_REMOTE_PROXY_PORT") or PROXY_PORT),
        admin_port=int(env.get("GUAARDVARK_REMOTE_ADMIN_PORT") or ADMIN_PORT),
        loopback_port=int(env.get("GUAARDVARK_REMOTE_LOOPBACK_PORT") or LOOPBACK_PORT),
        backend_url=(env.get("GUAARDVARK_REMOTE_BACKEND_URL") or BACKEND_URL).rstrip("/"),
        guaardvark_root=Path(root) if root else None,
        lan=(env.get("GUAARDVARK_REMOTE_LAN") or "1").strip().lower() not in ("0", "false", "no", "off"),
        page_hosts=tuple(h for h in [(env.get("GUAARDVARK_REMOTE_PAGE_HOST") or "").strip()] if h) or PAGE_HOSTS,
    )


# A log that has grown past this is set aside as <name>.1 (replacing the one before) when its
# writer next starts, so the two together stay under twice this size.
LOG_LIMIT_BYTES = 5 << 20


def rotate_log(path: Path, limit: int = LOG_LIMIT_BYTES) -> bool:
    """Sets a log over `limit` aside as <name>.1. True when it did."""
    try:
        if path.stat().st_size <= limit:
            return False
        os.replace(path, path.with_name(path.name + ".1"))
        return True
    except OSError:
        return False


def ensure_data_dir(cfg: Config) -> None:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.data_dir, 0o700)


def admin_secret(cfg: Config) -> str:
    """The secret the admin API asks for on every call, created on first use (mode 0600)."""
    path = cfg.admin_secret_file
    try:
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    ensure_data_dir(cfg)
    value = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value)
    return value
