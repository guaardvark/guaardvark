"""Z-Image LoRAs on ComfyUI's Z-Image graph: which weights ComfyUI places, and the
name it loads each file under.

ComfyUI places a Z-Image LoRA weight only when its module name is one it maps
(ComfyUI 0.46, ``comfy/lora.py`` ``model_lora_keys_unet``):

- a Diffusers module name such as ``layers.0.attention.to_q``, bare or prefixed
  ``diffusion_model.`` or ``transformer.``, or ``lycoris_`` with dots written as
  underscores (the ``comfy.model_base.Lumina2`` block, built from
  ``comfy.utils.z_image_to_diffusers``; ``to_q``/``to_k``/``to_v`` land on thirds
  of the fused ``attention.qkv``);
- ComfyUI's own module name such as ``layers.0.attention.qkv``, prefixed
  ``diffusion_model.``, or ``lora_unet_`` with dots written as underscores (the
  generic block at the top of that function).

Any other weight is logged as "lora key not loaded" and the render goes on
without it, so a file can look applied and change little or nothing. Spellings
the offline engine reads but ComfyUI does not (kohya ``lora_unet_layers_0_attention_to_q``,
PEFT ``base_model.model.``, the dotted ``to.q`` some trainers write, ``transformer.``
on ComfyUI's own names) are renamed into a copy ComfyUI places in full. A file
with weights no spelling places is refused with the reason, the same way the
offline engine refuses a LoRA whose weights land nowhere.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# Z-Image Turbo's transformer (transformer/config.json): 30 main layers and 2 of
# each refiner. ComfyUI maps only the blocks the loaded model has.
ZIMAGE_LAYERS = 30
ZIMAGE_REFINER_LAYERS = 2

# Bumped when the renaming changes, so copies written by an older rule are redone.
_COPY_VERSION = "1"
_COPY_TAG = "comfyui"

# Diffusers name -> ComfyUI name inside one block (z_image_to_diffusers.add_block_keys).
# to_q/to_k/to_v all land on ComfyUI's fused qkv.
_BLOCK_MAP = {
    "attention.to_q": "attention.qkv",
    "attention.to_k": "attention.qkv",
    "attention.to_v": "attention.qkv",
    "attention.norm_q": "attention.q_norm",
    "attention.norm_k": "attention.k_norm",
    "attention.to_out.0": "attention.out",
    "attention_norm1": "attention_norm1",
    "attention_norm2": "attention_norm2",
    "feed_forward.w1": "feed_forward.w1",
    "feed_forward.w2": "feed_forward.w2",
    "feed_forward.w3": "feed_forward.w3",
    "ffn_norm1": "ffn_norm1",
    "ffn_norm2": "ffn_norm2",
}
_ADALN = {"adaLN_modulation.0": "adaLN_modulation.0"}
# Outside the blocks (z_image_to_diffusers MAP_BASIC, ".weight" rows only).
_BASIC_MAP = {
    "all_final_layer.2-1.linear": "final_layer.linear",
    "all_final_layer.2-1.adaLN_modulation.1": "final_layer.adaLN_modulation.1",
    "all_x_embedder.2-1": "x_embedder",
    "cap_embedder.0": "cap_embedder.0",
    "cap_embedder.1": "cap_embedder.1",
    "t_embedder.mlp.0": "t_embedder.mlp.0",
    "t_embedder.mlp.2": "t_embedder.mlp.2",
}

# What follows a module name in a LoRA file, for every adapter type ComfyUI's
# weight_adapter package and load_lora read. Longest first, so ".lora_A.weight"
# is not taken for ".lora_A".
_SUFFIXES = tuple(sorted((
    ".lora_up.weight", ".lora_down.weight", ".lora_mid.weight",
    "_lora.up.weight", "_lora.down.weight",
    ".lora_A.weight", ".lora_B.weight",
    ".lora.up.weight", ".lora.down.weight",
    ".lora_A", ".lora_B",
    ".lora_linear_layer.up.weight", ".lora_linear_layer.down.weight",
    ".lora_A.default.weight", ".lora_B.default.weight",
    ".alpha", ".dora_scale", ".reshape_weight",
    ".diff", ".diff_b", ".w_norm", ".b_norm", ".set_weight",
    ".lokr_w1", ".lokr_w2", ".lokr_w1_a", ".lokr_w1_b", ".lokr_w2_a", ".lokr_w2_b", ".lokr_t2",
    ".hada_w1_a", ".hada_w1_b", ".hada_w2_a", ".hada_w2_b", ".hada_t1", ".hada_t2",
    ".oft_blocks", ".rescale", ".a1.weight", ".a2.weight", ".b1.weight", ".b2.weight",
), key=len, reverse=True))
# The low-rank "down" half: its first dimension is the rank.
_DOWN_SUFFIXES = (".lora_A.weight", ".lora_down.weight", "_lora.down.weight",
                  ".lora.down.weight", ".lora_A", ".lora_linear_layer.down.weight",
                  ".lora_A.default.weight")

# Prefixes stripped before a name is matched loosely.
_LOOSE_PREFIXES = ("transformer.base_model.model.", "base_model.model.",
                   "diffusion_model.", "transformer.", "lora_unet_", "lycoris_")
# Text-encoder weights. LoraLoaderModelOnly never applies them, and the offline
# engine loads only the transformer, so both engines leave them out.
_TEXT_ENCODER = re.compile(r"^(?:lora_te\d?_|text_encoders?[._]|te\d?[._]|lora_te_)")

_SPLIT_ATTN = re.compile(r"^(?P<block>.+\.attention)\.to_(?P<p>[qkv])$")
_FUSED_ATTN = re.compile(r"^(?P<block>.+\.attention)\.qkv$")
_SPLIT_OUT = re.compile(r"^(?P<block>.+\.attention)\.to_out\.0$")
_FUSED_OUT = re.compile(r"^(?P<block>.+\.attention)\.out$")


def _blocks():
    for i in range(ZIMAGE_LAYERS):
        yield f"layers.{i}", True
    for i in range(ZIMAGE_REFINER_LAYERS):
        yield f"noise_refiner.{i}", True
        # The context refiner is built without modulation, so it has no adaLN.
        yield f"context_refiner.{i}", False


def _module_tables():
    """(diffusers -> comfy, set of comfy names) for every Z-Image module."""
    to_comfy: dict[str, str] = {}
    for block, adaln in _blocks():
        rows = dict(_BLOCK_MAP, **(_ADALN if adaln else {}))
        for d, c in rows.items():
            to_comfy[f"{block}.{d}"] = f"{block}.{c}"
    to_comfy.update(_BASIC_MAP)
    return to_comfy, set(to_comfy.values())


_DIFFUSERS_TO_COMFY, _COMFY_NAMES = _module_tables()


def _accepted_names() -> frozenset:
    """Every module spelling ComfyUI's Z-Image key map places, as written there."""
    names = set()
    for d in _DIFFUSERS_TO_COMFY:
        names.update((d, f"diffusion_model.{d}", f"transformer.{d}",
                      "lycoris_" + d.replace(".", "_")))
    for c in _COMFY_NAMES:
        names.update((f"diffusion_model.{c}", "lora_unet_" + c.replace(".", "_")))
    return frozenset(names)


