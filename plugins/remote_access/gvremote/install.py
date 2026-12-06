"""Install step: fetch Tailscale's official static binaries and verify them.

The only network use in this plugin. It reads the stable release index at
pkgs.tailscale.com, downloads the archive for this machine's processor, compares
its SHA-256 with the one Tailscale publishes next to it, and unpacks `tailscale`
and `tailscaled` into the data folder. Nothing is installed system-wide and no
root access is used.

    python -m gvremote.install
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Callable

from . import config

INDEX_URL = "https://pkgs.tailscale.com/stable/?mode=json"
BASE_URL = "https://pkgs.tailscale.com/stable/"
BINARIES = ("tailscale", "tailscaled")
_ARCH = {
    "x86_64": "amd64", "amd64": "amd64",
    "aarch64": "arm64", "arm64": "arm64",
    "armv7l": "arm", "armv6l": "arm",
    "i386": "386", "i686": "386",
    "riscv64": "riscv64",
}
_TIMEOUT = 60


class InstallError(Exception):
    pass


def platform_arch() -> str:
    """Tailscale's name for this machine's processor, or a plain refusal."""
    if platform.system() != "Linux":
        raise InstallError(
            f"Automatic setup covers Linux machines. On {platform.system()}, install Tailscale from "
            "tailscale.com/download and sign in there."
        )
    arch = _ARCH.get(platform.machine().lower())
    if arch is None:
        raise InstallError(f"Tailscale publishes no static build for this processor ({platform.machine()}).")
    return arch


def _get(url: str) -> bytes:
    if not url.startswith(BASE_URL):
        raise InstallError(f"Refusing to download from {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "guaardvark (remote access)"})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
        return r.read()


def installed_version(cfg: config.Config) -> str | None:
    if not all((cfg.bin_dir / name).is_file() for name in BINARIES):
        return None
    try:
        return json.loads((cfg.bin_dir / "version.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return "unknown"


def install(cfg: config.Config, say: Callable[[str], None] = print, only_newer: bool = False) -> str:
    """Downloads, verifies and unpacks Tailscale's current stable release. Returns the installed version.

    `only_newer` is the Update button: when the release list names the version already installed,
    nothing is downloaded."""
    arch = platform_arch()
    say("Reading the Tailscale release list at pkgs.tailscale.com")
    index = json.loads(_get(INDEX_URL))
    name = (index.get("Tarballs") or {}).get(arch)
    version = index.get("TarballsVersion")
    if not name or "/" in name or not name.endswith(".tgz"):
        raise InstallError(f"The release list has no archive for {arch}.")
    have = installed_version(cfg)
    if only_newer and version and have == version:
        say(f"Tailscale {have} is the current stable release. Nothing to update.")
        return have
    if only_newer:
        say(f"Installed: {have}. Current stable: {version}.")
    say(f"Downloading {name}")
    archive = _get(BASE_URL + name)
    published = _get(BASE_URL + name + ".sha256").decode("ascii", "replace").split()[0].strip().lower()
    actual = hashlib.sha256(archive).hexdigest()
    if len(published) != 64 or actual != published:
        raise InstallError(f"Checksum mismatch for {name}: published {published}, downloaded {actual}. Nothing was installed.")
    say(f"Checksum matches the published one ({actual})")

    config.ensure_data_dir(cfg)
    cfg.bin_dir.mkdir(parents=True, exist_ok=True)
    tmp = cfg.data_dir / "download.tgz"
    tmp.write_bytes(archive)
    try:
        with tarfile.open(tmp, "r:gz") as tar:
            wanted = {}
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if member.isfile() and base in BINARIES and base not in wanted:
                    wanted[base] = member
            missing = [b for b in BINARIES if b not in wanted]
            if missing:
                raise InstallError(f"The archive does not contain {', '.join(missing)}.")
            for base, member in wanted.items():
                src = tar.extractfile(member)
                part = cfg.bin_dir / (base + ".part")
                with open(part, "wb") as out:
                    while chunk := src.read(1 << 20):
                        out.write(chunk)
                os.chmod(part, 0o755)
                os.replace(part, cfg.bin_dir / base)
    finally:
        tmp.unlink(missing_ok=True)
    (cfg.bin_dir / "version.json").write_text(
        json.dumps({"version": version, "archive": name, "sha256": actual}, indent=2), encoding="utf-8")
    say(f"Tailscale {version} is installed in {cfg.bin_dir}")
    return version


def main() -> int:
    try:
        install(config.load())
    except InstallError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"ERROR: the download did not finish: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
