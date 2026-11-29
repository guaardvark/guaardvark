"""Pick the torch build Stable Audio 3 Medium's environment gets, per GPU.

stable-audio-3 pins torch 2.7.1 and its uv.lock records the CUDA 12.6 build, which has
no kernels for Blackwell cards (sm_100, sm_120). backends/stable_audio3_files.json lists
the builds under "torch" in order of preference, each with the GPU architectures its
kernels were compiled for; the first build that serves every card wins. A build that
names "packages" replaces the lock's torch, torchaudio and CUDA libraries with those
exact wheels; one without keeps the lock's.

Stdlib only: setup_sa3.sh runs it with the interpreter it builds with, before torch
exists, and the environment check runs it again inside the built venv.

  sa3_torch_build.py choose <catalog> [<compute capability> ...]
      Print the chosen build's channel. With no capability known, the first build.
      Arguments that are not a capability (nvidia-smi's [N/A]) are ignored.
      Exit 2 when no listed build serves every card.
  sa3_torch_build.py skip <catalog> <channel>
      Print the package names `uv sync` must leave out for that build, one per line.
  sa3_torch_build.py requirements <catalog> <channel>
      Print a --require-hashes requirements file for that build's own wheels.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Iterable

_ARCH = re.compile(r"sm_(\d+)[a-z]?$")
_CAP = re.compile(r"(\d+)\.(\d+)$")


def parse_cap(text: str) -> tuple[int, int]:
    """'12.0' -> (12, 0), as nvidia-smi --query-gpu=compute_cap prints it."""
    m = _CAP.match(text.strip())
    if not m:
        raise ValueError(f"not a compute capability: {text!r}")
    return int(m.group(1)), int(m.group(2))


def _arch_cap(arch: str) -> tuple[int, int] | None:
    m = _ARCH.match(arch)
    if not m:
        return None
    digits = m.group(1)
    return int(digits[:-1]), int(digits[-1])


def serves(arch_list: Iterable[str], cap: tuple[int, int]) -> bool:
    """True when a build's kernels run on a card of compute capability ``cap``.

    A kernel built for sm_XY runs on sm_XZ with Z >= Y (sm_86 code serves sm_89), never
    across a major version.
    """
    major, minor = cap
    for arch in arch_list:
        built = _arch_cap(arch)
        if built and built[0] == major and built[1] <= minor:
            return True
    return False


def builds(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    return list(catalog["torch"]["builds"])


def build(catalog: dict[str, Any], channel: str) -> dict[str, Any]:
    for b in builds(catalog):
        if b["channel"] == channel:
            return b
    raise KeyError(f"no torch build {channel!r} in the catalog")


def choose(catalog: dict[str, Any], caps: Iterable[tuple[int, int]]) -> dict[str, Any] | None:
    caps = list(caps)
    if not caps:
        return builds(catalog)[0]
    for b in builds(catalog):
        if all(serves(b["arch_list"], cap) for cap in caps):
            return b
    return None


def skip_names(b: dict[str, Any]) -> list[str]:
    return [p["name"] for p in b.get("packages", [])]


def requirements(b: dict[str, Any]) -> str:
    return "".join(f"{p['name']} @ {p['url']} --hash=sha256:{p['sha256']}\n" for p in b.get("packages", []))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 64
    command, path, rest = argv[0], argv[1], argv[2:]
    with open(path, encoding="utf-8") as f:
        catalog = json.load(f)
    if command == "choose":
        # nvidia-smi prints [N/A] or an error line where it cannot report a capability;
        # such a card counts as unknown, and the environment check decides.
        caps = [parse_cap(c) for c in rest if _CAP.match(c.strip())]
        chosen = choose(catalog, caps)
        if chosen is None:
            listed = ", ".join(f"{b['channel']} ({' '.join(b['arch_list'])})" for b in builds(catalog))
            print(f"no torch {catalog['torch']['version']} build here serves compute capability "
                  f"{' '.join(rest)}; listed: {listed}", file=sys.stderr)
            return 2
        print(chosen["channel"])
        return 0
    if command == "skip":
        print("\n".join(skip_names(build(catalog, rest[0]))))
        return 0
    if command == "requirements":
        sys.stdout.write(requirements(build(catalog, rest[0])))
        return 0
    print(f"unknown command {command!r}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