_ACCEPTED = _accepted_names()


def _squash(name: str) -> str:
    return name.replace(".", "").replace("_", "")


def _loose_table() -> dict[str, str]:
    """Separator-free spelling -> the name a converted copy uses. Diffusers names
    keep their Diffusers form; ComfyUI-only names (qkv, out, final_layer...) keep
    ComfyUI's."""
    table: dict[str, str] = {}
    for d in _DIFFUSERS_TO_COMFY:
        table[_squash(d)] = f"diffusion_model.{d}"
    for c in _COMFY_NAMES:
        table.setdefault(_squash(c), f"diffusion_model.{c}")
    return table


_LOOSE = _loose_table()


def split_key(key: str) -> tuple[Optional[str], str]:
    """(module, suffix) of a LoRA weight name; module None when the suffix is unknown."""
    for suffix in _SUFFIXES:
        if key.endswith(suffix) and len(key) > len(suffix):
            return key[: -len(suffix)], suffix
    return None, ""


def _loose(module: str) -> Optional[str]:
    """The one spelling every way of writing this module reduces to, or None."""
    loose = module
    stripped = True
    while stripped:
        stripped = False
        for prefix in _LOOSE_PREFIXES:
            if loose.startswith(prefix):
                loose = loose[len(prefix):]
                stripped = True
    # PEFT's adapter name between the module and its suffix.
    loose = re.sub(r"\.default$", "", loose)
    return _LOOSE.get(_squash(loose))


