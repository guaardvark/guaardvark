"""Can the offline Z-Image engine load this LoRA file? Answered from key names alone.

The offline engine hands LoRAs to Diffusers, which reads plain LoRA pairs
(``lora_A``/``lora_B`` or ``lora_down``/``lora_up``) on Z-Image's own modules. Other
files circulate as "Z-Image LoRAs" too: LyCORIS formats (LoKr, LoHa), full
checkpoints, and adapters for other models. Diffusers fails on those deep inside its
converter with a list of every key it could not place. These checks say what the file
is in plain words, from the safetensors header (a few KB), so they can run before a
download and before a batch starts.

The file-level helpers take a ``family`` so Krea 2, the other offline LoRA family,
shares them; its key rules live in ``krea2_lora``.
"""

from __future__ import annotations

import json
import logging
import re
import struct
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# One LoRA half on any module, in the Diffusers/PEFT, kohya or dotted spelling.
_ADAPTER_KEY = re.compile(r"(?:lora_(?:A|B|down|up)|lora\.(?:down|up))[._]")
# A module Z-Image has: the main layers and both refiners, in dotted or kohya spelling.
_ZIMAGE_MODULE = re.compile(
    r"(?:^|[._])(?:(?:layers|context_refiner|noise_refiner)[._]\d+[._]"
    r"(?:attention|feed_forward|adaLN_modulation)"
    r"|t_embedder|cap_embedder|all_x_embedder|all_final_layer)"
)
# Adapters for other models, told apart by block names Z-Image does not have. FLUX
# comes first: its kohya keys also contain img_mlp. The last field is what to do instead.
_OTHER_MODELS = (
    # FLUX.1 and FLUX.2 share these names; only FLUX.1 LoRAs stack here.
    (re.compile(r"double_blocks|single_blocks|single_transformer_blocks"), "a FLUX model",
     " If it is a FLUX.1 LoRA, add it again with FLUX.1 as the family."),
    (re.compile(r"img_mlp|txt_mlp|img_mod|txt_mod"), "Qwen-Image", ""),
    (re.compile(r"down_blocks|up_blocks|input_blocks|output_blocks|mid_block"),
     "Stable Diffusion or SDXL", " If it is an SDXL LoRA, add it again with SDXL as the family."),
    (re.compile(
        r"(?:^|[._])blocks[._]\d+[._]attn[._](?:wq|wk|wv|wo|gate|to[._]gate)\b"
        r"|txtfusion|text_fusion|time_mod_proj"
    ), "Krea 2", " Add it again with Krea 2 as the family."),
    (re.compile(r"(?:^|[._])blocks[._]\d+[._](?:self_attn|cross_attn|ffn)"), "Wan", ""),
)
NOT_SAFETENSORS = (
    "It is not a .safetensors file, and the Z-Image engine loads LoRAs only in that format."
)


def zimage_lora_problem(keys: Iterable[str]) -> Optional[str]:
    """Why a file with these weight names cannot load as a Z-Image LoRA, or None if it can."""
    keys = [k for k in keys if k != "__metadata__"]
    if not keys:
        return "The file holds no weights."
    if any("lokr_w" in k for k in keys):
        return (
            "It is a LoKr adapter, a different format from LoRA that the Z-Image "
            "engine cannot load. Look for a LoRA version of it."
        )
    if any("hada_w" in k for k in keys):
        return (
            "It is a LoHa adapter, a different format from LoRA that the Z-Image "
            "engine cannot load. Look for a LoRA version of it."
        )
    adapter = [k for k in keys if _ADAPTER_KEY.search(k)]
    if not adapter:
        return (
            "It has no LoRA weights in it, so it is not a LoRA. It is most likely a "
            "full model checkpoint or another kind of file."
        )
    if any(_ZIMAGE_MODULE.search(k) for k in adapter):
        return None
    for pattern, label, advice in _OTHER_MODELS:
        if any(pattern.search(k) for k in adapter):
            return f"It is a LoRA for {label}, not Z-Image.{advice}"
    return "It is a LoRA for a different model: none of its weights match Z-Image's layers."


def safetensors_keys(path) -> list:
    """Tensor names from a local .safetensors header, without reading the weights."""
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8:
            raise ValueError("file is shorter than a safetensors header")
        (size,) = struct.unpack("<Q", head)
        if not 0 < size <= 100 * 1024 * 1024:
            raise ValueError("no safetensors header")
        header = json.loads(f.read(size))
    return [k for k in header if k != "__metadata__"]


def _problem_for(family: str):
    if family == "krea2":
        from backend.services.krea2_lora import krea2_lora_problem

        return krea2_lora_problem
    return zimage_lora_problem


def _engine_label(family: str) -> str:
    return "Krea 2" if family == "krea2" else "Z-Image"


