"""Keep caller-given LoRA paths inside the folders Guaardvark keeps LoRAs in.

A LoRA named by a bare file name is ComfyUI's to find in its own folders. A path
is accepted only inside the roots ``comfyui_zimage_lora`` links from (the Cast
Library's ``training/loras``, Guaardvark's models folder, ComfyUI's models tree and
its LoRA folder); anything
else would be read, loaded or linked into ComfyUI from wherever the request
pointed. One list of roots, kept in ``comfyui_zimage_lora._library_roots``.

The check is lexical (``path_guard``) so a library folder the operator symlinked
to another disk keeps working. A path whose last component is itself a symlink
must also point inside a root (or a root's resolved form), so a link dropped in a
library folder cannot stand in for a file elsewhere.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional

from backend.services import comfyui_zimage_lora as _zlib
from backend.utils.path_guard import PathEscapesRoot, contained_path

OUTSIDE_LIBRARY = _zlib._OUTSIDE_LIBRARY

_FIND_LORAS_DIR = object()


class LoraOutsideLibrary(ValueError):
    """A LoRA path that lies outside Guaardvark's model and Cast Library folders."""


def _default_loras_dir() -> Optional[Path]:
    try:
        from backend.services.comfyui_image_generator import _comfyui_loras_dir
        return _comfyui_loras_dir()
    except Exception:  # noqa: BLE001 — ComfyUI's folder is one root among several
        return None


def _contained_in_any(roots: Iterable[str], absolute: str) -> Optional[str]:
    """``absolute`` as returned by ``contained_path`` for the first root holding it."""
    for root in roots:
        try:
            return contained_path(root, absolute)
        except PathEscapesRoot:
            continue
    return None


def is_bare_name(path) -> bool:
    """True when ``path`` is a plain file name with no folder part."""
    raw = os.fspath(path)
    return raw == os.path.basename(raw)


def library_lora_file(path, loras_dir=_FIND_LORAS_DIR) -> Optional[Path]:
    """``path`` as an absolute path when it lies inside the LoRA library, else None.

    ``loras_dir`` is ComfyUI's LoRA folder; left out, the running ComfyUI's is
    looked up. Bare names are not library files: callers pass them through."""
    if loras_dir is _FIND_LORAS_DIR:
        loras_dir = _default_loras_dir()
    roots = _zlib._library_roots(loras_dir)
    absolute = os.path.abspath(os.fspath(path))
    resolved_roots = [os.path.realpath(r) for r in roots]
    all_roots = roots + resolved_roots
    inside = _contained_in_any(all_roots, absolute)
    if inside is None:
        return None
    if os.path.islink(inside) and _contained_in_any(all_roots, os.path.realpath(inside)) is None:
        return None
    return Path(inside)


def lora_path_problem(path, loras_dir=_FIND_LORAS_DIR) -> Optional[str]:
    """Why ``path`` cannot be used as a LoRA, in a sentence for the person, or None.

    Empty values and bare names pass (ComfyUI looks bare names up itself)."""
    raw = os.fspath(path or "").strip()
    if not raw or is_bare_name(raw):
        return None
    if library_lora_file(raw, loras_dir) is None:
        return f"Can't use LoRA {os.path.basename(raw)}. {OUTSIDE_LIBRARY}"
    return None


def require_library_loras(paths: Iterable, loras_dir=_FIND_LORAS_DIR) -> None:
    """Raise :class:`LoraOutsideLibrary` for the first path outside the library."""
    if loras_dir is _FIND_LORAS_DIR:
        loras_dir = _default_loras_dir()
    for p in paths or []:
        if not isinstance(p, (str, os.PathLike)):
            continue
        problem = lora_path_problem(p, loras_dir)
        if problem:
            raise LoraOutsideLibrary(problem)
