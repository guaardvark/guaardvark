"""ComfyUI graphs for audio models, one builder per graph name.

A registry entry of type "audio" names its graph in ``audio_graph``
(video_model_registry.py); an entry without one is MiniMax Music 3's. Adding a
model ComfyUI can already run is a registry entry plus, when no existing graph
fits its loaders and nodes, one builder here. Everything above the graph
(roles, jobs, the GPU claim, filing the result) is model-independent:
audio_engines.py and comfyui_audio_runner.py.

Each builder takes the loader map of its model (``music_comfyui_map``: the
entry's own first file under "unet", its encoder and VAE companions under
"clip" and "vae") and one request, and returns an API-format ComfyUI prompt
whose SaveAudio node writes under ``filename_prefix``.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

DEFAULT_GRAPH = "minimax_music3"


def _stable_audio_3(files: Dict[str, Any], req: Dict[str, Any]) -> dict:
    """ComfyUI's "Audio Generation (Stable Audio 3 Medium)" template without its
    optional prompt-rewriting language model: checkpoint (model and VAE) +
    T5Gemma → positive and empty negative → EmptyLatentAudio of the asked
    length → KSampler (lcm/simple) → VAEDecodeAudio → SaveAudio."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": files["unet"]}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": files["clip"], "type": "stable_audio", "device": "default"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": req["prompt"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}},
        "5": {"class_type": "EmptyLatentAudio", "inputs": {"seconds": float(req["seconds"]), "batch_size": 1}},
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0], "seed": int(req["seed"]), "steps": int(req["steps"]), "cfg": 1.0,
                "sampler_name": "lcm", "scheduler": "simple",
                "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0], "denoise": 1.0,
            },
        },
        "7": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveAudio", "inputs": {"audio": ["7", 0], "filename_prefix": req["filename_prefix"]}},
    }


def _minimax_music3(files: Dict[str, Any], req: Dict[str, Any]) -> dict:
    from backend.services.comfyui_music_generator import build_music_workflow
    return build_music_workflow(
        caption=req["prompt"], lyrics=req.get("lyrics") or "", seconds=req["seconds"], seed=req["seed"],
        steps=req["steps"], filename_prefix=req["filename_prefix"], model_id=req["model_id"],
    )


# name -> (loader-map keys the graph reads, builder)
AUDIO_GRAPHS: Dict[str, Tuple[Tuple[str, ...], Callable[[Dict[str, Any], Dict[str, Any]], dict]]] = {
    "minimax_music3": (("unet", "clip", "vae"), _minimax_music3),
    "stable_audio_3": (("unet", "clip"), _stable_audio_3),
}


def graph_loaders(graph: str | None) -> Tuple[str, ...]:
    """The loader-map keys ``graph`` needs; an unknown name needs one no map has,
    so the registry check reports the entry."""
    spec = AUDIO_GRAPHS.get(graph or DEFAULT_GRAPH)
    return spec[0] if spec else (f"graph:{graph}",)


def build_audio_workflow(graph: str | None, files: Dict[str, Any], req: Dict[str, Any]) -> dict:
    name = graph or DEFAULT_GRAPH
    spec = AUDIO_GRAPHS.get(name)
    if not spec:
        raise ValueError(f"No ComfyUI audio graph named {name!r}")
    loaders, build = spec
    missing = [k for k in loaders if not files.get(k)]
    if missing:
        raise ValueError(f"{req.get('model_id')} has no complete ComfyUI loader map (missing {', '.join(missing)})")
    return build(files, req)
