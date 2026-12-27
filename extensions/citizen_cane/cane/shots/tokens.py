"""Count a prompt the way each model's own pipeline tokenizes it.

    zimage  Z-Image Turbo, Guaardvark's offline diffusers pipeline: the Qwen3 tokenizer shipped with
            the model, the prompt wrapped in its chat template (enable_thinking=True), the template
            counted against the cap. Same method as Guaardvark's prompt_token_budget.
    moss    MOSS-Image through ComfyUI: the Qwen3.5 tokenizer bundled with ComfyUI, the prompt inside
            the MOSSImageTokenizer template ("<|im_start|>user ... <think>"), no truncation.
    umt5    Wan 2.x through ComfyUI: the SentencePiece model stored in the UMT5 text-encoder file
            ("spiece_model"), plus the end token ComfyUI appends. ComfyUI pads to 512 and never
            truncates; the reference pipeline truncates at 512.

Paths come from the environment: CANE_ZIMAGE_TOKENIZER, CANE_MOSS_TOKENIZER and CANE_UMT5_FILE, each falling back to its place in the Guaardvark folder named by GUAARDVARK_ROOT.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable, Dict

MOSS_TEMPLATE = "<|im_start|>user\n{}<|im_end|>\n<|im_start|>assistant\n<think>\n"

_lock = threading.Lock()
_cache: Dict[str, Callable[[str], int]] = {}


class NotSet(RuntimeError):
    """A tokenizer cannot be found because nothing says where it is; the message names the variable to set."""


def guaardvark_root() -> Path:
    env = os.environ.get("GUAARDVARK_ROOT")
    if not env:
        raise NotSet("GUAARDVARK_ROOT is not set: point it at the Guaardvark folder, or set the tokenizer's own "
                     "path (CANE_ZIMAGE_TOKENIZER, CANE_MOSS_TOKENIZER, CANE_UMT5_FILE)")
    return Path(env)


def _path(env_key: str, rel: str) -> Path:
    return Path(os.environ[env_key]) if os.environ.get(env_key) else guaardvark_root() / rel


def _zimage() -> Callable[[str], int]:
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(str(_path("CANE_ZIMAGE_TOKENIZER",
                                                  "data/models/stable_diffusion/Tongyi-MAI--Z-Image-Turbo/tokenizer")))

    def count(prompt: str) -> int:
        templated = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False,
                                            add_generation_prompt=True, enable_thinking=True)
        return len(tok(templated).input_ids)
    return count


def _moss() -> Callable[[str], int]:
    from transformers import Qwen2Tokenizer
    tok = Qwen2Tokenizer.from_pretrained(str(_path("CANE_MOSS_TOKENIZER",
                                                   "plugins/comfyui/ComfyUI/comfy/text_encoders/qwen35_tokenizer")))

    def count(prompt: str) -> int:
        return len(tok(MOSS_TEMPLATE.format(prompt.strip())).input_ids)
    return count


def _umt5() -> Callable[[str], int]:
    import sentencepiece
    from safetensors import safe_open
    src = _path("CANE_UMT5_FILE", "plugins/comfyui/ComfyUI/models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors")
    with safe_open(str(src), "pt") as f:
        proto = f.get_tensor("spiece_model").numpy().tobytes()
    sp = sentencepiece.SentencePieceProcessor(model_proto=proto, add_bos=False, add_eos=True)

    def count(prompt: str) -> int:
        return len(sp.encode(prompt))
    return count


_LOADERS = {"zimage": _zimage, "moss": _moss, "umt5": _umt5}


def counter(name: str) -> Callable[[str], int]:
    """The token counter for a tokenizer name (zimage, moss, umt5), loaded once."""
    with _lock:
        if name not in _cache:
            if name not in _LOADERS:
                raise KeyError(f"no tokenizer '{name}' (have {', '.join(sorted(_LOADERS))})")
            _cache[name] = _LOADERS[name]()
        return _cache[name]


def count(name: str, prompt: str) -> int:
    return counter(name)(prompt)
