"""Build the zip a person attaches to a bug report.

The zip is made to be posted on a public issue tracker, so it holds only what
helps find a fault: the version, the platform, the GPU, which settings are set
(names, never values) and the tail of each log with secrets and the home
folder removed. It is written to disk and handed to the person; nothing here
sends it anywhere.

Standard library only, with no imports from the rest of the backend: the
command line loads this file by path to build a report while the backend is
down, which is when one is most needed.
"""

from __future__ import annotations

import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

LOG_FILES = ("backend.log", "backend_startup.log", "celery.log", "frontend.log", "setup.log")
LOG_TAIL_LINES = 400
# A tail is read from the end of the file; a log of several GB is never loaded whole.
LOG_TAIL_BYTES = 512 * 1024
REDACTED = "[redacted]"

_SENSITIVE_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|AUTH|COOKIE|SESSION|DSN|DATABASE_URL|WEBHOOK)",
    re.IGNORECASE)
# Values too short or too ordinary to search for: replacing "true" or "5000"
# across a log would destroy it and protect nothing.
_MIN_SECRET_LEN = 6
_UNNAMED_SECRET_LEN = 12
# A default left in place (a database called after the product) is no secret,
# and the word is on every other log line.
_ORDINARY_VALUES = ("localhost", "127.0.0.1", "disabled", "enabled", "guaardvark", "postgres", "default")

_PATTERNS = (
    # user:password@ in a URL or DSN
    (re.compile(r"(?P<pre>[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s:/@]+):[^\s@/]+@"), r"\g<pre>:" + REDACTED + "@"),
    # Authorization headers and bearer tokens
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/\-]{12,}=*"), r"\1 " + REDACTED),
    # name=value and "name": "value" for names that say they hold a secret
    (re.compile(
        r"""(?ix)
        (?P<name>["']?[\w.\-]*(?:api[_-]?key|apikey|secret|token|passw(?:or)?d|passphrase|credential|authorization|cookie)[\w.\-]*["']?)
        (?P<sep>\s*[=:]\s*)
        (?P<quote>["']?)
        (?P<value>[^\s"',;&}]{4,})
        (?P=quote)
        """),
     lambda m: f"{m.group('name')}{m.group('sep')}{m.group('quote')}{REDACTED}{m.group('quote')}"),
    # Well-known token shapes, wherever they appear
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"), REDACTED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}\b"), REDACTED),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), REDACTED),
    # Email addresses
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[email]"),
)


def read_env_file(path: Path) -> Dict[str, str]:
    """``KEY=value`` pairs of a .env file; {} when it cannot be read."""
    pairs: Dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return pairs
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        pairs[key.strip()] = value.strip().strip("'\"")
    return pairs


def secret_values(env_file: Optional[Path] = None, environ: Optional[Dict[str, str]] = None) -> List[str]:
    """The literal values to remove wherever they appear.

    From the install's .env and the process environment: every value whose
    name says it holds a secret, and any other .env value long enough to be a
    key filed under a name that does not say so.
    """
    values = set()
    for name, value in (read_env_file(env_file) if env_file else {}).items():
        if _SENSITIVE_NAME.search(name) or len(value) >= _UNNAMED_SECRET_LEN:
            values.add(value)
    for name, value in (os.environ if environ is None else environ).items():
        if _SENSITIVE_NAME.search(name):
            values.add(value)
    kept = []
    for value in values:
        value = str(value or "").strip()
        if len(value) < _MIN_SECRET_LEN or value.lower() in _ORDINARY_VALUES:
            continue
        if re.fullmatch(r"[\d.]+", value) or re.fullmatch(r"https?://(localhost|127\.0\.0\.1)(:\d+)?/?", value):
            continue
        # A folder or a file inside the install says nothing secret, and
        # removing it would blank every path in the log.
        if value.startswith(("/", "./", "~")) and "@" not in value:
            continue
        kept.append(value)
    # Longest first, so a secret that contains another is removed whole.
    return sorted(kept, key=len, reverse=True)


def _home_markers() -> List[tuple]:
    markers = []
    try:
        home = str(Path.home())
    except (RuntimeError, OSError):
        home = ""
    if home and home not in ("/", "/root"):
        markers.append((home, "~"))
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - no user database entry in some containers
        user = ""
    if user and len(user) >= 3 and user not in ("root", "user", "ubuntu", "guaardvark"):
        markers.append((re.compile(r"(?<=/home/)" + re.escape(user) + r"\b"), "user"))
        markers.append((re.compile(r"(?<=/Users/)" + re.escape(user) + r"\b"), "user"))
    host = platform.node()
    if host and len(host) >= 3 and host.lower() not in ("localhost",):
        markers.append((re.compile(r"\b" + re.escape(host) + r"\b"), "[host]"))
    return markers


