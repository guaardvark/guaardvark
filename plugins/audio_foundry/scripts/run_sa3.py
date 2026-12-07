"""Stable Audio 3 Medium subprocess daemon.

Runs INSIDE plugins/audio_foundry/venv-sa3/, which scripts/setup_sa3.sh builds from the
pinned stable-audio-3 commit (torch 2.7.1 and, on NVIDIA, a flash-attention wheel built
for it: neither the main plugin venv, on a newer torch, nor the ACE-Step venvs can hold
them). On AMD the environment has the ROCm build of torch 2.7.1 and no flash-attention.
backends/audio_fx_sa3.py drives it over the same JSON-line protocol as run_acestep.py.

Commands:
    {"op": "ping"}
        -> {"ok": true, "ready": <bool>}

    {"op": "load"}
        -> {"ok": true, "sample_rate": 44100, "max_model_s": 380.4}
        -> {"ok": false, "error": "..."}

    {"op": "generate",
     "params": {
        "prompt": "...",
        "duration_s": 30.0,
        "seed": 123,                 # chosen by the parent so it is recorded
        "steps": 8,
        "cfg_scale": 1.0,
        "single_take_max_s": 240,    # longer pieces continue the first take
        "out_path": "/abs/path/to/output.wav"
     }}
        -> {"ok": true, "duration_s": <float>, "sample_rate": 44100, "seed": <int>,
            "takes": [{"seconds": 240.0, "seed": 123}, {"from_s": 240.0, "seconds": 330.0, "seed": 124}]}
        -> {"ok": false, "error": "..."}

    {"op": "unload"} -> {"ok": true}
    {"op": "shutdown"} -> {"ok": true}, then the process exits

Weights are read from <repo>/<local_dir>/checkpoints (backends/stable_audio3_files.json),
where Install puts them. stable-audio-3's own loader resolves files by Hugging Face repo
id and would download a missing one, so this script builds the model from the local
folder itself and refuses a missing file. stdout carries only protocol lines; stderr is
the human log the parent forwards.
"""
from __future__ import annotations

import gc
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _PLUGIN_ROOT.parents[1]
_CATALOG = _PLUGIN_ROOT / "backends" / "stable_audio3_files.json"

_INSTALL_HINT = (
    "Open Audio Studio → Manage models and Install Stable Audio 3 Medium. "
    "Generation never downloads on its own."
)
_T5_FOLDER = "t5gemma-b-b-ul2"

_model: Any = None
_protocol: Any = None


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _claim_stdout() -> Any:
    """A private copy of stdout for protocol lines, with fd 1 then pointed at stderr.

    stable-audio-3 prints to stdout (skipped checkpoint keys, a missing flash-attn),
    which the parent would read as a broken response line.
    """
    sys.stdout.flush()
    fd = os.dup(1)
    os.dup2(2, 1)
    return os.fdopen(fd, "w", encoding="utf-8", buffering=1)


def _respond(payload: dict[str, Any]) -> None:
    out = _protocol or sys.stdout
    out.write(json.dumps(payload) + "\n")
    out.flush()


def catalog() -> dict[str, Any]:
    return json.loads(_CATALOG.read_text(encoding="utf-8"))


def checkpoints_dir(cat: dict[str, Any]) -> Path:
    return _REPO_ROOT / cat["local_dir"] / "checkpoints"


def missing_files(checkpoints: Path, files: list[str]) -> list[str]:
    return [f for f in files if not (checkpoints / f).is_file()]


def local_model_config(config: dict[str, Any], checkpoints: Path) -> dict[str, Any]:
    """The model config with its text encoder pointed at the local folder.

    The published config names the encoder by repo id and subfolder, which
    transformers resolves through the Hugging Face cache (and the network).
    """
    for cond in config["model"]["conditioning"]["configs"]:
        if cond.get("type") == "t5gemma":
            cfg = cond["config"]
            cfg.pop("repo_id", None)
            cfg.pop("subfolder", None)
            cfg["model_path"] = str(checkpoints / _T5_FOLDER)
    return config


def plan_takes(duration_s: float, single_take_max_s: float, seed: int) -> list[dict[str, Any]]:
    """One take up to single_take_max_s; a longer piece is that take continued by
    inpainting to the full length (the measured path), with the next seed."""
    if duration_s <= single_take_max_s:
        return [{"seconds": float(duration_s), "seed": int(seed)}]
    return [
        {"seconds": float(single_take_max_s), "seed": int(seed)},
        {"from_s": float(single_take_max_s), "seconds": float(duration_s), "seed": int(seed) + 1},
    ]


def _offline_env() -> None:
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
        os.environ[name] = "1"


