"""Chatterbox neural TTS backend (Resemble AI, MIT).

High-quality voice synthesis with reference-clip-based voice cloning. Primary
backend for the voice_gen intent. ~500 MB weights, ~2 GB VRAM at fp16.

Heavy imports (torch, chatterbox) live inside methods so `from service.app
import app` stays cheap for tests.

Install: scripts/setup_venv.sh (start.sh does the same on first run).
chatterbox-tts goes in without its dependencies; requirements.txt says why.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backends import voice_consent
from backends.base import AudioBackend, GenerationResult
from backends.import_failure import import_failure
from backends.voice_markup import (
    DEFAULT_EMOTION,
    EMOTION_PRESETS,
    PauseSegment,
    SpeechSegment,
    parse_script,
    resolve_delivery,
)

logger = logging.getLogger(__name__)


class ChatterboxBackend(AudioBackend):
    """Chatterbox TTS — 24 kHz mono, optional reference-clip cloning."""

    name = "chatterbox"
    vram_mb_estimate = 3400  # 3,301 MB peak for one line in a saved voice, RTX 5060 Ti, 2026-12-31
    # Recorded in each result's meta, beside the backend name.
    model_label = "english"
    # Whether this model natively understands Turbo paralinguistic tags ([laugh], etc.)
    # and whether it honors exaggeration / cfg_weight delivery controls.
    supports_reactions = False
    supports_delivery_knobs = True
    # Where _split_for_synthesis may end a chunk. Each is cut after its first
    # character, so "。" works like ". ".
    sentence_ends: tuple[str, ...] = (". ", "! ", "? ")

    def __init__(
        self,
        output_root: Path,
        sample_rate: int = 24000,
        chunk_chars: int = 220,
    ) -> None:
        self._output_root = Path(output_root)
        self._sample_rate = int(sample_rate)
        self._chunk_chars = int(chunk_chars)
        self._model: Any = None
        # ChatterboxTTS keeps one set of voice conditionals (model.conds). The
        # stock voice from conds.pt starts there, and cloning replaces it
        # (prepare_conditionals). generate() holds this lock while it sets and
        # uses them, and puts the stock voice back when it is done, so a later
        # request without a clip never speaks in the last cloned voice.
        self._generate_lock = threading.Lock()
        self._stock_conds: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is not None:
            return

        logger.info("Loading Chatterbox TTS from local cache...")
        import torch

        try:
            from chatterbox.tts import ChatterboxTTS
        except ImportError as e:
            raise import_failure(
                "chatterbox", "chatterbox-tts", e,
                "Run: plugins/audio_foundry/scripts/setup_venv.sh",
            ) from e

        from backends.hub_weights import require_hub_files

        paths = require_hub_files(
            "ResembleAI/chatterbox",
            ["ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors",
             "tokenizer.json", "conds.pt"],
            "Chatterbox voice",
        )

        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            logger.warning("CUDA not available — Chatterbox on CPU will be slow")

        # from_pretrained is hf_hub_download for these five files followed by
        # from_local on their folder. Calling from_local on the cached
        # snapshot keeps the load off the network. The five resolve through
        # the same refs/main, so they share one snapshot folder.
        self._model = ChatterboxTTS.from_local(Path(paths["ve.safetensors"]).parent, device)
        self._stock_conds = getattr(self._model, "conds", None)
        logger.info("Chatterbox loaded on %s", device)

    def unload(self) -> None:
        if self._model is None:
            return
        import torch

        del self._model
        self._model = None
        self._stock_conds = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("Chatterbox unloaded")

    def _supported_kwargs(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Keep only the keywords this build's ``generate`` actually declares."""
        import inspect

        try:
            accepted = set(
                inspect.signature(self._model.generate).parameters)
        except (TypeError, ValueError):
            return kwargs
        dropped = sorted(set(kwargs) - accepted)
        if dropped:
            logger.warning(
                "Chatterbox build does not accept %s — ignoring", ", ".join(dropped))
        return {k: v for k, v in kwargs.items() if k in accepted}

    def _engine_kwargs(self, params: dict[str, Any]) -> dict[str, Any]:
        """Keywords this model's ``generate`` needs beyond the sampling controls."""
        return {}

    def generate(self, **params: Any) -> GenerationResult:
        if self._model is None:
            raise RuntimeError("Chatterbox not loaded; call load() first")
        with self._generate_lock:
            return self._generate(**params)

    def _generate(self, **params: Any) -> GenerationResult:
        text: str = params["text"]
        reference_clip = params.get("reference_clip_path")
        emotion = params.get("emotion")
        seed = params.get("seed")
        requested_format = params.get("output_format", "wav")
        # Injected by the dispatcher for async jobs; absent (None) on the inline path.
        progress_cb = params.get("progress_cb")
        cancel_event = params.get("cancel_event")
        if reference_clip:
            # The clone happens here, so consent is checked here as well as in
            # the backend proxy: any process on this machine can call the plugin.
            # Checked once this request holds the model, so a request that
            # waited behind another sees consent withdrawn in the meantime.
            reference_clip = voice_consent.require_consent(reference_clip)

        import numpy as np
        import torch
        import soundfile as sf
        from backends.base import GenerationCancelled

        base_delivery = resolve_delivery(
            emotion=emotion,
            exaggeration=params.get("exaggeration"),
            cfg_weight=params.get("cfg_weight"),
            temperature=params.get("temperature"),
        )
        parsed = parse_script(
            text,
            base_emotion=base_delivery["emotion"],
            base_exaggeration=base_delivery["exaggeration"],
            base_cfg_weight=base_delivery["cfg_weight"],
            base_temperature=base_delivery["temperature"],
            keep_reactions=self.supports_reactions,
        )

        # The clip is read once, before the first chunk, so every chunk speaks
        # with the same conditionals and a clip deleted or withdrawn while this
        # runs does not stop it. A build without prepare_conditionals reads it
        # on every call instead.
        model, stock_conds = self._model, self._stock_conds
        prepare = getattr(model, "prepare_conditionals", None) if reference_clip else None
        shared_kwargs: dict[str, Any] = {}
        if reference_clip and prepare is None:
            shared_kwargs["audio_prompt_path"] = str(reference_clip)
        if seed is not None:
            torch.manual_seed(int(seed))

        # Not filtered: a model that needs one of these and lacks it should fail loudly.
        engine_kwargs = self._engine_kwargs(params)

        def _kwargs_for(seg: SpeechSegment) -> dict[str, Any]:
            kw: dict[str, Any] = dict(shared_kwargs)
            kw["temperature"] = seg.temperature
            if self.supports_delivery_knobs:
                kw["exaggeration"] = seg.exaggeration
                kw["cfg_weight"] = seg.cfg_weight
            kw = self._supported_kwargs(kw)
            kw.update(engine_kwargs)
            return kw

        # Build execution plan of speech chunks and exact silence pauses.
        plan: list[tuple[Any, ...]] = []
        for item in parsed.items:
            if isinstance(item, PauseSegment):
                plan.append(("pause", item.duration_s))
            else:
                seg_kw = _kwargs_for(item)
                for subchunk in self._split_for_synthesis(item.text):
                    plan.append(("speech", subchunk, seg_kw, item.emotion))

        total = sum(1 for step in plan if step[0] == "speech")
        if total == 0:
            raise ValueError("No speakable text remains after filtering markup tags.")

        logger.info(
            "Chatterbox generate (%s): chars=%d chunks=%d pauses=%d ref=%s emotion=%s "
            "exaggeration=%s cfg_weight=%s temperature=%s seed=%s",
            self.model_label, len(text), total, parsed.pauses_count, bool(reference_clip),
            base_delivery["emotion"],
            base_delivery["exaggeration"] if self.supports_delivery_knobs else None,
            base_delivery["cfg_weight"] if self.supports_delivery_knobs else None,
            base_delivery["temperature"], seed,
        )

        self._output_root.mkdir(parents=True, exist_ok=True)
        asset_id = uuid.uuid4().hex
        out_path = self._output_root / f"{asset_id}.wav"

        # Stream each chunk straight to the WAV file. Buffering an hour of 24kHz
        # mono in a Python list then np.concatenate would cost ~345 MB+; the
        # SoundFile writer keeps memory flat regardless of total length.
        fade_len = max(1, int(0.005 * self._sample_rate))
        total_frames = 0
        speech_done = 0
        t0 = time.monotonic()
        try:
            if prepare is not None:
                prepare(str(reference_clip))
            elif stock_conds is not None:
                model.conds = stock_conds
            with sf.SoundFile(
                str(out_path), mode="w", samplerate=self._sample_rate,
                channels=1, subtype="PCM_16",
            ) as writer:
                for idx, step in enumerate(plan):
                    if step[0] == "pause":
                        frames = int(round(step[1] * self._sample_rate))
                        if frames > 0:
                            writer.write(np.zeros(frames, dtype=np.float32))
                            total_frames += frames
                        continue

                    _, chunk, seg_kwargs, _seg_emotion = step
                    if cancel_event is not None and cancel_event.is_set():
                        raise GenerationCancelled(f"cancelled after {speech_done}/{total} chunks")
                    wav = self._model.generate(text=chunk, **seg_kwargs)
                    if hasattr(wav, "cpu"):
                        wav = wav.cpu().numpy()
                    wav = np.asarray(wav, dtype=np.float32)
                    if wav.ndim == 2:
                        wav = wav.squeeze(0)

                    # Soften boundaries next to pauses or delivery shifts to prevent clicks.
                    prev_is_boundary = idx > 0 and (
                        plan[idx - 1][0] == "pause" or plan[idx - 1][3] != _seg_emotion
                    )
                    next_is_boundary = idx + 1 < len(plan) and (
                        plan[idx + 1][0] == "pause" or plan[idx + 1][3] != _seg_emotion
                    )
                    n_fade = min(fade_len, wav.shape[0] // 4)
                    if n_fade > 0 and (prev_is_boundary or next_is_boundary):
                        wav = wav.copy()
                        if prev_is_boundary:
                            wav[:n_fade] *= np.linspace(0.0, 1.0, n_fade, dtype=np.float32)
                        if next_is_boundary:
                            wav[-n_fade:] *= np.linspace(1.0, 0.0, n_fade, dtype=np.float32)

                    writer.write(wav)
                    total_frames += int(wav.shape[0])
                    speech_done += 1
                    if progress_cb is not None:
                        progress_cb(speech_done, total, "synthesizing")
        except BaseException:
            # Cancel or failure: don't leak a partial WAV.
            out_path.unlink(missing_ok=True)
            raise
        finally:
            if stock_conds is not None:
                model.conds = stock_conds
        gen_seconds = time.monotonic() - t0

        # Post-process: normalization + optional MP3. NOTE: post_process uses
        # pydub, which loads the whole file into memory — see HANDOFF §7 for the
        # multi-hour caveat and the ffmpeg-streaming follow-up.
        try:
            final_path = self.post_process(out_path, output_format=requested_format)
        except Exception:
            out_path.unlink(missing_ok=True)
            raise
        if final_path != out_path:
            out_path.unlink(missing_ok=True)
        actual_format = final_path.suffix.lstrip(".").lower()

        actual_duration = total_frames / self._sample_rate
        logger.info(
            "Chatterbox wrote %s — %.2fs audio in %.1fs wall (%d chunks, %d pauses)",
            final_path, actual_duration, gen_seconds, total, parsed.pauses_count,
        )

        return GenerationResult(
            path=final_path.resolve(),
            duration_s=actual_duration,
            sample_rate=self._sample_rate,
            meta={
                "backend": self.name,
                "model": self.model_label,
                "language": engine_kwargs.get("language_id") or "en",
                "text": text,
                "chunks": total,
                "pauses": parsed.pauses_count,
                "markup_used": parsed.used_markup,
                "reference_clip_path": str(reference_clip) if reference_clip else None,
                "emotion": base_delivery["emotion"] if self.supports_delivery_knobs else None,
                # Recorded so a take that reads well can be reproduced exactly.
                "exaggeration": base_delivery["exaggeration"] if self.supports_delivery_knobs else None,
                "cfg_weight": base_delivery["cfg_weight"] if self.supports_delivery_knobs else None,
                "temperature": base_delivery["temperature"],
                "seed": seed,
                "requested_output_format": requested_format,
                "actual_output_format": actual_format,
                "generation_seconds": round(gen_seconds, 2),
            },
        )

    def _split_for_synthesis(self, text: str) -> list[str]:
        """Split text on sentence boundaries near self._chunk_chars."""
        text = text.strip()
        if len(text) <= self._chunk_chars:
            return [text]

        chunks: list[str] = []
        remaining = text
        while len(remaining) > self._chunk_chars:
            window = remaining[: self._chunk_chars]
            # Prefer the last sentence end inside the window
            split_at = max(window.rfind(end) for end in self.sentence_ends)
            if split_at == -1:
                # No sentence end — fall back to the last space
                split_at = window.rfind(" ")
            if split_at == -1:
                # Single long token — hard cut
                split_at = self._chunk_chars
            chunks.append(remaining[: split_at + 1].strip())
            remaining = remaining[split_at + 1 :].strip()
        if remaining:
            chunks.append(remaining)
        return chunks