def redact(text: str, secrets: Iterable[str] = (), personal: bool = True) -> str:
    """``text`` with secrets removed: the given literal values, credentials in
    URLs, bearer tokens, ``name=value`` pairs named like a secret and common
    token shapes. With ``personal`` the home folder, the account name in a
    path, the machine's name and email addresses go too."""
    out = str(text)
    for value in secrets:
        if value:
            out = out.replace(value, REDACTED)
    for pattern, replacement in _PATTERNS[:-1]:
        out = pattern.sub(replacement, out)
    if personal:
        out = _PATTERNS[-1][0].sub(_PATTERNS[-1][1], out)
        for marker, replacement in _home_markers():
            out = out.replace(marker, replacement) if isinstance(marker, str) else marker.sub(replacement, out)
    return out


def redact_data(value: Any, secrets: Iterable[str] = (), personal: bool = True) -> Any:
    """redact() over every string in a JSON-like value, keys included."""
    secrets = list(secrets)
    if isinstance(value, str):
        return redact(value, secrets, personal)
    if isinstance(value, dict):
        return {redact(str(k), secrets, personal): redact_data(v, secrets, personal) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_data(v, secrets, personal) for v in value]
    return value


def tail_lines(path: Path, lines: int = LOG_TAIL_LINES) -> List[str]:
    """The last ``lines`` lines of a file, reading only its end."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            chunk = handle.read()
    except OSError:
        return []
    text = chunk.decode("utf-8", errors="replace").splitlines()
    if size > LOG_TAIL_BYTES and text:
        text = text[1:]  # the first line was cut in the middle
    return text[-lines:]


def _run(command: List[str], cwd: Optional[Path] = None) -> Optional[str]:
    if not shutil.which(command[0]):
        return None
    try:
        done = subprocess.run(command, cwd=str(cwd) if cwd else None, capture_output=True,
                              text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _gpus() -> List[Dict[str, str]]:
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
                "--format=csv,noheader"])
    gpus = []
    for line in (out or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 4:
            gpus.append(dict(zip(("name", "memory_total", "memory_used", "driver"), parts)))
    return gpus


def _memory_gb() -> Optional[float]:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


def system_facts(root: Path) -> Dict[str, Any]:
    """What a maintainer asks first: version, platform, GPU, memory, disk."""
    root = Path(root)
    try:
        version = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        version = None
    try:
        disk = shutil.disk_usage(root)
        disk_free_gb: Optional[float] = round(disk.free / 1024 ** 3, 1)
    except OSError:
        disk_free_gb = None
    checkout = (root / ".git").exists()
    return {
        "guaardvark_version": version,
        # Only for a checkout: git would otherwise answer for a repository above the install.
        "commit": _run(["git", "rev-parse", "--short", "HEAD"], cwd=root) if checkout else None,
        "install_kind": "checkout" if checkout else "package",
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "gpus": _gpus(),
        "memory_gb": _memory_gb(),
        "disk_free_gb": disk_free_gb,
        "in_container": Path("/.dockerenv").exists(),
    }


README = """\
Guaardvark problem report
=========================

Made on this computer by "Report a problem". Nothing was sent anywhere: this
file is yours to attach to a GitHub issue, or not.

What is inside
  report.json   Guaardvark version and commit, operating system, Python
                version, graphics cards, memory, free disk space, the names of
                the settings in .env (never their values), and anything the
                running app added (database and service checks).
  logs/         The last {lines} lines of each log.

What was removed
  Every value in .env, API keys, tokens, passwords, credentials in URLs,
  email addresses, the home folder, the account name in paths and this
  computer's name.

What may still be there
  Log lines can name your files and quote part of a prompt. Open the logs and
  read them before you attach the zip to a public issue; delete any line you
  would not post.
"""


def build_report(zip_path: Path, root: Path, log_dir: Optional[Path] = None,
                 extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write the report zip to ``zip_path`` and return what went into it.

    ``root`` is the install folder. ``extra`` is what only a running backend
    knows (service checks); it is redacted like everything else.
    """
    root = Path(root)
    log_dir = Path(log_dir) if log_dir else root / "logs"
    env_file = root / ".env"
    secrets = secret_values(env_file)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "system": system_facts(root),
        "env_names": sorted(read_env_file(env_file)),
        "app": extra or {},
    }
    report = redact_data(report, secrets)
    contents = ["README.txt", "report.json"]
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README.format(lines=LOG_TAIL_LINES))
        for name in LOG_FILES:
            lines = tail_lines(log_dir / name)
            if not lines:
                continue
            arcname = f"logs/{name[:-len('.log')]}_tail.txt"
            archive.writestr(arcname, redact("\n".join(lines) + "\n", secrets))
            contents.append(arcname)
        report["files"] = contents
        archive.writestr("report.json", json.dumps(report, indent=2, sort_keys=True))
    return {"path": str(zip_path), "files": contents, "size_bytes": zip_path.stat().st_size}


def report_filename(now: Optional[datetime] = None) -> str:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"guaardvark-report-{stamp}.zip"
