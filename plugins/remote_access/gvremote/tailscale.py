"""Runs the installed Tailscale as this user: no root, no network interface, its own state.

`tailscaled --tun=userspace-networking` keeps its state and socket in the data
folder, apart from any Tailscale the machine already has. `tailscale serve`
publishes HTTPS on the machine's ts.net name and hands every request to the
phone proxy's plain-HTTP listener on 127.0.0.1.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

from . import config, install, netinfo

ADMIN_DNS_URL = "https://login.tailscale.com/admin/dns"
_URL_RE = re.compile(r"https://\S+")
# A unix socket path longer than this cannot be bound (sun_path is 108 bytes on Linux, 104 on macOS).
_SOCKET_PATH_MAX = 100


class Tailscale:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self._daemon: Optional[subprocess.Popen] = None
        self._up: Optional[subprocess.Popen] = None
        self._serve_message: str = ""

    # ── files ────────────────────────────────────────────────────────────────

    @property
    def socket_path(self) -> Path:
        path = self.cfg.tailscale_dir / "tailscaled.sock"
        if len(str(path)) <= _SOCKET_PATH_MAX:
            return path
        runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        return Path(runtime) / f"gvremote-{os.getuid()}.sock"

    @property
    def pid_file(self) -> Path:
        return self.cfg.data_dir / "tailscaled.pid"

    @property
    def log_file(self) -> Path:
        return self.cfg.data_dir / "tailscaled.log"

    @property
    def settings_file(self) -> Path:
        return self.cfg.data_dir / "settings.json"

    def settings(self) -> dict:
        try:
            return json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _remember(self, **changes) -> None:
        data = {**self.settings(), **changes}
        config.ensure_data_dir(self.cfg)
        tmp = self.settings_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.settings_file)

    # ── the daemon ───────────────────────────────────────────────────────────

    def installed(self) -> Optional[str]:
        return install.installed_version(self.cfg)

    def _daemon_pid(self) -> Optional[int]:
        if self._daemon is not None and self._daemon.poll() is None:
            return self._daemon.pid
        try:
            pid = int(self.pid_file.read_text().strip())
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except (OSError, ValueError):
            return None
        return pid if "tailscaled" in cmd and str(self.cfg.tailscale_dir) in cmd else None

    def running(self) -> bool:
        return self._daemon_pid() is not None

    def start(self) -> None:
        """Starts tailscaled if it is not running, and remembers that the person turned it on."""
        if not self.installed():
            raise RuntimeError("Tailscale is not installed yet. Run Install first.")
        self._remember(tailscale_on=True)
        if self.running():
            return
        self.cfg.tailscale_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.cfg.tailscale_dir, 0o700)
        config.rotate_log(self.log_file)
        log = open(self.log_file, "ab")
        self._daemon = subprocess.Popen(
            [
                str(self.cfg.bin_dir / "tailscaled"),
                "--tun=userspace-networking",
                f"--statedir={self.cfg.tailscale_dir}",
                f"--socket={self.socket_path}",
                "--port=0",
                # Tailscale uploads the daemon's logs to its own servers unless told not to.
                "--no-logs-no-support",
            ],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            cwd=str(self.cfg.data_dir), start_new_session=True,
        )
        log.close()
        self.pid_file.write_text(str(self._daemon.pid))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._daemon.poll() is not None:
                raise RuntimeError(f"tailscaled stopped at once; see {self.log_file}")
            if self.socket_path.exists() and self.status().get("BackendState"):
                return
            time.sleep(0.3)
        raise RuntimeError(f"tailscaled did not answer within 15 seconds; see {self.log_file}")

    def stop(self, forget: bool = True) -> None:
        """Stops tailscaled. `forget` False is a service shutdown: the next start brings it back."""
        if forget:
            self._remember(tailscale_on=False)
        if self._up is not None and self._up.poll() is None:
            self._up.kill()
        self._up = None
        pid = self._daemon_pid()
        if pid is None:
            self.pid_file.unlink(missing_ok=True)
            return
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(40):
                if self._daemon is not None:
                    if self._daemon.poll() is not None:
                        break
                else:
                    os.kill(pid, 0)
                time.sleep(0.25)
            else:
                os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self._daemon = None
        self.pid_file.unlink(missing_ok=True)

    def restore(self) -> None:
        """At service start: bring tailscaled back only when the person had turned it on."""
        if self.settings().get("tailscale_on") and self.installed():
            try:
                self.start()
            except RuntimeError:
                pass

    # ── the command line ─────────────────────────────────────────────────────

    def _argv(self, *args: str) -> list[str]:
        return [str(self.cfg.bin_dir / "tailscale"), f"--socket={self.socket_path}", *args]

    def cli(self, *args: str, timeout: float = 15) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(self._argv(*args), capture_output=True, text=True, timeout=timeout,
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err = e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            return subprocess.CompletedProcess(e.cmd, 124, out, err)

    def status(self) -> dict:
        if not self.running():
            return {}
        r = self.cli("status", "--json", timeout=8)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {}

    def login(self, device_name: Optional[str] = None) -> None:
        """Starts `tailscale up`, which waits for the person to open the sign-in link."""
        if not self.running():
            self.start()
        if self._up is not None and self._up.poll() is None:
            return
        name = device_hostname(device_name or self.settings().get("device_name") or netinfo.machine_name())
        self._remember(device_name=name)
        self._up = subprocess.Popen(
            self._argv("up", f"--hostname={name}", "--accept-dns=false"),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def logout(self) -> str:
        if self._up is not None and self._up.poll() is None:
            self._up.kill()
        self._up = None
        # Signing out is not "Stop publishing": the next sign-in publishes again.
        self._remember(serve_on=None)
        r = self.cli("logout")
        return (r.stderr or r.stdout).strip()

    # ── publishing ───────────────────────────────────────────────────────────

    def serve_on(self) -> dict:
        """Publishes the machine's ts.net address to the phone proxy. Returns what the page should show."""
        r = self.cli("serve", "--bg", "--yes", "--https=443", f"http://127.0.0.1:{self.cfg.loopback_port}", timeout=20)
        text = (r.stdout + "\n" + r.stderr).strip()
        ok = r.returncode == 0
        self._serve_message = "" if ok else text
        self._remember(serve_on=ok)
        link = None if ok else next(iter(_URL_RE.findall(text)), None)
        return {"ok": ok, "message": text, "enable_url": link}

    def publish_stopped(self) -> bool:
        """True when the person pressed Stop publishing, so nothing publishes again by itself."""
        return self.settings().get("serve_on") is False

    def update(self, say=print) -> str:
        """Installs the current stable release over the installed one and restarts tailscaled if it
        was running. Returns the version now installed."""
        before = self.installed()
        version = install.install(self.cfg, say, only_newer=True)
        if version != before and self.running():
            say("Restarting Tailscale on the new version")
            self.stop(forget=False)
            self.start()
        return version

    def serve_off(self) -> None:
        self._remember(serve_on=False)
        self._serve_message = ""
        self.cli("serve", "reset")

    def serve_active(self) -> bool:
        r = self.cli("serve", "status", "--json", timeout=8)
        try:
            data = json.loads(r.stdout or "{}")
        except ValueError:
            return False
        target = f"127.0.0.1:{self.cfg.loopback_port}"
        return target in json.dumps(data)

    # ── what the page shows ──────────────────────────────────────────────────

    def summary(self) -> dict:
        version = self.installed()
        out = {
            "installed": bool(version),
            "version": version,
            "running": False,
            "state": "not_installed" if not version else "off",
            "login_url": None,
            "dns_name": None,
            "remote_url": None,
            "https_ready": False,
            "magic_dns": None,
            "serving": False,
            "steps": [],
            "device_name": self.settings().get("device_name"),
            "account": None,
        }
        if not version or not self.running():
            return out
        st = self.status()
        backend = st.get("BackendState") or "Starting"
        me = st.get("Self") or {}
        dns_name = (me.get("DNSName") or "").rstrip(".")
        cert_domains = st.get("CertDomains") or []
        magic = (st.get("CurrentTailnet") or {}).get("MagicDNSEnabled")
        out.update(running=True, magic_dns=magic, account=_account(st))
        if backend == "Running":
            out["state"] = "connected"
            out["dns_name"] = dns_name or None
            out["https_ready"] = bool(cert_domains)
            out["serving"] = self.serve_active()
            if magic is False:
                out["steps"].append({
                    "text": "Turn on MagicDNS for your Tailscale network: open the DNS page of the Tailscale "
                            "admin console and press Enable MagicDNS.",
                    "url": ADMIN_DNS_URL,
                })
            if not cert_domains:
                out["steps"].append({
                    "text": "Turn on HTTPS certificates for your Tailscale network: open the DNS page of the "
                            "Tailscale admin console, scroll to HTTPS Certificates and press Enable HTTPS.",
                    "url": ADMIN_DNS_URL,
                })
            if self._serve_message and not out["serving"]:
                link = next(iter(_URL_RE.findall(self._serve_message)), None)
                out["steps"].append({"text": self._serve_message, "url": link})
            if out["serving"] and cert_domains:
                out["remote_url"] = f"https://{cert_domains[0]}"
        elif backend in ("NeedsLogin", "NoState", "Starting"):
            out["state"] = "needs_login"
            out["login_url"] = st.get("AuthURL") or None
        elif backend == "NeedsMachineAuth":
            out["state"] = "needs_approval"
            # A browser already signed in to another account picks that one, which lands the machine in a
            # tailnet the phone is not in; naming the account is how the person notices.
            who = out["account"]
            out["steps"].append({
                "text": (f"This machine is signed in to the Tailscale network of {who}, which asks an admin to "
                         f"approve new devices. Approve it on the Machines page while signed in to Tailscale as "
                         f"{who}. If your phone uses a different Tailscale account, sign out below and sign in "
                         f"with that account instead.") if who else
                        ("Your Tailscale network asks an admin to approve new devices. Approve this machine on the "
                         "Machines page of the Tailscale admin console."),
                "url": "https://login.tailscale.com/admin/machines",
            })
        elif backend == "Stopped":
            out["state"] = "stopped"
        else:
            out["state"] = backend.lower()
        return out


def _account(st: dict) -> Optional[str]:
    """The Tailscale login this daemon is signed in with, or the tailnet's name when the login is not listed."""
    uid = (st.get("Self") or {}).get("UserID")
    profile = ((st.get("User") or {}).get(str(uid)) or {}) if uid is not None else {}
    return profile.get("LoginName") or (st.get("CurrentTailnet") or {}).get("Name") or None


def device_hostname(name: str) -> str:
    """A DNS label Tailscale accepts for this machine: letters, digits and hyphens."""
    label = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:40]
    return label or "guaardvark"
