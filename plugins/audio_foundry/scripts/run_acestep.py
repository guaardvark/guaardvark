"""ACE-Step subprocess daemon.

Runs INSIDE plugins/audio_foundry/venv-music/ — that venv has ACE-Step's
incompatible deps (transformers==4.50, accelerate==1.6, pytorch_lightning).
The main audio_foundry venv runs the voice backends on transformers 5.x,
which can't coexist. Subprocess isolation lets both live in the same plugin.

Protocol: JSON-line over stdin/stdout. One command per line in, one response
per line out. The parent process (ACEStepBackend in the chatterbox venv) owns
spawn/lifecycle/shutdown.

Commands:
    {"op": "ping"}
        -> {"ok": true, "ready": <bool>}

    {"op": "load",
     "model_id": "ACE-Step/ACE-Step-v1-3.5B"}
        -> {"ok": true} on success
        -> {"ok": false, "error": "..."} on failure

    {"op": "generate",
     "params": {
        "style_prompt": "...",
        "negative_prompt": "...",   # accepted, never applied: ACE-Step v1 has no negative conditioning
        "lyrics": "...",
        "instrumental_only": false,
        "duration_s": 60.0,
        "steps": 60,
        "guidance_scale": 7.5,
        "sample_rate": 44100,
        "seed": null,
        "out_path": "/abs/path/to/output.wav"
     }}
        -> {"ok": true, "samples": <int>, "channels": <int>, "duration_s": <float>,
            "sample_rate": <int, as written: ACE-Step v1 writes 48000>}
        -> {"ok": false, "error": "..."}

    {"op": "unload"}
        -> {"ok": true}

    {"op": "shutdown"}
        -> {"ok": true}, then process exits

Errors are caught and reported as {"ok": false, ...} — the daemon stays alive
unless explicitly told to shut down. stderr is reserved for human-readable
logging; the parent forwards it to logs/audio_foundry.log.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

# Heavy imports are deferred to load() — keep daemon startup snappy so the
# parent's spawn-and-ping handshake doesn't hang for 30 seconds.
_pipeline: Any = None
_torch = None

# Every file ACEStepPipeline reads, shared with the Install probe
# (backend/services/audio_foundry_models.py) and the parent process.
_REQUIRED_FILES = Path(__file__).resolve().parents[1] / "backends" / "acestep_files.json"

_INSTALL_HINT = (
    "Open Audio Studio → Manage models and Install ACE-Step. "
    "Generation never downloads on its own."
)


def _missing_files(snapshot_dir: str) -> list[str]:
    """Required files absent from the snapshot folder (a symlink whose blob is
    gone counts as absent).

    snapshot_download(local_files_only=True) returns the folder whenever the
    snapshot exists, complete or not, and ACEStepPipeline answers a missing
    model folder by downloading the whole repo, which the offline Hub client
    turns into an unrelated error mid-load.
    """
    files = json.loads(_REQUIRED_FILES.read_text(encoding="utf-8"))["files"]
    return [f for f in files if not os.path.isfile(os.path.join(snapshot_dir, f))]


def _eprint(msg: str) -> None:
    """Human log line on stderr — parent captures these for the plugin log."""
    print(msg, file=sys.stderr, flush=True)


def _pick_device() -> str:
    """CUDA > MPS > cpu. Lets ACE-Step run on Apple Silicon (MPS) as well as NVIDIA."""
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _respond(payload: dict[str, Any]) -> None:
    """Single JSON line on stdout — terminator is implicit \\n from print."""
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def _route_torchaudio_through_soundfile() -> None:
    """Point torchaudio.save/load, which ACE-Step calls, at soundfile.

    torchaudio 2.9+ reads and writes every file through TorchCodec, whose
    native libraries must match this venv's torch and CUDA build exactly. When
    they don't (pip resolved a TorchCodec built for another CUDA), the library
    fails to load and every song is lost at the WAV write, after the whole
    render. soundfile needs neither. It writes 16-bit PCM WAV, the format the
    TorchCodec path wrote. Reads soundfile cannot decode still go to torchaudio.
    """
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio

    if getattr(torchaudio, "_guaardvark_soundfile_io", False):
        return
    original_load = torchaudio.load

    def save(uri, src, sample_rate, channels_first=True, **_ignored):
        data = src.detach().to("cpu", torch.float32)
        if data.ndim == 1:
            data = data.unsqueeze(0)
        if channels_first:
            data = data.transpose(0, 1)
        sf.write(os.fspath(uri), np.ascontiguousarray(data.numpy()), int(sample_rate))

    def load(uri, frame_offset=0, num_frames=-1, normalize=True, channels_first=True, **kwargs):
        try:
            data, sr = sf.read(os.fspath(uri), dtype="float32", always_2d=True,
                               start=int(frame_offset), frames=int(num_frames))
        except (sf.LibsndfileError, TypeError):
            return original_load(uri, frame_offset=frame_offset, num_frames=num_frames,
                                 normalize=normalize, channels_first=channels_first, **kwargs)
        wav = torch.from_numpy(data)
        return (wav.transpose(0, 1).contiguous() if channels_first else wav), sr

    torchaudio.save = save
    torchaudio.load = load
    torchaudio._guaardvark_soundfile_io = True


def _do_load(model_id: str) -> dict[str, Any]:
    global _pipeline, _torch
    if _pipeline is not None:
        return {"ok": True}

    _eprint(f"[run_acestep] loading {model_id} from local cache...")
    import torch
    _torch = torch

    dev = _pick_device()
    if dev == "cpu":
        return {"ok": False, "error": "No GPU (CUDA or MPS) available — ACE-Step requires a GPU"}

    try:
        from huggingface_hub import snapshot_download
        local = snapshot_download(model_id, local_files_only=True)
    except Exception as e:
        return {
            "ok": False,
            "error": f"ACE-Step weights are not on this machine. {_INSTALL_HINT} ({e})",
        }
    missing = _missing_files(local)
    if missing:
        return {
            "ok": False,
            "error": (
                f"ACE-Step's download on this machine is incomplete (missing {missing[0]}). "
                f"{_INSTALL_HINT}"
            ),
        }

    try:
        from acestep.pipeline_ace_step import ACEStepPipeline
        _route_torchaudio_through_soundfile()
    except ImportError as e:
        return {
            "ok": False,
            "error": f"acestep not installed in this venv. ImportError: {e}",
        }

    # ACE-Step reads its dtype string as "bfloat16" or float32: any other value,
    # "float16" included, loads the 3.5B model in float32 (about 14 GB, more than
    # a 16 GB card has free). Half precision on CUDA is bf16 where the card
    # supports it, else fp16 through ACE-Step's own ACE_PIPELINE_DTYPE override.
    # On MPS ACE-Step picks its own dtype.
    dtype_name = "bfloat16"
    if dev == "cuda" and not torch.cuda.is_bf16_supported():
        os.environ["ACE_PIPELINE_DTYPE"] = "float16"
    try:
        _pipeline = ACEStepPipeline(
            checkpoint_dir=local,
            dtype=dtype_name,
        )
    except TypeError:
        # Older ACE-Step releases use a different constructor — be tolerant.
        _pipeline = ACEStepPipeline.from_pretrained(
            local,
            torch_dtype=torch.bfloat16 if dtype_name == "bfloat16" else torch.float16,
            local_files_only=True,
        ).to(dev)

    loaded_dtype = str(getattr(_pipeline, "dtype", dtype_name)).replace("torch.", "")
    _eprint(f"[run_acestep] {model_id} loaded ({loaded_dtype}, {dev})")
    return {"ok": True}


def _do_generate(params: dict[str, Any]) -> dict[str, Any]:
    if _pipeline is None:
        return {"ok": False, "error": "model not loaded — send 'load' first"}

    style_prompt = params["style_prompt"]
    negative_prompt = params.get("negative_prompt") or ""
    lyrics = params.get("lyrics") or ""
    instrumental_only = bool(params.get("instrumental_only", False))
    duration_s = float(params["duration_s"])
    steps = int(params.get("steps", 60))
    guidance_scale = float(params.get("guidance_scale", 7.5))
    sample_rate = int(params.get("sample_rate", 44100))
    seed = params.get("seed")
    out_path = params["out_path"]

    # "[instrumental]" is ACE-Step's own marker for no vocals (its UI says so). Empty
    # lyrics are not the same thing: on plain-English prompts ("relaxing music for
    # working", "blade runner style night city music") empty lyrics sang made-up words
    # in 4 of 18 clips and drifted toward country/folk (CLAP country score 0.40-0.42,
    # the level of a deliberate country render); the marker gave 0 of 18 and ~0.20.
    # Measured 2026-10-03: 30 s clips, 60 steps, seeds 11/22/33, Whisper small.en + VAD
    # for sung words, laion/clap-htsat-unfused for style.
    effective_lyrics = "[instrumental]" if instrumental_only else lyrics

    # ACE-Step uses `infer_step` (not `num_inference_steps`) and `manual_seeds`
    # (a list, not a torch.Generator). The kwarg names diverge from the
    # diffusers convention chatterbox/SAO use — caught the hard way on 2026-04-28.
    manual_seeds = [int(seed)] if seed is not None else None

    _eprint(
        f"[run_acestep] generate style={style_prompt[:60]!r} duration={duration_s:.1f}s "
        f"lyrics={len(effective_lyrics)}-chars instrumental={instrumental_only} "
        f"neg(not applied)={negative_prompt[:40]!r} guidance={guidance_scale} seed={seed}"
    )

    # Pass save_path/format so ACE-Step writes the WAV itself (using torchaudio
    # internally, which routes through torchcodec). This works regardless of
    # what shape the pipeline returns — empty tuple, None, or a tensor.
    #
    # NOTE: ACE-Step's __call__ does NOT accept `sample_rate` — the pipeline
    # uses its model's native rate (44.1 kHz). The caller's requested
    # `sample_rate` is honored later via sf.info() reading the actual file.
    #
    # ACE-Step v1 has no negative conditioning: ACEStepPipeline.__call__ takes no
    # negative_prompt (acestep 0.2.0 raises TypeError on it), so it is never passed.
    # The caller is told it was not applied.
    pipeline_kwargs = dict(
        prompt=style_prompt,
        lyrics=effective_lyrics,
        audio_duration=duration_s,
        infer_step=steps,
        guidance_scale=guidance_scale,
        manual_seeds=manual_seeds,
        save_path=out_path,
        format="wav",
    )
    result = _pipeline(**pipeline_kwargs)
    _eprint(f"[run_acestep] pipeline returned: type={type(result).__name__}")

    import os
    # If ACE-Step wrote the file directly, we're done — read its shape via
    # soundfile to compute duration without re-decoding the tensor.
    if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
        import soundfile as sf
        info = sf.info(out_path)
        samples = int(info.frames)
        channels = int(info.channels)
        actual_sr = int(info.samplerate)
        return {
            "ok": True,
            "samples": samples,
            "channels": channels,
            "duration_s": samples / actual_sr if actual_sr else 0.0,
            "sample_rate": actual_sr,
        }

    # Fallback: pipeline didn't write a file, dig the audio out of the result.
    # Tolerate every shape we've seen — empty tuples, .audios attr, raw tensor.
    audio_tensor = None
    if hasattr(result, "audios") and len(result.audios):
        audio_tensor = result.audios[0]
    elif isinstance(result, (list, tuple)) and len(result) > 0:
        audio_tensor = result[0]
    elif result is not None:
        audio_tensor = result

    if audio_tensor is None:
        raise RuntimeError(
            f"ACE-Step pipeline returned no audio (type={type(result).__name__}, "
            f"len={len(result) if hasattr(result, '__len__') else 'n/a'}) and "
            f"didn't write {out_path}. Cannot recover output."
        )

    if hasattr(audio_tensor, "cpu"):
        audio_np = audio_tensor.float().cpu().numpy()
    else:
        import numpy as np
        audio_np = np.asarray(audio_tensor)

    # Normalize to [samples, channels] for soundfile.
    if audio_np.ndim == 3:
        audio_np = audio_np.squeeze(0)
    if audio_np.ndim == 2 and audio_np.shape[0] in (1, 2):
        audio_np = audio_np.T

    import soundfile as sf
    sf.write(out_path, audio_np, sample_rate)

    samples = int(audio_np.shape[0])
    channels = int(audio_np.shape[1]) if audio_np.ndim == 2 else 1

    return {
        "ok": True,
        "samples": samples,
        "channels": channels,
        "duration_s": samples / sample_rate,
        "sample_rate": sample_rate,
    }


def _do_unload() -> dict[str, Any]:
    global _pipeline
    if _pipeline is None:
        return {"ok": True}
    del _pipeline
    _pipeline = None
    if _torch is not None:
        if _torch.cuda.is_available():
            _torch.cuda.empty_cache()
        elif hasattr(_torch.backends, "mps") and _torch.backends.mps.is_available():
            _torch.mps.empty_cache()
    _eprint("[run_acestep] unloaded")
    return {"ok": True}


def _handle(cmd: dict[str, Any]) -> dict[str, Any]:
    op = cmd.get("op")
    if op == "ping":
        return {"ok": True, "ready": _pipeline is not None}
    if op == "load":
        return _do_load(cmd.get("model_id", "ACE-Step/ACE-Step-v1-3.5B"))
    if op == "generate":
        return _do_generate(cmd["params"])
    if op == "unload":
        return _do_unload()
    if op == "shutdown":
        return {"ok": True}
    return {"ok": False, "error": f"unknown op: {op!r}"}


def main() -> int:
    _eprint("[run_acestep] daemon ready, waiting on stdin...")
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
            _eprint(f"[run_acestep] handler exception:\n{tb}")
            # Include the traceback in the response so the parent's error
            # message captures the actual failure line — uvicorn's stderr
            # capture sometimes swallows our _eprint output, leaving callers
            # with a bare exception message and no clue where it fired.
            response = {
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "traceback": tb,
            }

        _respond(response)

        if cmd.get("op") == "shutdown":
            _eprint("[run_acestep] shutdown requested, exiting")
            return 0

    _eprint("[run_acestep] stdin closed, exiting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
