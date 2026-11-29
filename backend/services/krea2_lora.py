"""Krea 2 LoRAs on the offline engine: what loads, and the key rewrites that make it load.

Diffusers' ``Krea2LoraLoaderMixin`` reads three layouts on its own: Diffusers names
(``transformer.transformer_blocks.N.attn.to_q.lora_A.weight``), ai-toolkit and
ComfyUI saves (``diffusion_model.blocks.N.attn.wq.lora_A.weight``) and Krea's
reference trainer (``base_model.model.blocks...``). Three more circulate on the Hub
and fail inside its converter or, worse, load nothing without an error:

- kohya ``lora_down``/``lora_up`` pairs with ``.alpha`` scalars,
- kohya flattened names (``lora_unet_blocks_0_attn_wq.lora_down.weight``), which
  Diffusers filters out entirely and renders the base model as if no LoRA were set,
- bare Diffusers names without the ``transformer.`` prefix, often with ``.alpha``.

``normalize_krea2_lora_state_dict`` rewrites those into the first layout with the
alpha folded into the down matrix. ``krea2_lora_problem`` names, from the header
alone, the files that still cannot load (LoKr, LoHa, DoRA, bias diffs, norm and
modulation adapters, LoRAs for other models) so they are refused before a download
or a render instead of being half-applied.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional

_ADAPTER_KEY = re.compile(r"(?:lora_(?:A|B|down|up)|lora\.(?:down|up))[._]")

# Krea 2 modules a LoRA can target, in the original spelling (ai-toolkit, Krea trainer,
# kohya flattened) and in Diffusers' spelling. ``layerwise_blocks``/``refiner_blocks``
# end in ``blocks`` so the block rows cover the text-fusion blocks too.
_KREA2_MODULE = re.compile(
    r"(?:^|[._])(?:"
    r"blocks[._]\d+[._](?:attn[._](?:wq|wk|wv|wo|gate)|mlp[._](?:gate|up|down))"
    r"|first|last[._]linear|tmlp[._][02]|tproj[._]1|txtmlp[._][13]|txtfusion[._]projector"
    r"|blocks[._]\d+[._](?:attn[._]to[._](?:q|k|v|gate|out[._]0)|ff[._](?:gate|up|down))"
    r"|img_in|final_layer[._]linear|time_embed[._]linear_[12]|time_mod_proj"
    r"|txt_in[._]linear_[12]|text_fusion[._]projector"
    r")[._]"
)

# Adapter names that are Krea 2 but that the Diffusers loader cannot place.
_KREA2_UNSUPPORTED = (
    (re.compile(r"qknorm"), "an adapter on the attention norms (qknorm)"),
    (re.compile(r"modulation[._]lin"), "an adapter on the final modulation layer"),
)

# LoRAs for other models, told apart by module names Krea 2 does not have. FLUX first:
# its Diffusers keys also carry ``transformer_blocks``.
_OTHER_MODELS = (
    (re.compile(r"double_blocks|single_blocks|single_transformer_blocks|add_[qkv]_proj"),
     "a FLUX model", " If it is a FLUX.1 LoRA, add it again with FLUX.1 as the family."),
    (re.compile(r"img_mlp|txt_mlp|img_mod|txt_mod"), "Qwen-Image", ""),
    (re.compile(r"down_blocks|up_blocks|input_blocks|output_blocks|mid_block"),
     "Stable Diffusion or SDXL", " If it is an SDXL LoRA, add it again with SDXL as the family."),
    (re.compile(r"(?:layers|context_refiner|noise_refiner)[._]\d+[._](?:attention|feed_forward)"),
     "Z-Image", " Add it again with Z-Image as the family."),
    (re.compile(r"(?:^|[._])blocks[._]\d+[._](?:self_attn|cross_attn|ffn)"), "Wan", ""),
)


def krea2_lora_problem(keys: Iterable[str]) -> Optional[str]:
    """Why a file with these weight names cannot load as a Krea 2 LoRA, or None if it can."""
    keys = [k for k in keys if k != "__metadata__"]
    if not keys:
        return "The file holds no weights."
    if any("lokr_w" in k for k in keys):
        return (
            "It is a LoKr adapter, a different format from LoRA that the Krea 2 "
            "engine cannot load. Look for a LoRA version of it."
        )
    if any("hada_w" in k for k in keys):
        return (
            "It is a LoHa adapter, a different format from LoRA that the Krea 2 "
            "engine cannot load. Look for a LoRA version of it."
        )
    if any(k.endswith((".magnitude", ".dora_scale")) for k in keys):
        return (
            "It is a DoRA adapter, a LoRA variant the Krea 2 engine cannot load. "
            "Look for a plain LoRA version of it."
        )
    adapter = [k for k in keys if _ADAPTER_KEY.search(k)]
    if not adapter:
        return (
            "It has no LoRA weights in it, so it is not a LoRA. It is most likely a "
            "full model checkpoint or another kind of file."
        )
    for pattern, label, advice in _OTHER_MODELS:
        if any(pattern.search(k) for k in adapter):
            return f"It is a LoRA for {label}, not Krea 2.{advice}"
    if not any(_KREA2_MODULE.search(k) for k in adapter):
        return "It is a LoRA for a different model: none of its weights match Krea 2's layers."
    for pattern, what in _KREA2_UNSUPPORTED:
        if any(pattern.search(k) for k in adapter):
            return (
                f"Besides its LoRA it carries {what}, which the Krea 2 engine cannot "
                "load, and leaving it out would change how the LoRA looks."
            )
    extra = [k for k in keys if not _ADAPTER_KEY.search(k) and not k.endswith(".alpha")]
    if extra:
        return (
            "Besides its LoRA it carries other weights (for example "
            f"{extra[0]}), which the Krea 2 engine cannot load, and leaving them "
            "out would change how the LoRA looks."
        )
    stray = [k for k in adapter if not _KREA2_MODULE.search(k)]
    if stray:
        return (
            f"Some of its weights are on layers Krea 2 does not have (for example {stray[0]})."
        )
    return None


# kohya flattens module paths with underscores, and Krea 2 names contain underscores
# too (layerwise_blocks, last.linear), so the split is spelled out per module.
_KOHYA_BLOCK = re.compile(
    r"^(?P<group>blocks|txtfusion_layerwise_blocks|txtfusion_refiner_blocks)_(?P<n>\d+)_"
    r"(?P<kind>attn|mlp)_(?P<leaf>wq|wk|wv|wo|gate|up|down)$"
)
_KOHYA_SINGLE = {
    "first": "first",
    "last_linear": "last.linear",
    "tmlp_0": "tmlp.0",
    "tmlp_2": "tmlp.2",
    "tproj_1": "tproj.1",
    "txtmlp_1": "txtmlp.1",
    "txtmlp_3": "txtmlp.3",
    "txtfusion_projector": "txtfusion.projector",
}
_DIFFUSERS_ROOTS = (
    "transformer_blocks", "text_fusion", "img_in", "final_layer", "time_embed",
    "time_mod_proj", "txt_in",
)
_HALF = re.compile(r"^(?P<module>.+?)\.(?P<half>lora_down|lora_up|lora_A|lora_B)\.weight$")


def _module_name(module: str) -> str:
    """One module path in a layout ``Krea2LoraLoaderMixin`` reads."""
    if module.startswith("lora_unet_"):
        flat = module[len("lora_unet_"):]
        m = _KOHYA_BLOCK.match(flat)
        if m:
            group = m.group("group").replace("txtfusion_", "txtfusion.", 1)
            return f"diffusion_model.{group}.{m.group('n')}.{m.group('kind')}.{m.group('leaf')}"
        if flat in _KOHYA_SINGLE:
            return f"diffusion_model.{_KOHYA_SINGLE[flat]}"
        return module
    if module.startswith("transformer.base_model.model."):
        return "transformer." + module[len("transformer.base_model.model."):]
    if module.split(".", 1)[0] in _DIFFUSERS_ROOTS:
        return "transformer." + module
    return module


def normalize_krea2_lora_state_dict(state_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Rewrite a Krea 2 LoRA into ``lora_A``/``lora_B`` pairs ``load_lora_weights`` reads.

    ``lora_down``/``lora_up`` become ``lora_A``/``lora_B``; an ``.alpha`` is folded
    into ``lora_A`` as ``alpha / rank``, since the Diffusers Krea 2 loader passes no
    alphas and would otherwise apply every update at scale 1. Keys it does not
    recognise are passed through so the loader can name them.
    """
    alphas: Dict[str, Any] = {}
    halves: Dict[str, Dict[str, Any]] = {}
    out: Dict[str, Any] = {}
    for key, value in state_dict.items():
        if key.endswith(".alpha"):
            alphas[key[: -len(".alpha")]] = value
            continue
        m = _HALF.match(key)
        if not m:
            out[key] = value
            continue
        half = {"lora_down": "lora_A", "lora_up": "lora_B"}.get(m.group("half"), m.group("half"))
        halves.setdefault(m.group("module"), {})[half] = value
    for module, pair in halves.items():
        name = _module_name(module)
        down = pair.get("lora_A")
        alpha = alphas.pop(module, None)
        if down is not None and alpha is not None:
            rank = down.shape[0]
            scale = float(alpha.item() if hasattr(alpha, "item") else alpha) / rank
            if scale != 1.0:
                down = (down.float() * scale).to(down.dtype)
        if down is not None:
            out[f"{name}.lora_A.weight"] = down
        if pair.get("lora_B") is not None:
            out[f"{name}.lora_B.weight"] = pair["lora_B"]
    for module, alpha in alphas.items():
        out[f"{module}.alpha"] = alpha
    return out