def _canonical(module: str) -> Optional[str]:
    """The name ComfyUI places this module under, or None when no spelling fits."""
    return module if module in _ACCEPTED else _loose(module)


@dataclass
class LoraPlan:
    """What it takes for ComfyUI's Z-Image graph to place every weight of one file."""
    renames: dict = field(default_factory=dict)   # key -> new key (only keys that change)
    drops: list = field(default_factory=list)     # keys left out of a copy
    alphas: dict = field(default_factory=dict)    # new ".alpha" key -> value
    unplaced: list = field(default_factory=list)  # keys no spelling places
    # Left out of a copy too, but no reason on their own to write one: ComfyUI
    # only logs them as not loaded.
    text_encoder: list = field(default_factory=list)
    duplicate: Optional[tuple] = None             # the two keys behind a "same weight twice" refusal
    problem: Optional[str] = None

    @property
    def needs_copy(self) -> bool:
        return bool(self.renames or self.drops or self.alphas)


def _adapter_metadata(meta: dict | None) -> dict:
    """The Diffusers ``lora_adapter_metadata`` a file declares (``r``, ``lora_alpha``,
    ``alpha_pattern``), with any ``transformer.`` prefix removed."""
    raw = (meta or {}).get("lora_adapter_metadata")
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (TypeError, ValueError):
        return {}
    out = {}
    for k, v in data.items():
        out[k[len("transformer."):] if k.startswith("transformer.") else k] = v
    return out


def _declared_alpha(module: str, adapter_meta: dict) -> Optional[float]:
    """The alpha a PEFT config gives this module: an ``alpha_pattern`` match
    (PEFT's ``(.*\\.)?<pattern>$`` rule), else ``lora_alpha``."""
    bare = module[len("diffusion_model."):] if module.startswith("diffusion_model.") else module
    for pattern, value in (adapter_meta.get("alpha_pattern") or {}).items():
        try:
            if re.match(rf"(.*\.)?({pattern})$", bare):
                return float(value)
        except re.error:
            continue
    alpha = adapter_meta.get("lora_alpha")
    return float(alpha) if alpha is not None else None


def plan_lora(header: dict) -> LoraPlan:
    """How to make ComfyUI's Z-Image graph place every weight named in a
    safetensors ``header`` (names -> {"shape": ...}, plus ``__metadata__``)."""
    plan = LoraPlan()
    keys = [k for k in header if k != "__metadata__"]
    target: dict[str, str] = {}
    for key in keys:
        if _TEXT_ENCODER.match(key):
            plan.text_encoder.append(key)
            continue
        module, suffix = split_key(key)
        canon = _canonical(module) if module else None
        if canon is None:
            plan.unplaced.append(key)
            continue
        target[key] = canon + suffix
    if keys and not target and not plan.unplaced:
        plan.problem = "It holds only text-encoder weights, which the Z-Image graph does not load."
        return plan
    if plan.unplaced:
        plan.problem = _unplaced_problem(keys, plan.unplaced)
        return plan

    # A block carrying both ComfyUI's fused qkv/out and the split Diffusers
    # projections holds the same update twice (some trainers write both); ComfyUI
    # would add it twice. Keep the split copy, as Diffusers does.
    canon_modules = {split_key(t)[0] for t in target.values()}
    split_blocks = {m.group("block") for m in map(_SPLIT_ATTN.match, canon_modules) if m}
    split_out = {m.group("block") for m in map(_SPLIT_OUT.match, canon_modules) if m}
    seen: dict[str, str] = {}
    for key, new in list(target.items()):
        module, suffix = split_key(new)
        fused = _FUSED_ATTN.match(module)
        out = _FUSED_OUT.match(module)
        if (fused and fused.group("block") in split_blocks) or (out and out.group("block") in split_out):
            plan.drops.append(key)
            del target[key]
            continue
        # Two accepted spellings of one module (transformer. and diffusion_model.)
        # land on the same weight too, so compare what they reduce to.
        same = (_loose(module) or module) + suffix
        if same in seen:
            plan.duplicate = (seen[same], key)
            plan.problem = "It holds the same weight twice, so it is not clear which one the LoRA means."
            return plan
        seen[same] = key
    plan.renames = {k: v for k, v in target.items() if k != v}

    adapter_meta = _adapter_metadata(header.get("__metadata__"))
    if adapter_meta and not any(split_key(t)[1] == ".alpha" for t in target.values()):
        # Diffusers reads lora_alpha from the file's metadata; ComfyUI reads only
        # ".alpha" weights and otherwise applies the update at alpha == rank.
        for key, new in target.items():
            module, suffix = split_key(new)
            if suffix not in _DOWN_SUFFIXES:
                continue
            shape = (header.get(key) or {}).get("shape") or []
            alpha = _declared_alpha(module, adapter_meta)
            if alpha is not None and shape and float(shape[0]) != alpha:
                plan.alphas[f"{module}.alpha"] = alpha
    return plan