def _not_safetensors(family: str) -> str:
    return NOT_SAFETENSORS.replace("Z-Image", _engine_label(family))


def lora_file_problem(path, family: str = "zimage") -> Optional[str]:
    """Why a LoRA file on disk cannot load on ``family``'s offline engine, or None.

    Unreadable files are left to the loader.
    """
    p = Path(path)
    if p.suffix.lower() != ".safetensors":
        return _not_safetensors(family)
    try:
        return _problem_for(family)(safetensors_keys(p))
    except (OSError, ValueError) as e:
        logger.info("Could not read the LoRA header of %s: %s", p.name, e)
        return None


def hf_lora_problem(
    hf_repo: str, filename: str, revision: str = "main", family: str = "zimage"
) -> Optional[str]:
    """``lora_file_problem`` for a file on the Hub, reading only its header.

    None when the file looks loadable and also when the header could not be fetched
    (gated repo, network): the batch-start and render checks still run on the
    downloaded file.
    """
    if not filename.lower().endswith(".safetensors"):
        return _not_safetensors(family)
    from backend.services.text_encoder_check import hf_header

    header = hf_header(hf_repo, filename, revision)
    if header is None:
        return None
    return _problem_for(family)(header[0])


# torch's load_state_dict line for one weight whose shape differs from the model's.
_SIZE_MISMATCH = re.compile(
    r"size mismatch for (\S+?): copying a param with shape torch\.Size\(\[([^\]]*)\]\) "
    r"from checkpoint, the shape in current model is torch\.Size\(\[([^\]]*)\]\)"
)
# The LoRA half and adapter name PEFT appends to a module path (".lora_A.cast_1.weight").
_ADAPTER_SUFFIX = re.compile(r"\.(?:lora_[AB]|lora_(?:down|up)|lora_magnitude_vector)\b.*$")


def _shape(dims: str) -> str:
    return "x".join(d.strip() for d in dims.split(",") if d.strip()) or "a scalar"


def plain_load_error(error: Exception, family: str = "zimage") -> str:
    """A loader error in plain words: what is wrong with the file, the likely cause
    and one example layer, instead of the full key or shape list Diffusers and
    torch put in their messages. Read as "Failed to load <engine> LoRA <file>: ..."."""
    engine = _engine_label(family)
    msg = str(error)
    listed = re.search(r"dict_keys\(\[(.*?)\]\)", msg, re.S)
    if listed:
        names = re.findall(r"'([^']+)'", listed.group(1))
        # Key names help whoever reads the log, not the person reading the refusal;
        # the wording matches the ComfyUI route's (comfyui_zimage_lora._unplaced_problem).
        logger.warning("%s LoRA weights with nowhere to go, e.g. %s", engine, ", ".join(names[:5]))
        return (
            f"{len(names)} of its weights have nowhere to go in {engine}, so the picture "
            f"would not be what the LoRA makes. It may be saved in a layout the {engine} "
            f"engine cannot read; look for another copy of it made for {engine}."
        )
    mismatches = _SIZE_MISMATCH.findall(msg)
    if mismatches:
        key, theirs, ours = mismatches[0]
        layer = _ADAPTER_SUFFIX.sub("", key)
        count = len({_ADAPTER_SUFFIX.sub("", k) for k, _, _ in mismatches})
        layers = "1 layer" if count == 1 else f"{count} layers"
        return (
            f"its weights are the wrong size for {engine} ({layers}; for example the LoRA "
            f"weights for {layer} are {_shape(theirs)} in the file where {engine} needs "
            f"{_shape(ours)}). It was most likely made for a different model, or a "
            f"different size of model. Look for a version made for {engine}."
        )
    if "Target modules" in msg and "not found in the base model" in msg:
        return (
            f"none of its layers exist in {engine}, so it was made for a different model. "
            f"Look for a version made for {engine}."
        )
    # Diffusers' check that every weight is a LoRA weight: "Invalid LoRA checkpoint"
    # (Krea 2) or "Invalid adapter checkpoint" (Z-Image). lora_file_problem has already
    # refused files with no LoRA weights, so this file has LoRA weights and more.
    if "Invalid LoRA checkpoint" in msg or "Invalid adapter checkpoint" in msg:
        return (
            f"besides its LoRA weights it carries other weights the {engine} engine "
            f"cannot load. Look for a plain LoRA version of it on its download page."
        )
    if re.search(r"Error while deserializing header|HeaderTooLarge|HeaderTooSmall|"
                 r"MetadataIncompleteBuffer|InvalidHeader|incomplete metadata", msg):
        return (
            "the file is damaged or incomplete, often a download that did not finish. "
            "Get a fresh copy of it."
        )
    return msg if len(msg) <= 400 else msg[:400] + "..."
