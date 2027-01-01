# backend/services/infographic_generator.py
# Infographic generator.
#
# Composes a text-layout prompt from structured fields (title, scene, labels,
# footer, hashtags) or takes a freeform prompt as written, and renders it
# through the shared stills pipeline with a model that spells reliably. The
# image is saved under uploads/Images/Infographics and filed in the Library.

from __future__ import annotations

import logging
import math
import random
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# Models offered for infographics, in order of preference. Measured 2026-10-27
# on a 16 GB consumer card: three poster layouts (5, 3 and 4 labels) x three
# seeds, 78 text elements per model, the prompt from compose_prompt() below,
# read back by a local vision model and checked by eye. Krea 2 Turbo 78/78 with
# every poster clean; Qwen-Image 2.1 78/78; Z-Image Turbo 69/78, 2 of 9 posters
# clean (drops or merges a label when there are five, misspells the odd word).
# FLUX.1-dev (~39/78) and FLUX.1-schnell (21/78, no poster clean) misspell too
# often to offer. Krea 2 is gated on Hugging Face, so Z-Image is the model a
# fresh install can render with. Qwen-Image 2.1 is offered but never picked by
# default: its license is non-commercial. MOSS-Image, measured 2026-10-30 with the
# same specs, seeds and reader: 78/78 and 9 of 9 posters clean (the reader returned
# nothing for one poster, read by eye), Apache 2.0, so when installed it is picked
# ahead of Z-Image.
INFOGRAPHIC_MODELS: List[Dict[str, Any]] = [
    {"id": "krea2-turbo", "default": True},
    {"id": "moss-image", "default": True},
    # crowded_at: the label count from which the 2026-10-27 run above saw
    # Z-Image drop or merge a label (clean at three and four, not at five).
    # The page says so and offers a model without the limit; it stays selectable.
    {"id": "zimage-turbo", "default": True, "crowded_at": 5},
    {"id": "qwen-image-21", "default": False,
     "license_note": "Qwen Research License: non-commercial use only."},
]

# The most labels in the 2026-10-27 posters, whose labels were one short phrase.
# A page planned from a shared picture carries whole facts (names, dates, sums),
# which is harder. Measured 2026-12-31, one Apollo 11 page with a title and a
# footer, read by eye: MOSS-Image 2 of 2 clean at five labels; Krea 2 Turbo 0 of 3
# at five and 0 of 3 at six ("Armshtong", "NACA", labels run together); Z-Image
# Turbo 1 of 3 at four, one page with the wrong launch date. So such a page goes
# to MOSS-Image when it is installed (FACT_PAGE_MODEL). A page typed on the
# Infographic page keeps its own default and may hold more labels.
MEASURED_LABELS = 5
FACT_PAGE_MODEL = "moss-image"

# What a vision model is asked to check a drawn page (misdrawn). Measured
# 2026-12-31 on ten pages sorted by eye, three clean: gemma4:12b judged 10 right,
# qwen3.5:4b 9 (it read "Apallo" as Apollo). Neither called a clean page wrong.
# A known word with one letter off can still pass: gemma4:12b let a page headed
# "Apillo 11" through in chat the same day.
READ_PAGE_PROMPT = (
    "Copy every piece of text on this page, one block per entry, letter by letter as it is drawn. Keep every "
    'misspelling, doubled word and broken word; correct nothing. Reply with JSON: {"texts": ["..."]}'
)

# Seconds a render waits for the GPU (another render, or the cooldown after
# one) before it gives up.
GPU_WAIT_S = 600

# Most images one queued infographic batch may hold (specs x quantity).
MAX_BATCH_IMAGES = 100


# Style presets, written as prose: these models read prompts with an LLM text
# encoder, and comma-separated tag lists are drawn as scene content.
STYLE_PRESETS: Dict[str, str] = {
    "editorial": "a dramatic editorial illustration with cinematic lighting and vivid, saturated colours",
    "flat_vector": "a clean flat vector design with simple geometric shapes, minimal shadows and simple icons",
    "photo_real": "a photorealistic photograph with professional composition and dramatic lighting",
    "comic": "a comic book illustration with bold inked outlines, vibrant flat colours and halftone shading",
}