def _unplaced_problem(keys: list, unplaced: list) -> str:
    if len(unplaced) == len(keys):
        from backend.services.zimage_lora_check import zimage_lora_problem
        why = zimage_lora_problem(keys)
        lead = "None of its weights have anywhere to go in this model, so it would change nothing."
        # zimage_lora_problem speaks for the offline engine; its other-model and
        # not-a-LoRA verdicts hold here too, its LoKr/LoHa verdicts do not.
        if why and "LoKr" not in why and "LoHa" not in why:
            return f"{lead} {why}"
        return lead
    return (
        f"{len(unplaced)} of its {len(keys)} weights have nowhere to go in this model, "
        "so the picture would not be what the LoRA makes. It may be saved in a layout "
        "ComfyUI cannot read; look for another copy of it made for Z-Image."
    )


def _log_plan(name: str, plan: LoraPlan) -> None:
    """The key names behind a refusal, for whoever reads the log; the message
    the person sees leaves them out."""
    if plan.unplaced:
        logger.warning("LoRA %s: %d weights ComfyUI's Z-Image key map does not place, e.g. %s",
                       name, len(plan.unplaced), ", ".join(plan.unplaced[:5]))
    if plan.duplicate:
        logger.warning("LoRA %s: %s and %s are the same weight", name, *plan.duplicate)


def read_header(path) -> dict:
    """A local .safetensors header: tensor names -> info, plus ``__metadata__``."""
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8:
            raise ValueError("file is shorter than a safetensors header")
        (size,) = struct.unpack("<Q", head)
        if not 0 < size <= 100 * 1024 * 1024:
            raise ValueError("no safetensors header")
        return json.loads(f.read(size))


def _source_id(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:10]


def _stamp(path: Path) -> str:
    st = path.stat()
    return f"{_COPY_VERSION}:{st.st_size}:{st.st_mtime_ns}"


def _write_copy(src: Path, dest: Path, plan: LoraPlan) -> None:
    """Write ``src`` with ``plan`` applied to ``dest`` (tensors untouched, on the CPU)."""
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    tensors = {}
    with safe_open(str(src), framework="pt", device="cpu") as f:
        meta = dict(f.metadata() or {})
        dropped = set(plan.drops) | set(plan.text_encoder)
        for key in f.keys():
            if key in dropped:
                continue
            tensors[plan.renames.get(key, key)] = f.get_tensor(key)
    for key, value in plan.alphas.items():
        tensors[key] = torch.tensor(value, dtype=torch.float32)
    meta["guaardvark_source"] = src.name
    meta["guaardvark_stamp"] = _stamp(src)
    # A temp name per writer: another process writing the same copy never moves
    # this file away mid-write, and os.replace swaps a whole file in either way.
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        save_file(tensors, str(tmp), metadata=meta)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_is_current(dest: Path, src: Path) -> bool:
    try:
        meta = read_header(dest).get("__metadata__") or {}
    except (OSError, ValueError):
        return False
    return meta.get("guaardvark_stamp") == _stamp(src)