def _free_cuda() -> None:
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _do_load() -> dict[str, Any]:
    global _model
    if _model is not None:
        return {"ok": True, "sample_rate": _model.model.sample_rate}

    cat = catalog()
    checkpoints = checkpoints_dir(cat)
    missing = missing_files(checkpoints, cat["files"])
    if missing:
        return {"ok": False, "error": f"Stable Audio 3 weights are not on this machine (missing {missing[0]}). {_INSTALL_HINT}"}

    _offline_env()
    import torch

    if not torch.cuda.is_available():
        return {"ok": False, "error": "Stable Audio 3 Medium needs an NVIDIA or AMD GPU; none is visible here."}
    if torch.version.hip is None:
        try:
            # Without flash-attention Medium renders a static glitch (stable-audio-3 README).
            from flash_attn import flash_attn_func  # noqa: F401
        except Exception as e:
            return {"ok": False, "error": f"flash-attention is not usable in {cat['environment']} ({e}); Install it again."}
    # ROCm: no flash-attention on purpose. Its ROCm backend ignores the sliding window the
    # autoencoder needs; stable-audio-3 falls back to its flex_attention path
    # (backends/stable_audio3_files.json, the rocm6.3 build).

    from stable_audio_3.loading_utils import load_diffusion_cond
    from stable_audio_3.model import StableAudioModel

    config = json.loads((checkpoints / "model_config.json").read_text(encoding="utf-8"))
    config = local_model_config(config, checkpoints)
    _eprint(f"[run_sa3] loading Stable Audio 3 Medium from {checkpoints}")
    model = load_diffusion_cond(config, str(checkpoints / "model.safetensors"), device="cuda", model_half=True)
    model.use_lora = False
    model.lora_names = []
    _model = StableAudioModel(model, config, "cuda", True)
    sr = _model.model.sample_rate
    max_s = config["sample_size"] / sr
    _eprint(f"[run_sa3] loaded (sr={sr}, model ceiling {max_s:.1f} s)")
    return {"ok": True, "sample_rate": sr, "max_model_s": round(max_s, 1)}


def _do_generate(params: dict[str, Any]) -> dict[str, Any]:
    if _model is None:
        return {"ok": False, "error": "model not loaded; send load first"}

    import soundfile as sf

    prompt = str(params["prompt"])
    duration_s = float(params["duration_s"])
    seed = int(params["seed"])
    steps = int(params.get("steps", 8))
    cfg_scale = float(params.get("cfg_scale", 1.0))
    out_path = Path(params["out_path"])
    sr = _model.model.sample_rate
    # generate() defaults sample_size to about 120 s and silently cuts longer
    # requests to it; the checkpoint's own size is what makes 240 s and more work.
    sample_size = _model.model_config["sample_size"]

    takes = plan_takes(duration_s, float(params.get("single_take_max_s", 240)), seed)
    _eprint(f"[run_sa3] generate prompt={prompt[:80]!r} duration={duration_s:.1f}s seed={seed} takes={len(takes)}")
    audio = None
    for take in takes:
        extra: dict[str, Any] = {}
        if "from_s" in take:
            extra = {
                "inpaint_audio": (sr, audio[0].float().cpu()),
                "inpaint_mask_start_seconds": take["from_s"],
                "inpaint_mask_end_seconds": take["seconds"],
            }
        audio = _model.generate(
            prompt=prompt, duration=take["seconds"], steps=steps, cfg_scale=cfg_scale,
            seed=take["seed"], batch_size=1, sample_size=sample_size, **extra,
        )
    data = audio[0].float().cpu().numpy().T  # [samples, channels]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), data, sr, subtype="PCM_16")
    return {"ok": True, "duration_s": data.shape[0] / sr, "sample_rate": sr, "seed": seed, "takes": takes}


def _do_unload() -> dict[str, Any]:
    global _model
    if _model is None:
        return {"ok": True}
    _model = None
    _free_cuda()
    _eprint("[run_sa3] unloaded")
    return {"ok": True}


def _handle(cmd: dict[str, Any]) -> dict[str, Any]:
    op = cmd.get("op")
    if op == "ping":
        return {"ok": True, "ready": _model is not None}
    if op == "load":
        return _do_load()
    if op == "generate":
        return _do_generate(cmd["params"])
    if op == "unload":
        return _do_unload()
    if op == "shutdown":
        return {"ok": True}
    return {"ok": False, "error": f"unknown op: {op!r}"}


def main() -> int:
    global _protocol
    _protocol = _claim_stdout()
    _eprint("[run_sa3] daemon ready, waiting on stdin...")
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as e:
            _respond({"ok": False, "error": f"bad json: {e}"})
            continue
        try:
            response = _handle(cmd)
        except Exception as e:
            tb = traceback.format_exc()
            _eprint(f"[run_sa3] handler exception:\n{tb}")
            response = {"ok": False, "error": f"{type(e).__name__}: {e}", "traceback": tb}
        _respond(response)
        if cmd.get("op") == "shutdown":
            _eprint("[run_sa3] shutdown requested, exiting")
            return 0
    _eprint("[run_sa3] stdin closed, exiting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