# Aspect -> (width, height) before each model's canvas rules are applied.
ASPECT_DIMS: Dict[str, tuple] = {
    "16:9": (1280, 720),
    "1:1": (1024, 1024),
    "9:16": (720, 1280),
    "4:5": (1024, 1280),
    "3:2": (1216, 832),
}

_ASPECT_WORDS = {"16:9": "wide", "1:1": "square", "9:16": "tall vertical", "4:5": "portrait", "3:2": "landscape"}
_NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight"}
_ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth"]


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text or "").casefold()


def nearest_aspect(width: int, height: int) -> str:
    """The offered aspect whose shape is closest to ``width`` x ``height``."""
    return min(ASPECT_DIMS, key=lambda a: abs(math.log((width / height) / (ASPECT_DIMS[a][0] / ASPECT_DIMS[a][1]))))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


@dataclass
class InfographicSpec:
    """Structured input; raw_prompt, when set, is used as written."""
    title: str = ""
    scene: str = ""
    footer: str = ""
    hashtags: List[str] = field(default_factory=list)
    style: str = "editorial"
    aspect: str = "16:9"
    callouts: List[str] = field(default_factory=list)
    raw_prompt: str = ""

    def compose_prompt(self) -> str:
        """One sentence per text element, each quoted and placed on the poster.
        The models measured above spell what they are given in quotes; naming
        where each element sits keeps labels from merging."""
        if self.raw_prompt.strip():
            return self.raw_prompt.strip()

        style_text = STYLE_PRESETS.get(self.style, STYLE_PRESETS["editorial"])
        shape = _ASPECT_WORDS.get(self.aspect, "wide")
        parts: List[str] = [f"A {shape} infographic poster designed as {style_text}."]

        scene = _clean(self.scene).rstrip(".")
        if scene:
            parts.append(f"The artwork behind the text: {scene}.")

        title = _clean(self.title)
        if title:
            parts.append(f'Across the top of the poster, a large bold headline reads "{title}".')

        callouts = [_clean(c).strip('"') for c in self.callouts if _clean(c).strip('"')]
        if callouts:
            count = _NUMBER_WORDS.get(len(callouts), str(len(callouts)))
            parts.append(
                f"Below the headline sit {count} separate label boxes, "
                f"each holding one short phrase in bold letters."
            )
            for i, callout in enumerate(callouts):
                ordinal = _ORDINALS[i] if i < len(_ORDINALS) else f"number {i + 1}"
                parts.append(f'The {ordinal} label reads "{callout}".')

        footer = _clean(self.footer)
        if footer:
            parts.append(f'A solid banner runs along the bottom edge with the text "{footer}" in clean white letters.')

        tags = " ".join(t if t.startswith("#") else f"#{t}" for t in (_clean(t) for t in self.hashtags) if t)
        if tags:
            parts.append(f'Under the banner, one line of small text reads "{tags}".')

        parts.append("Every word is spelled exactly as written, with crisp, evenly spaced, easy-to-read lettering.")
        return " ".join(parts)

    def record(self) -> Dict[str, Any]:
        """The fields as filed with each image, enough to load the form again."""
        if self.raw_prompt.strip():
            return {"raw_prompt": self.raw_prompt.strip(), "style": self.style, "aspect": self.aspect}
        return {
            "title": self.title, "scene": self.scene, "footer": self.footer,
            "hashtags": list(self.hashtags), "callouts": list(self.callouts),
            "style": self.style, "aspect": self.aspect,
        }

    def prompt_for(self, model_id: Optional[str]) -> str:
        """compose_prompt() within what ``model_id`` reads. A model drops the end
        of a prompt that is too long, which is where the labels and the footer
        are, so the artwork is described in fewer words instead."""
        from backend.services.prompt_token_budget import estimate_prompt_tokens, max_prompt_tokens

        text, limit = self.compose_prompt(), max_prompt_tokens(model_id)
        if self.raw_prompt.strip() or not limit:
            return text
        scene = _clean(self.scene).split()
        while scene and estimate_prompt_tokens(text) > limit:
            scene = scene[:-5]
            text = replace(self, scene=" ".join(scene).rstrip(",;:")).compose_prompt()
        return text

    def label(self) -> str:
        """A short name for the queue and history."""
        text = _clean(self.title) or _clean(self.scene) or _clean(self.raw_prompt)
        return text[:80]