# Batch rows render on worker threads, so two can ask for the same LoRA at once.
# Linking is quick and shares one lock; a copy is written under a lock of its own
# so one slow write does not hold up other LoRAs. Other processes are covered by
# _claim treating a name someone else just made as made.
_LINK_LOCK = threading.Lock()
_COPY_LOCKS: dict[str, threading.Lock] = {}
_COPY_LOCKS_GUARD = threading.Lock()


def _copy_lock(dest: Path) -> threading.Lock:
    with _COPY_LOCKS_GUARD:
        return _COPY_LOCKS.setdefault(str(dest), threading.Lock())


def _points_at(target: Path, src: Path) -> bool:
    try:
        return target.exists() and target.resolve() == src.resolve()
    except OSError:
        return False


def _comfyui_external() -> bool:
    """True when ComfyUI runs outside this backend (GUAARDVARK_COMFYUI_EXTERNAL).

    It then sees only its own models folder, so a link from there to a file under
    Guaardvark's data folder dangles for it."""
    try:
        from backend.plugins.plugin_manager import comfyui_is_external
        return comfyui_is_external()
    except Exception:  # noqa: BLE001 — without the plugin manager, keep linking
        return False


def _moved_name(src: Path, loras_dir: Optional[Path]) -> Optional[str]:
    """The name ComfyUI loads ``src`` by when ``src`` is the link left behind by a
    move into ``loras_dir`` (see ``_move_into``), else None."""
    if loras_dir is None or not src.is_symlink():
        return None
    try:
        real = src.resolve(strict=True)
        folder = loras_dir.resolve()
    except OSError:
        return None
    return real.name if real.parent == folder else None


def moved_lora_problem(path) -> Optional[str]:
    """Why a LoRA that was moved into ComfyUI's folder cannot be loaded, or None.

    The old path is then a link into the shared models volume; when that volume
    is not mounted the link dangles and ComfyUI would only say "not found".

    Only paths inside the library are looked at (by where the path itself lies;
    its target is the thing that may be missing), so no other link is read."""
    raw = os.fspath(path)
    if raw == os.path.basename(raw):
        return None  # a bare name is ComfyUI's to find
    from backend.services.lora_library_paths import _contained_in_any, _default_loras_dir
    roots = _library_roots(_default_loras_dir())
    if _contained_in_any(roots + [os.path.realpath(r) for r in roots], os.path.abspath(raw)) is None:
        return None
    p = Path(raw)
    if not p.is_symlink() or p.exists():
        return None
    where = Path(os.readlink(p))
    return (
        f"Can't use LoRA {p.name}. It was moved to {where} so ComfyUI can read it, and "
        f"that file is not there. Check that ComfyUI's models folder is mounted at "
        f"{where.parent}."
    )


def _same_bytes(a: Path, b: Path) -> bool:
    import filecmp
    try:
        return a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _link_back(src: Path, target: Path) -> None:
    """Replace the file at ``src`` with a link to ``target`` in one rename, so
    ``src`` always names a whole LoRA."""
    tmp = src.with_name(f".{src.name}.{os.getpid()}.link")
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target.absolute())
    os.replace(tmp, src)


def _move_into(target: Path, src: Path) -> None:
    """Move the LoRA at ``src`` to ``target`` and leave a link at ``src``.

    The file is written under a hidden name first (ComfyUI lists only
    ``.safetensors``) and renamed into place, then ``src`` is swapped for the
    link. Each step leaves a whole file under both names; a move cut short
    between the two is finished by the next claim (``_claim``)."""
    tmp = target.with_name(f".{target.name}.{os.getpid()}.moving")
    tmp.unlink(missing_ok=True)
    try:
        try:
            os.link(src, tmp)  # same filesystem: no copy needed
        except OSError:
            shutil.copy2(src, tmp)  # another mount (EXDEV) or no hard links
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    _link_back(src, target)


