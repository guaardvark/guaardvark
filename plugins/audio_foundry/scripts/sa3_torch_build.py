"""Which torch build a model's own environment gets, per GPU, and which cards it serves.

Used for every Audio Foundry model with its own environment whose catalog has a "torch"
block: Stable Audio 3 Medium (backends/stable_audio3_files.json) and ACE-Step 1.5
(backends/acestep15_files.json). The block lists the builds in order of preference, each
with the GPU architectures its kernels were compiled for; the first build that serves
every card wins, and a card no build serves is refused before anything is fetched.

stable-audio-3 pins torch 2.7.1 and its uv.lock records the CUDA 12.6 build, which has
no kernels for Blackwell cards (sm_100, sm_120), so its catalog adds a second build: one
that names "packages" replaces the lock's torch, torchaudio and CUDA libraries with
those exact wheels; one without keeps the lock's. ACE-Step 1.5 lists only its lock's
build, which has no kernels below Volta (sm_70).

A catalog may say in plain words which cards that leaves ("cards") and which model to
use on the others ("instead"); refusal() puts both in the reason a person reads.

AMD cards are named by their gfx target ("gfx1100"), read from the ROCm kernel driver's
topology (/sys/class/kfd), since nvidia-smi does not see them. A ROCm build ("platform":
"rocm") lists the gfx targets its kernels were compiled for; a ROCm kernel runs only on
the target it was built for. The model renders on the first GPU torch sees (cuda:0), and
an AMD processor's integrated GPU often sits beside the card (a Radeon 780M next to a
7900 XTX) with a target the wheels may not carry, so for AMD only that first card has to
be served. A ROCm build may also name lock packages to leave out ("skip": the lock's
CUDA-only triton and NVIDIA libraries), which its own wheels replace.

Stdlib only: the setup scripts run it with the interpreter they build with, before torch
exists, and the environment checks run it again inside the built venv.

  sa3_torch_build.py cards
      Print the cards to choose for, one per line: the AMD card models render on (its gfx
      target), when the ROCm driver lists one. NVIDIA cards come from nvidia-smi.
  sa3_torch_build.py choose <catalog> [<compute capability or gfx target> ...]
      Print the chosen build's channel. With no card known, the first build.
      Arguments that are neither (nvidia-smi's [N/A]) are ignored.
      Exit 2 when no listed build serves every card.
  sa3_torch_build.py skip <catalog> <channel>
      Print the package names `uv sync` must leave out for that build, one per line.
  sa3_torch_build.py flash-attn <catalog> <channel>
      Print "yes" when setup installs the catalog's flash-attention wheel for that build,
      "no" for a build marked "flash_attn": false (Stable Audio 3's ROCm build).
  sa3_torch_build.py requirements <catalog> <channel>
      Print a --require-hashes requirements file for that build's own wheels.
  sa3_torch_build.py check <catalog> <channel>
      Read `uv pip check` output on stdin. Exit 0 when every incompatibility it lists is
      one this build makes on purpose: a package pinning one of the build's own wheels at
      the same version with the lock's local label (ace-step requires torch==2.10.0+cu128;
      the ROCm build installs 2.10.0+rocm7.1). Print the others and exit 1.
  sa3_torch_build.py marker <catalog> <channel>
      Print the environment marker for a venv built with that build: the source commit,
      then the torch build and the architectures it has kernels for.
  sa3_torch_build.py refusal <catalog> <model name> [<compute capability or gfx target> ...]
      Print nothing and exit 0 when a listed build serves every card (or none is known);
      otherwise print the reason the model cannot run here and exit 2.

The backend and the sidecar read the marker back (read_marker, card_fit) to tell an
environment built for the cards in this machine from one built for cards since replaced.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Union

_ARCH = re.compile(r"sm_(\d+)[a-z]?$")
_CAP = re.compile(r"(\d+)\.(\d+)$")
_GFX = re.compile(r"gfx[0-9a-f]+$")
# GUAARDVARK_KFD_NODES points elsewhere for tests, which must not see this machine's GPU.
KFD_NODES = "/sys/class/kfd/kfd/topology/nodes"

# An NVIDIA card is its compute capability, an AMD card its gfx target.
Card = Union[tuple[int, int], str]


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


def parse_card(text: str) -> Card | None:
    """'8.9' -> (8, 9); 'gfx1100' -> 'gfx1100'; anything else (nvidia-smi's [N/A]) -> None."""
    text = text.strip()
    if _CAP.match(text):
        return parse_cap(text)
    return text if _GFX.match(text) else None


def show_card(card: Card) -> str:
    return card if isinstance(card, str) else f"{card[0]}.{card[1]}"


def serves(arch_list: Iterable[str], cap: Card) -> bool:
    """True when a build's kernels run on ``cap``.

    A kernel built for sm_XY runs on sm_XZ with Z >= Y (sm_86 code serves sm_89), never
    across a major version. A ROCm kernel runs only on the gfx target it was built for.
    """
    if isinstance(cap, str):
        return cap in arch_list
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


def choose(catalog: dict[str, Any], caps: Iterable[Card]) -> dict[str, Any] | None:
    caps = list(caps)
    if not caps:
        return builds(catalog)[0]
    for b in builds(catalog):
        if all(serves(b["arch_list"], cap) for cap in caps):
            return b
    return None


def uses_flash_attn(b: dict[str, Any]) -> bool:
    """Whether the catalog's flash-attention wheel goes into this build's environment."""
    return bool(b.get("flash_attn", True))


def skip_names(b: dict[str, Any]) -> list[str]:
    return [p["name"] for p in b.get("packages", [])] + list(b.get("skip", []))


def requirements(b: dict[str, Any]) -> str:
    return "".join(f"{p['name']} @ {p['url']} --hash=sha256:{p['sha256']}\n" for p in b.get("packages", []))


_INCOMPATIBLE = re.compile(r"The package `([^`]+)` requires `([A-Za-z0-9_.-]+)==([^`;\s]+)[^`]*`, "
                           r"but `([^`]+)` is installed")


def check_problems(b: dict[str, Any], uv_check_output: str) -> list[str]:
    """The incompatibilities in `uv pip check` output this build does not explain.

    A build with wheels of its own replaces the lock's torch with the same version under
    another local label; a package whose metadata pins the lock's label exactly (ace-step:
    torch==2.10.0+cu128) then reads as incompatible though the version is the one it
    pins. That case, for the build's own packages and its own channel only, is accepted.
    """
    own = {p["name"] for p in b.get("packages", [])}
    problems = []
    for line in uv_check_output.splitlines():
        line = line.strip()
        if not line.startswith("The package "):
            continue
        m = _INCOMPATIBLE.match(line)
        if m:
            name, wanted, installed = m.group(2), m.group(3), m.group(4)
            if (name in own and wanted.split("+")[0] == installed.split("+")[0]
                    and installed.endswith("+" + b["channel"])):
                continue
        problems.append(line)
    return problems


def lock_build(catalog: dict[str, Any]) -> dict[str, Any]:
    """The build the lock installs: the first that brings no wheels of its own."""
    return next((b for b in builds(catalog) if not b.get("packages")), builds(catalog)[0])


def marker(catalog: dict[str, Any], channel: str) -> str:
    b = build(catalog, channel)
    return (f"{catalog['source']['commit']}\n"
            f"torch {catalog['torch']['version']}+{channel}\n"
            f"arch {' '.join(b['arch_list'])}\n")


def read_marker(text: str) -> dict[str, Any]:
    """``{commit, torch, arch_list}`` from a marker. A marker written before the torch build
    was recorded holds the commit alone; torch and arch_list are then None."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    fields = dict(ln.split(" ", 1) for ln in lines[1:] if " " in ln)
    arch = fields.get("arch")
    return {"commit": lines[0] if lines else "", "torch": fields.get("torch"),
            "arch_list": arch.split() if arch else None}


def installed_arch(catalog: dict[str, Any], record: dict[str, Any]) -> list[str]:
    """What the environment's torch has kernels for. A marker without the field predates the
    per-card choice, when every install got the lock's build."""
    return record.get("arch_list") or list(lock_build(catalog)["arch_list"])


def amd_render_card(nodes: str | None = None, environ: dict[str, str] | None = None) -> str | None:
    """The gfx target of the AMD GPU models render on (cuda:0), or None without one.

    The ROCm driver lists its GPUs as topology nodes, in the order HIP numbers them; a
    CPU node has gfx_target_version 0. ROCR_VISIBLE_DEVICES, then HIP_VISIBLE_DEVICES or
    CUDA_VISIBLE_DEVICES pick which of them is device 0. The version is decimal major, minor and stepping
    (110000 is gfx1100, 90010 is gfx90a).
    """
    nodes = nodes or os.environ.get("GUAARDVARK_KFD_NODES") or KFD_NODES
    gpus = []
    for props in sorted(Path(nodes).glob("*/properties"), key=lambda p: int(p.parent.name) if p.parent.name.isdigit() else 0):
        try:
            m = re.search(r"^gfx_target_version\s+(\d+)\s*$", props.read_text(), re.M)
        except OSError:
            continue
        version = int(m.group(1)) if m else 0
        if version:
            gpus.append(f"gfx{version // 10000}{(version // 100) % 100:x}{version % 100:x}")
    environ = os.environ if environ is None else environ
    # As measured with torch 2.14.1+rocm7.2 on a 7900 XTX beside a 780M: ROCR_VISIBLE_DEVICES
    # picks and orders the cards first; HIP_VISIBLE_DEVICES, else CUDA_VISIBLE_DEVICES,
    # then indexes into that list (HIP wins over CUDA). An empty value hides every card.
    hip = environ.get("HIP_VISIBLE_DEVICES")
    for value in (environ.get("ROCR_VISIBLE_DEVICES"), hip if hip is not None else environ.get("CUDA_VISIBLE_DEVICES")):
        gpus = _visible(gpus, value)
    return gpus[0] if gpus else None


def _visible(gpus: list[str], value: str | None) -> list[str]:
    """``gpus`` as a *_VISIBLE_DEVICES value selects them: unset keeps all, empty keeps
    none, a list of indexes picks and orders them. Other forms (UUIDs) are left alone."""
    if value is None:
        return gpus
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not parts:
        return []
    if not all(p.isdigit() for p in parts):
        return gpus
    return [gpus[int(p)] for p in parts if int(p) < len(gpus)]


def gpu_caps(nvidia_smi: str = "nvidia-smi", timeout: float = 5.0,
             kfd_nodes: str | None = None,
             environ: dict[str, str] | None = None) -> list[Card]:
    """The cards a build has to serve: the compute capability of every card nvidia-smi
    lists, else the gfx target of the AMD card models render on; [] when neither says.
    ``environ`` holds the visibility variables (default: this process's environment)."""
    try:
        out = subprocess.run([nvidia_smi, "--query-gpu=compute_cap", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        out = None
    if out is not None and out.returncode == 0:
        caps = [parse_cap(c) for c in out.stdout.split() if _CAP.match(c.strip())]
        if caps:
            return caps
    amd = amd_render_card(kfd_nodes, environ=environ)
    return [amd] if amd else []


def card_fit(catalog: dict[str, Any], record: dict[str, Any],
             caps: Iterable[tuple[int, int]]) -> str | None:
    """None when the environment's torch serves every card (or no card is known);
    "other_card" when another listed build would and a reinstall picks it; "unsupported"
    when no listed build does."""
    caps = list(caps)
    if not caps:
        return None
    arch = installed_arch(catalog, record)
    if all(serves(arch, cap) for cap in caps):
        return None
    return "other_card" if choose(catalog, caps) is not None else "unsupported"


def refusal(catalog: dict[str, Any], name: str, caps: Iterable[tuple[int, int]]) -> str:
    """Why ``name`` cannot run on these cards, for a person to read. Plain about which cards
    it needs when the catalog says ("cards"), and names the model to use instead when the
    catalog gives one that these cards can run ("instead")."""
    caps = list(caps)
    shown = ", ".join(show_card(c) for c in caps)
    what = "" if caps and all(isinstance(c, str) for c in caps) else "compute capability "
    torch = catalog["torch"]
    cards = torch.get("cards")
    if not cards:
        return f"{name} has no build for the graphics card in this machine ({what}{shown})."
    text = f"{name} needs {cards}; the graphics card in this machine is {what}{shown}."
    instead = torch.get("instead")
    if (instead and caps and all(isinstance(c, tuple) for c in caps)
            and all(cap >= parse_cap(instead["min_compute_capability"]) for cap in caps)):
        text += " " + instead["text"]
    return text


def main(argv: list[str]) -> int:
    if argv[:1] == ["cards"]:
        amd = amd_render_card()
        if amd:
            print(amd)
        return 0
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 64
    command, path, rest = argv[0], argv[1], argv[2:]
    with open(path, encoding="utf-8") as f:
        catalog = json.load(f)
    if command == "choose":
        # nvidia-smi prints [N/A] or an error line where it cannot report a capability;
        # such a card counts as unknown, and the environment check decides.
        caps = [c for c in map(parse_card, rest) if c is not None]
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
    if command == "flash-attn":
        print("yes" if uses_flash_attn(build(catalog, rest[0])) else "no")
        return 0
    if command == "requirements":
        sys.stdout.write(requirements(build(catalog, rest[0])))
        return 0
    if command == "marker":
        sys.stdout.write(marker(catalog, rest[0]))
        return 0
    if command == "check":
        text = sys.stdin.read()
        problems = check_problems(build(catalog, rest[0]), text)
        # A failed check that lists no incompatibility in the known form is not explained.
        if problems or "The package " not in text:
            print("\n".join(problems) or text.strip())
            return 1
        return 0
    if command == "refusal":
        if not rest:
            print("refusal needs the model's name", file=sys.stderr)
            return 64
        caps = [c for c in map(parse_card, rest[1:]) if c is not None]
        if choose(catalog, caps) is not None:
            return 0
        print(refusal(catalog, rest[0], caps))
        return 2
    print(f"unknown command {command!r}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
