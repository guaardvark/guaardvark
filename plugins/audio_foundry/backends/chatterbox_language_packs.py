"""The optional language packs some Chatterbox Multilingual languages need.

chatterbox-tts prepares Hebrew, Russian and Chinese text with a helper before
the model reads it (vowel marks, stress marks, word boundaries). Without the
helper the text goes in bare, which the model was not trained on, so such a
language is offered only once its pack is installed. The packs are listed in
``chatterbox_mtl_files.json`` under ``language_packs``; each language names
its pack with ``pack``.

A language whose pack made no measurable difference carries
``"pack_required": false``: it is offered without the pack, and uses the
pack once installed. The measurement sits in the pack's ``measured``.

A pack is a hash-pinned requirements file for the plugin venv and, for some,
model files with their sizes and sha256, fetched by the Manage-models Install
into ``local_dir`` under the repo root. Generation reads those files only.

Standard library only: the main backend loads this module by path
(backend/services/audio_foundry_models.py), as it does kokoro_voices.py.
"""

from __future__ import annotations

import importlib.util
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

CATALOG_PATH = Path(__file__).with_name("chatterbox_mtl_files.json")


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    with CATALOG_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def packs() -> dict[str, dict[str, Any]]:
    return load_catalog().get("language_packs") or {}


def pack_id_for(code: str) -> Optional[str]:
    """The pack a language needs, or None when it speaks without one."""
    return (load_catalog()["languages"].get(code) or {}).get("pack")


def pack_required(code: str) -> bool:
    """Whether the language is refused until its pack is installed."""
    entry = load_catalog()["languages"].get(code) or {}
    return bool(entry.get("pack")) and entry.get("pack_required", True)


def pack_dir(pack_id: str, repo_root: Path) -> Path:
    return Path(repo_root) / packs()[pack_id]["local_dir"]


def pack_files(pack: dict[str, Any], repo_root: Path) -> dict[str, tuple[Path, int]]:
    """``{name: (path, bytes)}`` of what generation reads from a pack's folder.

    A file published as an archive is listed by what it unpacks to.
    """
    out: dict[str, tuple[Path, int]] = {}
    if not pack.get("files"):
        return out
    folder = Path(repo_root) / pack["local_dir"]
    for name, spec in pack["files"].items():
        if spec.get("unpack_to"):
            for inner, size in spec["unpacked"].items():
                out[f"{spec['unpack_to']}/{inner}"] = (folder / spec["unpack_to"] / inner, int(size))
        else:
            out[name] = (folder / name, int(spec["bytes"]))
    return out


def missing_files(pack: dict[str, Any], repo_root: Path) -> list[str]:
    """A pack's files absent from this machine or not their published size."""
    missing = []
    for name, (path, size) in pack_files(pack, repo_root).items():
        try:
            if path.stat().st_size != size:
                missing.append(name)
        except OSError:
            missing.append(name)
    return missing


def missing_modules(pack: dict[str, Any]) -> list[str]:
    """A pack's modules that this interpreter cannot import (run in the sidecar's venv)."""
    return [m for m in pack.get("modules") or [] if importlib.util.find_spec(m) is None]