def _claim(target: Path, src: Path) -> bool:
    """Make ``target`` load ``src``. True when it does: placed here, already, or
    by a render that got there first; False when the name holds another file.

    With an external ComfyUI the file is moved to ``target`` and ``src`` becomes a
    link to it (one copy on disk, every stored path still works); otherwise
    ``target`` is a link to ``src``."""
    if target.is_symlink() and not target.exists():
        # Dangling: the file it named moved or was removed.
        target.unlink(missing_ok=True)
    move = _comfyui_external() and not src.is_symlink()
    if target.exists():
        if _points_at(target, src):
            return True
        if move and not target.is_symlink() and _same_bytes(target, src):
            # A move that stopped before the link went in: finish it.
            _link_back(src, target)
            return True
        return False
    if move:
        try:
            _move_into(target, src)
        except OSError as e:
            raise _failure(
                f"Can't use LoRA {src.name} on Z-Image in ComfyUI. Moving it into "
                f"ComfyUI's LoRA folder {target.parent} failed ({e})."
            ) from e
        logger.info("Moved LoRA %s into ComfyUI's LoRA folder as %s", src, target.name)
        return True
    try:
        target.symlink_to(src.resolve())
    except FileExistsError:
        return _points_at(target, src)
    logger.info("Linked LoRA %s into ComfyUI as %s", src, target.name)
    return True


def _hashed_link_name(src: Path) -> str:
    return f"{src.stem}.{_source_id(src)}{src.suffix}"


def _copy_name(src: Path) -> str:
    return f"{src.stem}.{_COPY_TAG}-{_source_id(src)}.safetensors"


def _link(src: Path, loras_dir: Path) -> str:
    """Make ``src`` loadable from ``loras_dir``; returns the name ComfyUI loads it by.

    The basename when it is free or already this file; otherwise a name carrying a
    hash of the source path, so two LoRAs that share a filename (Hub repos often
    ship ``pytorch_lora_weights.safetensors``) never load as each other.
    """
    moved = _moved_name(src, loras_dir)
    if moved is not None:
        # Already moved there: load it by the name it got, no second name.
        return moved
    with _LINK_LOCK:
        for name in (src.name, _hashed_link_name(src)):
            if _claim(loras_dir / name, src):
                return name
    raise _failure(
        f"Can't use LoRA {src.name} on Z-Image in ComfyUI. ComfyUI's LoRA folder already "
        f"has other files under both names it could load it by ({src.name} and "
        f"{_hashed_link_name(src)})."
    )


def place_in_loras_dir(src: Path, loras_dir: Path) -> str:
    """Make the LoRA at ``src`` loadable from ``loras_dir``; returns its name there.

    The one placement both ``comfy_lora_name`` and
    ``comfyui_image_generator.ensure_lora_in_comfyui`` use."""
    return _link(src, loras_dir)


def comfy_entries(path, loras_dir: Optional[Path]) -> list[Path]:
    """The links and renamed copy ``comfy_lora_name`` made in ``loras_dir`` for the
    LoRA at ``path``, and the file itself when a move put it there.

    Only entries that are this file's: a link that points at it, and a copy whose
    metadata names it. Anything else under those names is left out.
    """
    if loras_dir is None:
        return []
    src = _library_file(path, loras_dir)
    if src is None:
        # Links and copies are only ever made for files inside the library.
        return []
    moved = _moved_name(src, loras_dir)
    found = [loras_dir / moved] if moved is not None else []
    wanted = src.resolve()
    for name in (src.name, _hashed_link_name(src)):
        target = loras_dir / name
        try:
            if target.is_symlink() and Path(os.readlink(target)) == wanted:
                found.append(target)
        except OSError as e:
            logger.warning("Could not read LoRA link %s: %s", target, e)
    copy = loras_dir / _copy_name(src)
    if copy.is_file() and not copy.is_symlink():
        try:
            meta = read_header(copy).get("__metadata__") or {}
        except (OSError, ValueError):
            meta = {}
        if meta.get("guaardvark_source") == src.name:
            found.append(copy)
    return found