class InfographicModelMissing(RuntimeError):
    """The requested (or any default) infographic model is not installed."""


def _output_dir() -> Path:
    """Images/Infographics under the uploads folder, the path the Library
    records, so thumbnails and downloads find the file."""
    from backend.config import UPLOAD_DIR
    out = Path(UPLOAD_DIR) / "Images" / "Infographics"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _legacy_output_dir() -> Path:
    """Where infographics were written before they moved under uploads."""
    from backend.config import OUTPUT_DIR
    return Path(OUTPUT_DIR) / "infographics"


class InfographicGenerator:
    """Model choice, prompt and output filing around run_stills_pipeline."""

    # -- models -------------------------------------------------------------

    def models(self) -> List[Dict[str, Any]]:
        """The offered models with their install state, in preference order."""
        from backend.services.offline_image_generator import get_image_generator

        try:
            catalog = get_image_generator().get_available_models(probe_remote=False)
        except Exception as e:  # noqa: BLE001 — list what we can rather than fail the page
            logger.warning("Infographic model catalog unavailable: %s", e)
            catalog = {}
        rows = []
        for entry in INFOGRAPHIC_MODELS:
            info = catalog.get(entry["id"]) or {}
            rows.append({
                "id": entry["id"],
                "name": info.get("label") or entry["id"],
                "description": info.get("description", ""),
                "installed": bool(info.get("downloaded")),
                "gated": bool(info.get("gated")),
                "size_gb": info.get("size_gb"),
                "default": bool(entry.get("default")),
                # While Commercial-safe models refuses the model, the note is that refusal.
                "license_note": info.get("commercial_block_reason") or entry.get("license_note"),
                "crowded_at": entry.get("crowded_at"),
                "canvas": self._canvases(entry["id"]),
                "license_info": info.get("license_info"),
                "commercial_blocked": bool(info.get("commercial_blocked")),
                "commercial_block_reason": info.get("commercial_block_reason"),
                "commercial_ack": info.get("commercial_ack"),
            })
        return rows

    def _canvases(self, model_id: str) -> Dict[str, List[int]]:
        """{aspect: [width, height]} as this model renders each offered aspect."""
        sizes: Dict[str, List[int]] = {}
        for aspect in ASPECT_DIMS:
            try:
                sizes[aspect] = list(self.canvas(aspect, model_id))
            except Exception as e:  # noqa: BLE001 — the size is a caption, the page works without it
                logger.debug("No canvas for %s at %s: %s", model_id, aspect, e)
        return sizes

    def preview(self, spec: InfographicSpec, model: Optional[str] = None) -> Dict[str, Any]:
        """What a render of this spec would be sent with: the prompt as the
        model receives it, the model that would render it and the size. The
        model is None when none is installed; the prompt depends on it only when
        it is longer than that model reads."""
        rows = {row["id"]: row for row in self.models()}
        row = rows.get(model or "")
        model_id = model if row and row["installed"] else self.default_model()
        width, height = self.canvas(spec.aspect, model_id) if model_id else ASPECT_DIMS.get(
            spec.aspect, ASPECT_DIMS["16:9"])
        return {
            "prompt": spec.prompt_for(model_id),
            "model": model_id,
            "model_name": rows[model_id]["name"] if model_id in rows else None,
            "width": width,
            "height": height,
        }

    def default_model(self) -> Optional[str]:
        for row in self.models():
            # A default never lands on a model Commercial-safe models refuses.
            if row["default"] and row["installed"] and not row["commercial_blocked"]:
                return row["id"]
        return None

    def fact_page_model(self) -> str:
        """The model for a page planned from a shared picture. Raises
        InfographicModelMissing when no infographic model is installed."""
        try:
            return self.resolve_model(FACT_PAGE_MODEL)
        except InfographicModelMissing:
            return self.resolve_model(None)

    def label_limit(self, model_id: Optional[str]) -> int:
        """The most labels to plan a page with for ``model_id``: one fewer than
        where it drops labels, else MEASURED_LABELS."""
        for entry in INFOGRAPHIC_MODELS:
            if entry["id"] == model_id and entry.get("crowded_at"):
                return entry["crowded_at"] - 1
        return MEASURED_LABELS

    def resolve_model(self, requested: Optional[str]) -> str:
        rows = {row["id"]: row for row in self.models()}
        if requested:
            row = rows.get(requested)
            if row is None:
                raise ValueError(
                    f"'{requested}' is not an infographic model; choose one of: {', '.join(rows)}"
                )
            if row["commercial_blocked"]:
                raise InfographicModelMissing(row["commercial_block_reason"])
            if not row["installed"]:
                raise InfographicModelMissing(
                    f"{row['name']} is not installed. Install it from Settings > Generation > Infographic."
                )
            return requested
        chosen = self.default_model()
        if not chosen:
            raise InfographicModelMissing(
                "No infographic model is installed. Install Krea 2 Turbo, MOSS-Image or Z-Image Turbo "
                "from Settings > Generation > Infographic."
            )
        return chosen

    # -- render ---------------------------------------------------------------

    @staticmethod
    def canvas(aspect: str, model_id: str) -> tuple:
        """(width, height) for an aspect after the model's canvas rules."""
        from backend.services.image_render_limits import resolve_canvas

        width, height = ASPECT_DIMS.get(aspect, ASPECT_DIMS["16:9"])
        width, height, _ = resolve_canvas(width, height, model_id)
        return width, height

    @staticmethod
    def render_still(prompt_text: str, *, model_id: str, width: int, height: int, seed: int,
                     hold_gpu: bool, keep_pipeline: bool = False,
                     output_dir: Optional[Path] = None, should_stop=None):
        """The render the models above were measured with: the prompt as
        written, no enhancer, no face or hand passes. Both the single render
        and the batch queue come through here, so the same seed gives the
        same picture either way. Returns the StillResult; raises on failure."""
        from backend.services.stills_pipeline import run_stills_pipeline

        results = run_stills_pipeline(
            [prompt_text],
            model=model_id,
            width=width,
            height=height,
            seed=seed,
            source="infographic",
            enhance="none",
            verbatim=True,
            auto_enhance=False,
            enhance_anatomy=False,
            enhance_faces=False,
            enhance_hands=False,
            hold_gpu=hold_gpu,
            keep_pipeline=keep_pipeline,
            output="path",
            output_dir=output_dir,
            should_stop=should_stop,
        )
        still = results[0] if results else None
        if still is not None and (still.metadata or {}).get("stopped"):
            from backend.services.gpu_resource_policy import RenderStopped
            raise RenderStopped("The render was stopped.")
        if still is None or not still.success or not still.image_path:
            raise RuntimeError((still.error if still else None) or "The render produced no image.")
        return still

    @staticmethod
    def misdrawn(image_path, spec: InfographicSpec) -> List[str]:
        """The texts of ``spec`` the drawn page gets wrong, read back by the
        vision model. Empty when they are all there, or when nothing here can read."""
        from PIL import Image
        from backend.services.nl_control_plane import parse_json_reply
        from backend.utils.chat_utils import vision_model_need
        from backend.utils.vision_analyzer import VisionAnalyzer

        texts = [_clean(t) for t in (spec.title, *spec.callouts, spec.footer) if _clean(t)]
        if spec.raw_prompt.strip() or not texts or vision_model_need():
            return []
        try:
            with Image.open(image_path) as page:
                read = VisionAnalyzer().analyze_images(
                    [page.convert("RGB")], READ_PAGE_PROMPT, num_predict=700, temperature=0.0, json_format=True)
        except Exception as e:  # noqa: BLE001 - an unread page is still a page
            logger.warning("Infographic not read back: %s", e)
            return []
        if not read.success:
            logger.warning("Infographic not read back: %s", read.error)
            return []
        ok, reply = parse_json_reply(read.description)
        blocks = reply.get("texts") if ok and isinstance(reply, dict) else None
        page_letters = _letters(" ".join(map(str, blocks)) if isinstance(blocks, list) else read.description)
        wrong = [t for t in texts if _letters(t) not in page_letters]
        logger.info("[INFOGRAPHIC] read back by %s: %d of %d texts wrong %s",
                    read.model_used, len(wrong), len(texts), wrong)
        return wrong

    def generate(self, spec: InfographicSpec, seed: Optional[int] = None,
                 model: Optional[str] = None, gpu_wait: Optional[Dict[str, Any]] = None,
                 attempts: int = 1) -> Dict[str, Any]:
        """Render one infographic and wait for it, queueing behind any render
        already on the GPU. ``gpu_wait`` (wait_s, on_wait, should_stop) replaces
        the usual GPU_WAIT_S wait, for a caller with a person watching.
        ``attempts`` above 1 reads the page back and draws it again while a text
        is wrong; the page with the fewest wrong texts is kept and filed.

        Returns {filename, image_url, prompt, model, model_name, width, height,
        seed, duration_s, document_id, misdrawn}; ``misdrawn`` lists the texts
        the kept page gets wrong (empty when it was not read).
        """
        from backend.services.gpu_resource_policy import (
            compositor_vram_reserve_mb,
            gpu_session_when_free,
        )
        from backend.services.job_types import JobKind
        from backend.services.offline_image_generator import get_image_generator

        model_id = self.resolve_model(model)
        prompt_text = spec.prompt_for(model_id)
        width, height = self.canvas(spec.aspect, model_id)
        seed = seed if seed is not None else random.randint(1, 2**31 - 1)
        out_dir = _output_dir()

        generator = get_image_generator()
        started = time.monotonic()

        # One lease for the whole render, waiting its turn; the pipeline's own
        # session inside it is a same-thread pass-through. Reading the page back
        # happens outside it: the vision model needs the card.
        def lease():
            return gpu_session_when_free(
                JobKind.VIDEO_RENDER, f"infographic_{uuid.uuid4().hex[:8]}",
                **{"wait_s": GPU_WAIT_S, **{k: v for k, v in (gpu_wait or {}).items()
                                            if k in ("wait_s", "on_wait", "should_stop")}},
                evict_ollama=True,
                vram_estimate_mb=generator._vram_estimate_mb(model_id, width, height),
                ram_estimate_gb=generator._ram_estimate_gb(model_id, width, height),
                require_fit=True,
                cross_process=True,
                vram_reserve_mb=compositor_vram_reserve_mb(),
            )

        still, wrong = None, []
        for attempt in range(max(attempts, 1)):
            this_seed = seed + attempt
            with lease():
                logger.info(f"[INFOGRAPHIC] {model_id} {width}x{height} seed={this_seed} style={spec.style}")
                drawn = self.render_still(
                    prompt_text, model_id=model_id, width=width, height=height, seed=this_seed,
                    hold_gpu=True, output_dir=out_dir, should_stop=(gpu_wait or {}).get("should_stop"),
                )
            errors = self.misdrawn(drawn.image_path, spec) if attempts > 1 else []
            if still is None or len(errors) < len(wrong):
                still, drawn, wrong, kept_seed = drawn, still, errors, this_seed
            if drawn is not None:
                Path(drawn.image_path).unlink(missing_ok=True)
            if not wrong:
                break
        seed = kept_seed

        name = f"infographic_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png"
        dest = out_dir / name
        shutil.move(str(still.image_path), dest)

        document_id = None
        try:
            from backend.services.output_registration import register_file
            doc = register_file(
                str(dest), folder_name="Images", subfolder_name="Infographics",
                file_metadata={"model": model_id, "seed": seed, "prompt": prompt_text,
                               "width": width, "height": height, "source": "infographic",
                               "infographic": spec.record()},
            )
            document_id = getattr(doc, "id", None)
        except Exception as e:  # noqa: BLE001 — the image exists; the Library entry is a convenience
            logger.warning("Infographic not filed in the Library: %s", e)

        names = {row["id"]: row["name"] for row in self.models()}
        return {
            "filename": name,
            "image_url": f"/api/infographic/view?filename={name}",
            "prompt": prompt_text,
            "model": model_id,
            "model_name": names.get(model_id, model_id),
            "width": width,
            "height": height,
            "seed": seed,
            "duration_s": round(time.monotonic() - started, 2),
            "document_id": document_id,
            "misdrawn": wrong,
        }

    # -- queue ----------------------------------------------------------------

    def queue_batch(self, specs: List[InfographicSpec], *, model: Optional[str] = None,
                    quantity: int = 1, seed: Optional[int] = None,
                    ui_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Queue each spec ``quantity`` times on the image batch queue and
        return at once with {batch_id, total_images, model}.

        A typed seed renders the first image with it and each next image with
        the next number; without one each image gets its own seed from the
        batch id (batch_image_generator.resolve_image_seed). Each image is
        filed in Images/<batch id> with its spec, so it can be made again.
        """
        from backend.services.batch_image_generator import (
            SEED_SPACE,
            BatchImageRequest,
            BatchPrompt,
            get_batch_image_generator,
        )

        if not specs:
            raise ValueError("Nothing to render.")
        quantity = int(quantity)
        if quantity < 1:
            raise ValueError("Quantity must be at least 1.")
        total = len(specs) * quantity
        if total > MAX_BATCH_IMAGES:
            raise ValueError(f"{total} images is more than one batch takes ({MAX_BATCH_IMAGES}).")
        model_id = self.resolve_model(model)

        prompts: List[BatchPrompt] = []
        for spec in specs:
            text = spec.prompt_for(model_id)
            width, height = self.canvas(spec.aspect, model_id)
            record = spec.record()
            for _ in range(quantity):
                n = len(prompts)
                prompts.append(BatchPrompt(
                    id=f"prompt_{n + 1}",
                    prompt=text,
                    style=spec.style,
                    width=width,
                    height=height,
                    # The model's own recipe decides steps and guidance.
                    steps=None,
                    guidance=None,
                    seed=(int(seed) + n) % SEED_SPACE if seed is not None else None,
                    model=model_id,
                    auto_enhance=False,
                    enhance_anatomy=False,
                    enhance_faces=False,
                    enhance_hands=False,
                    metadata={"render": "infographic", "infographic": record},
                ))

        request = BatchImageRequest(
            batch_id="",
            prompts=prompts,
            output_dir="",
            kind="infographic",
            display_name=specs[0].label() or None,
            max_workers=1,
            auto_enhance=False,
            enhance_anatomy=False,
            enhance_faces=False,
            enhance_hands=False,
            ui_config=ui_config,
            retry_data={
                "mode": "infographic",
                "specs": [spec.record() for spec in specs],
                "params": {"model": model_id, "quantity": quantity, "seed": seed,
                           "ui_config": ui_config},
            },
        )
        batch_id = get_batch_image_generator().start_batch_generation(request)
        return {"batch_id": batch_id, "total_images": total, "model": model_id}

    @staticmethod
    def image_path(filename: str) -> Optional[Path]:
        """The saved infographic with this file name, or None."""
        name = Path(filename or "").name
        if not name or name != filename or not name.endswith(".png"):
            return None
        for folder in (_output_dir(), _legacy_output_dir()):
            path = folder / name
            if path.is_file():
                return path
        return None


# Module-level singleton — cheap, no state worth pooling
_instance: Optional[InfographicGenerator] = None


def get_infographic_generator() -> InfographicGenerator:
    global _instance
    if _instance is None:
        _instance = InfographicGenerator()
    return _instance
