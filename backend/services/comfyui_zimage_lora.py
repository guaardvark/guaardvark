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
import struct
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


def _canonical(module: str) -> Optional[str]:
    """The name ComfyUI places this module under, or None when no spelling fits."""
    if module in _ACCEPTED:
        return module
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
        module = split_key(new)[0]
        fused = _FUSED_ATTN.match(module)
        out = _FUSED_OUT.match(module)
        if (fused and fused.group("block") in split_blocks) or (out and out.group("block") in split_out):
            plan.drops.append(key)
            del target[key]
            continue
        if new in seen:
            plan.problem = (
                f"It holds the same weight twice ({seen[new]} and {key}), so it is not "
                "clear which one the LoRA means."
            )
            return plan
        seen[new] = key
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
        lead = "None of its weights land on Z-Image in ComfyUI, so it would change nothing."
        # zimage_lora_problem speaks for the offline engine; its other-model and
        # not-a-LoRA verdicts hold here too, its LoKr/LoHa verdicts do not.
        if why and "LoKr" not in why and "LoHa" not in why:
            return f"{lead} {why}"
        return lead
    examples = ", ".join(unplaced[:3])
    return (
        f"{len(unplaced)} of its {len(keys)} weights would not land on Z-Image in "
        f"ComfyUI (for example {examples}), so the picture would not be what the "
        "LoRA makes. It may be saved in a layout ComfyUI cannot read; look for "
        "another copy of it made for Z-Image."
    )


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
    tmp = dest.with_name(dest.name + ".part")
    save_file(tensors, str(tmp), metadata=meta)
    os.replace(tmp, dest)


def _copy_is_current(dest: Path, src: Path) -> bool:
    try:
        meta = read_header(dest).get("__metadata__") or {}
    except (OSError, ValueError):
        return False
    return meta.get("guaardvark_stamp") == _stamp(src)


def _link(src: Path, loras_dir: Path) -> str:
    """Make ``src`` loadable from ``loras_dir``; returns the name ComfyUI loads it by.

    The basename when it is free or already this file; otherwise a name carrying a
    hash of the source path, so two LoRAs that share a filename (Hub repos often
    ship ``pytorch_lora_weights.safetensors``) never load as each other.
    """
    name = src.name
    target = loras_dir / name
    if target.is_symlink() and not target.exists():
        target.unlink()
    if target.exists():
        if target.resolve() == src.resolve():
            return name
        name = f"{src.stem}.{_source_id(src)}{src.suffix}"
        target = loras_dir / name
        if target.is_symlink() and not target.exists():
            target.unlink()
        if target.exists():
            return name
    target.symlink_to(src.resolve())
    logger.info("Linked LoRA %s into ComfyUI as %s", src, name)
    return name


def _failure(message: str) -> RuntimeError:
    from backend.services.job_types import RenderErrorKind, RenderFailure
    return RuntimeError(RenderFailure(RenderErrorKind.INVALID_REQUEST, message))


def comfy_lora_name(path: str, loras_dir: Optional[Path]) -> str:
    """The ``lora_name`` the Z-Image graph loads ``path`` by, after checking that
    ComfyUI places every weight in it and writing a renamed copy when needed.

    Raises a RenderFailure (INVALID_REQUEST) with the reason when it cannot.
    A path that is not a local file passes through as its basename (a name
    already in ComfyUI's own LoRA folders; ComfyUI checks it).
    """
    src = Path(path)
    if not src.is_file():
        return src.name
    if src.suffix.lower() != ".safetensors":
        raise _failure(
            f"Can't use LoRA {src.name} on Z-Image in ComfyUI: it is not a .safetensors file."
        )
    try:
        header = read_header(src)
    except (OSError, ValueError) as e:
        raise _failure(f"Can't use LoRA {src.name}: its header could not be read ({e}).") from e
    plan = plan_lora(header)
    if plan.problem:
        raise _failure(f"Can't use LoRA {src.name} on Z-Image in ComfyUI. {plan.problem}")
    if plan.text_encoder:
        logger.info("LoRA %s: %d text-encoder weights are not used on the Z-Image graph",
                    src.name, len(plan.text_encoder))
    if loras_dir is None:
        if plan.needs_copy:
            raise _failure(
                f"Can't use LoRA {src.name} on Z-Image in ComfyUI: its weights need "
                "renaming into a copy ComfyUI can read, and ComfyUI's models/loras "
                "folder was not found. Set GUAARDVARK_COMFYUI_LORAS_DIR to it."
            )
        return src.name
    if not plan.needs_copy:
        return _link(src, loras_dir)
    name = f"{src.stem}.{_COPY_TAG}-{_source_id(src)}.safetensors"
    dest = loras_dir / name
    if not _copy_is_current(dest, src):
        logger.info(
            "LoRA %s: writing %s for ComfyUI (%d renamed, %d left out, %d alpha added)",
            src.name, name, len(plan.renames), len(plan.drops), len(plan.alphas),
        )
        try:
            _write_copy(src, dest, plan)
        except Exception as e:  # noqa: BLE001 — the message is the diagnosis
            raise _failure(
                f"Can't use LoRA {src.name} on Z-Image in ComfyUI: writing the copy "
                f"ComfyUI can read failed ({e})."
            ) from e
    return name


def comfy_lora_names(paths: Iterable[str], loras_dir: Optional[Path]) -> list[str]:
    """``comfy_lora_name`` for each path, in order."""
    return [comfy_lora_name(p, loras_dir) for p in paths if p]