def remove_comfy_entries(path, loras_dir: Optional[Path]) -> list[str]:
    """Remove ``comfy_entries`` of the LoRA at ``path``; returns the paths removed.

    Call it before deleting the LoRA file itself."""
    if loras_dir is None:
        return []
    src = _library_file(path, loras_dir)
    if src is None:
        return []
    copy = loras_dir / _copy_name(src)
    with _copy_lock(copy):
        # Listed before the release: the copy's name hashes the resolved source, and
        # for a moved LoRA that is the moved file, which the release takes away.
        entries = comfy_entries(src, loras_dir)
        removed: list[str] = release_moved_lora(src, loras_dir)
        with _LINK_LOCK:
            for target in entries:
                if str(target) in removed:
                    continue
                try:
                    target.unlink()
                except OSError as e:
                    logger.warning("Could not remove %s: %s", target, e)
                    continue
                removed.append(str(target))
    return removed


def release_moved_lora(path, loras_dir: Optional[Path]) -> list[str]:
    """When ``path`` is the link a move into ``loras_dir`` left behind, remove the
    moved file and the link; returns the paths removed.

    Call it before a LoRA is deleted or a new file is written under its name, so
    the moved original does not stay behind in ComfyUI's folder."""
    src = Path(os.fspath(path))
    name = _moved_name(src, loras_dir)
    if name is None:
        return []
    removed: list[str] = []
    with _LINK_LOCK:
        for p in (loras_dir / name, src):
            try:
                p.unlink()
                removed.append(str(p))
            except FileNotFoundError:
                continue
            except OSError as e:
                logger.warning("Could not remove moved LoRA %s: %s", p, e)
    return removed


def _library_roots(loras_dir: Optional[Path]) -> list[str]:
    """Folders a LoRA may be read from and linked out of: the Cast Library
    (trained and imported LoRAs, ``training/loras``), the offline engine's
    models folder (LoRAs added in Manage Image Models), ComfyUI's models tree
    and ComfyUI's LoRA folder. Uploads, outputs and the rest of the data folder
    are not among them."""
    checkout_data = Path(__file__).resolve().parents[2] / "data"
    # The checkout's own data/ too: the offline engine keeps its models there
    # whatever GUAARDVARK_ROOT says (OfflineImageGenerator.models_dir).
    data_dirs = [str(checkout_data)]
    try:
        from backend.config import GUAARDVARK_ROOT, STORAGE_DIR
        data_dirs += [str(STORAGE_DIR), os.path.join(str(GUAARDVARK_ROOT), "data")]
    except Exception:  # noqa: BLE001 — config may be unavailable outside the app
        pass
    roots: list[str] = []
    for d in data_dirs:
        for sub in (os.path.join("training", "loras"), "models"):
            root = os.path.join(d, sub)
            if root not in roots:
                roots.append(root)
    try:
        from backend.services.video_model_registry import comfyui_models_dir
        roots.append(str(comfyui_models_dir()))
    except Exception:  # noqa: BLE001
        pass
    if loras_dir is not None:
        roots.append(str(loras_dir))
    return roots


def _library_file(path, loras_dir: Optional[Path]) -> Optional[Path]:
    """``path`` as an absolute path when it lies inside one of ``_library_roots``,
    else None. The same check as ``lora_library_paths.library_lora_file``: a
    library folder the operator symlinked to another disk counts as inside
    whichever way the path names it, and a link dropped in a library folder must
    itself point inside one."""
    from backend.services.lora_library_paths import library_lora_file
    return library_lora_file(path, loras_dir)


_OUTSIDE_LIBRARY = (
    "The file is outside Guaardvark's model and Cast Library folders. Add it in "
    "Manage Image Models or the Cast Library first."
)


def _failure(message: str) -> RuntimeError:
    from backend.services.job_types import RenderErrorKind, RenderFailure
    return RuntimeError(RenderFailure(RenderErrorKind.INVALID_REQUEST, message))


_NO_FOLDER = (
    "Its weights need renaming into a copy ComfyUI can read, and ComfyUI's LoRA "
    "folder could not be found. Check that ComfyUI is installed through Guaardvark."
)


def _checked_plan(src: Path, loras_dir: Optional[Path]) -> tuple[Optional[LoraPlan], Optional[str]]:
    """(plan, None) when ComfyUI's Z-Image graph can load ``src`` (a local file),
    else (plan or None, the reason in plain sentences)."""
    if src.suffix.lower() != ".safetensors":
        return None, "It is not a .safetensors file."
    try:
        header = read_header(src)
    except (OSError, ValueError) as e:
        logger.warning("LoRA %s: header unreadable: %s", src, e)
        return None, "It could not be read as a .safetensors file."
    plan = plan_lora(header)
    if plan.problem:
        _log_plan(src.name, plan)
        return plan, plan.problem
    if loras_dir is None and plan.needs_copy:
        logger.warning("LoRA %s needs a renamed copy and no ComfyUI models/loras folder was "
                       "found; GUAARDVARK_COMFYUI_LORAS_DIR names it explicitly", src.name)
        return plan, _NO_FOLDER
    return plan, None


def intake_problem(path, loras_dir: Optional[Path]) -> Optional[str]:
    """Why ComfyUI's Z-Image graph cannot load the LoRA at ``path``, in plain
    sentences for the person, or None. The same check ``comfy_lora_name`` makes
    at render time, so a batch is refused once instead of failing every row."""
    raw = os.fspath(path)
    if raw == os.path.basename(raw):
        return None
    src = _library_file(raw, loras_dir)
    if src is None:
        return _OUTSIDE_LIBRARY
    if not src.is_file():
        return None
    return _checked_plan(src, loras_dir)[1]


def comfy_lora_name(path: str, loras_dir: Optional[Path]) -> str:
    """The ``lora_name`` the Z-Image graph loads ``path`` by, after checking that
    ComfyUI places every weight in it and writing a renamed copy when needed.

    Raises a RenderFailure (INVALID_REQUEST) with the reason when it cannot.
    A bare file name, or a path that is not a local file, passes through as its
    basename (a name already in ComfyUI's own LoRA folders; ComfyUI checks it). A
    path outside ``_library_roots`` is refused: it would be read here and linked
    into ComfyUI's LoRA folder.
    """
    raw = os.fspath(path)
    name = os.path.basename(raw)
    if raw == name:
        return name
    missing = moved_lora_problem(raw)
    if missing:
        # Checked before the full library test, which also wants a link's target
        # inside the library: without the volume that target is gone and the
        # message would be "outside the library". moved_lora_problem itself only
        # reads links that lie in the library.
        raise _failure(missing)
    src = _library_file(raw, loras_dir)
    if src is None:
        raise _failure(f"Can't use LoRA {name} on Z-Image in ComfyUI. {_OUTSIDE_LIBRARY}")
    if not src.is_file():
        return src.name
    plan, why = _checked_plan(src, loras_dir)
    if why is not None:
        raise _failure(f"Can't use LoRA {src.name} on Z-Image in ComfyUI. {why}")
    if plan.text_encoder:
        logger.info("LoRA %s: %d text-encoder weights are not used on the Z-Image graph",
                    src.name, len(plan.text_encoder))
    if loras_dir is None:
        return src.name
    if not plan.needs_copy:
        return _link(src, loras_dir)
    name = _copy_name(src)
    dest = loras_dir / name
    with _copy_lock(dest):
        if _copy_is_current(dest, src):
            return name
        logger.info(
            "LoRA %s: writing %s for ComfyUI (%d renamed, %d left out, %d alpha added)",
            src.name, name, len(plan.renames), len(plan.drops), len(plan.alphas),
        )
        try:
            _write_copy(src, dest, plan)
        except Exception as e:  # noqa: BLE001 — the message is the diagnosis
            raise _failure(
                f"Can't use LoRA {src.name} on Z-Image in ComfyUI. Writing the copy "
                f"ComfyUI can read failed ({e})."
            ) from e
    return name


def comfy_lora_names(paths: Iterable[str], loras_dir: Optional[Path]) -> list[str]:
    """``comfy_lora_name`` for each path, in order."""
    return [comfy_lora_name(p, loras_dir) for p in paths if p]
