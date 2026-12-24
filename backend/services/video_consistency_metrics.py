"""Lightweight consistency / quality metrics for generated video + post-LoRA smoke.

This is a *starter* module per PIPELINES_IMPROVEMENTS.md (item #5).
Goal: give signal on identity preservation (for cast subjects), motion, and artifact rates
without heavy new dependencies. All functions are best-effort and fail open.

Intended call sites:
- lora_posttrain_smoke after the SDXL smoke still
- batch_video_generator on completion of cinematic items
- music_video / film crew final steps

Store results in job metadata or sidecar JSON next to the asset.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional

from backend.services.identity_method_data import (
    IDENTITY_METHOD_ORDER,
    IDENTITY_METHODS,
    NOT_PROVEN_REASON,
    proven_for_model,
)

logger = logging.getLogger(__name__)


def compute_basic_video_stats(video_path: str | Path) -> Dict[str, Any]:
    """Return cheap stats: duration (if ffprobe), size, rough black % via re-use of existing logic.
    Never raises; returns partial dict on any failure.
    """
    p = Path(video_path)
    stats: Dict[str, Any] = {"path": str(p), "exists": p.exists()}
    if not p.exists():
        return stats
    try:
        stats["size_bytes"] = p.stat().st_size
    except Exception:
        pass

    # Reuse the spirit of the blank-video checker without duplicating ffmpeg blackdetect.
    # For now just note existence + size. Full black % can be added by caller if needed.
    try:
        import subprocess
        import re
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
             "default=noprint_wrappers=1:nokey=1", str(p)],
            capture_output=True, text=True, timeout=15
        )
        if proc.returncode == 0:
            dur = float(proc.stdout.strip() or 0)
            stats["duration_s"] = round(dur, 2)
    except Exception:
        pass
    return stats


def _histogram_vec(image, bins: int = 16):
    """Unit-length RGB histogram (``bins`` per channel) of an image path or PIL image."""
    from PIL import Image
    import numpy as np
    img = image if isinstance(image, Image.Image) else Image.open(image)
    img = img.convert("RGB").resize((64, 64))
    arr = np.asarray(img, dtype=np.float32)
    hist = []
    for c in range(3):
        h, _ = np.histogram(arr[:, :, c], bins=bins, range=(0, 256), density=True)
        hist.append(h)
    v = np.concatenate(hist)
    n = float(np.linalg.norm(v)) or 1.0
    return v / n


COLOUR_MATCH_LABEL = "colour match"


def _clip_frame_count(video_path: str | Path) -> int:
    """Frames the container declares, or a decode count when it declares none."""
    import av
    with av.open(str(video_path)) as container:
        stream = container.streams.video[0]
        declared = int(stream.frames or 0)
        if declared:
            return declared
        return sum(1 for _ in container.decode(stream))


def _clip_frame(video_path: str | Path, index: int):
    """Frame ``index`` of a clip as a PIL image, or None past the end."""
    import av
    with av.open(str(video_path)) as container:
        stream = container.streams.video[0]
        for i, frame in enumerate(container.decode(stream)):
            if i == index:
                return frame.to_image()
    return None


def _middle_frame(video_path: str | Path, frame_count: Optional[int]):
    """(frame, index, total) for the middle of a clip, or (None, None, reason).

    The middle, not the start: an image-to-video clip begins on its keyframe, so
    an early frame matches by construction and drift only shows later.
    """
    total = int(frame_count or 0) or _clip_frame_count(video_path)
    if total <= 0:
        return None, None, "the clip has no frames"
    index = total // 2
    frame = _clip_frame(video_path, index)
    if frame is None:
        return None, None, f"frame {index} of {total} could not be decoded"
    return frame, index, total


def colour_match(
    reference_path: str | Path, video_path: str | Path, *, frame_count: Optional[int] = None
) -> Dict[str, Any]:
    """How closely the middle frame of a clip keeps a still's colours.

    Cosine of the two images' RGB histograms (``_histogram_vec``). It compares
    palettes and says nothing about who or what is in the frame, so the record
    carries ``label`` "colour match". ``frame_count`` is the decoded length when
    the caller has it. Never raises; ``score`` is None with a ``reason`` when the
    match could not run. ``keyframe_match`` replaces it once the image encoder is
    installed.
    """
    out: Dict[str, Any] = {
        "label": COLOUR_MATCH_LABEL, "method": "rgb_histogram", "score": None,
        "frame_index": None, "frames": None, "reason": None,
    }
    try:
        import numpy as np
        frame, index, total = _middle_frame(video_path, frame_count)
        if frame is None:
            out["reason"] = total
            return out
        cosine = float(np.dot(_histogram_vec(frame), _histogram_vec(str(reference_path))))
        out.update(score=round(max(0.0, min(1.0, cosine)), 4), frame_index=index, frames=total)
    except Exception as e:  # noqa: BLE001 — a measurement that cannot run is a reason
        out["reason"] = f"the colour match could not run ({str(e)[:160]})"
    return out


# Color against the untouched footage, zone by zone
#
# Arrays in, numbers out: the caller supplies L*a*b* images of the two sides
# (``lab_image``) and boolean zone masks of the same height and width. In the
# result names, C is the changed frame and S the source, and every difference
# is C minus S.

# Share of a lip zone, by a*, that is read as lip. The landmark outline is
# loose, so a plain zone mean follows mouth opening: an untouched take read
# 0.5 dE with the mouth closed against 7 to 8 with it open, where the reddest
# 40 percent read 4.56 closed and 4.36 open on the same footage. Provisional.
LIP_REDDEST_SHARE = 0.40
_LIP_MIN_PX = 50

# Fewest pixels of open mouth worth reading, at a 480 px crop; a caller working
# at another size passes its own. Provisional.
INNER_MIN_PX = 150
_TEETH_MIN_PX = 10


def ciede2000(lab1, lab2):
    """CIEDE2000 color difference of two L*a*b* colors or arrays of them.

    The last axis is (L, a, b); leading axes broadcast. Formula and notation of
    Sharma, Wu and Dalal (2005), whose published pairs the tests check.
    """
    import numpy as np

    lab1, lab2 = np.asarray(lab1, float), np.asarray(lab2, float)
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]

    c_mean7 = ((np.hypot(a1, b1) + np.hypot(a2, b2)) / 2) ** 7
    g = 0.5 * (1 - np.sqrt(c_mean7 / (c_mean7 + 25.0 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    C1, C2 = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1 = np.degrees(np.arctan2(b1, a1p)) % 360
    h2 = np.degrees(np.arctan2(b2, a2p)) % 360
    gray = C1 * C2 == 0

    dL, dC = L2 - L1, C2 - C1
    dh = h2 - h1
    dh = np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh))
    dh = np.where(gray, 0, dh)
    dH = 2 * np.sqrt(C1 * C2) * np.sin(np.radians(dh) / 2)

    Lm, Cm = (L1 + L2) / 2, (C1 + C2) / 2
    h_sum = h1 + h2
    hm = np.where(
        np.abs(h1 - h2) > 180,
        np.where(h_sum < 360, (h_sum + 360) / 2, (h_sum - 360) / 2),
        h_sum / 2,
    )
    hm = np.where(gray, h_sum, hm)

    T = (
        1 - 0.17 * np.cos(np.radians(hm - 30)) + 0.24 * np.cos(np.radians(2 * hm))
        + 0.32 * np.cos(np.radians(3 * hm + 6)) - 0.20 * np.cos(np.radians(4 * hm - 63))
    )
    SL = 1 + 0.015 * (Lm - 50) ** 2 / np.sqrt(20 + (Lm - 50) ** 2)
    SC = 1 + 0.045 * Cm
    SH = 1 + 0.015 * Cm * T
    RT = (
        -2 * np.sqrt(Cm ** 7 / (Cm ** 7 + 25.0 ** 7))
        * np.sin(np.radians(60 * np.exp(-(((hm - 275) / 25) ** 2))))
    )
    return np.sqrt(
        (dL / SL) ** 2 + (dC / SC) ** 2 + (dH / SH) ** 2 + RT * (dC / SC) * (dH / SH)
    )


def lab_image(bgr):
    """An 8-bit BGR image as float32 L*a*b*, with L from 0 to 100."""
    import cv2
    import numpy as np

    return cv2.cvtColor(np.asarray(bgr).astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)


def zone_mean(lab, zone, least: int = 20):
    """Mean L*a*b* of a zone, or None when it holds fewer than ``least`` pixels."""
    import numpy as np

    pixels = np.asarray(lab)[np.asarray(zone, bool)]
    if len(pixels) < max(1, least):
        return None
    return pixels.mean(axis=0)


def lip_color(lab, lips_zone):
    """Mean L*a*b* of the lip inside a loose lip zone, or None when the zone is too small.

    Only the reddest ``LIP_REDDEST_SHARE`` of the zone, by a*, is averaged, so
    the skin a landmark outline takes in does not dilute the reading.
    """
    import numpy as np

    pixels = np.asarray(lab)[np.asarray(lips_zone, bool)]
    if len(pixels) < _LIP_MIN_PX:
        return None
    floor = np.percentile(pixels[:, 1], 100.0 * (1.0 - LIP_REDDEST_SHARE))
    return pixels[pixels[:, 1] >= floor].mean(axis=0)


def _shift(color_c, color_s) -> Dict[str, float]:
    return {
        "dE": float(ciede2000(color_s, color_c)),
        "dL": float(color_c[0] - color_s[0]),
        "da": float(color_c[1] - color_s[1]),
        "db": float(color_c[2] - color_s[2]),
    }


def skin_shift(lab_c, lab_s, ring) -> Optional[Dict[str, float]]:
    """How the skin of the ring zone moved between source and changed frame.

    ``dE`` is CIEDE2000 between the ring's two means; ``dL``, ``da`` and ``db``
    are its signed parts. None when the ring is too small to read.
    """
    skin_c, skin_s = zone_mean(lab_c, ring), zone_mean(lab_s, ring)
    if skin_c is None or skin_s is None:
        return None
    return _shift(skin_c, skin_s)


def lip_shift(lab_c, lab_s, lips_c, lips_s, ring) -> Optional[Dict[str, Any]]:
    """How the lips moved between source and changed frame, each side in its own lip zone.

    ``chroma`` is the a*b* distance between the changed side's lip color and its
    own ring skin, ``chroma_source`` the same on the source, and ``chroma_gain``
    their difference: positive when the lips stand out from the skin more than
    they did. The three are None when the ring is too small to read. None
    altogether when either side's lips are.
    """
    import numpy as np

    lip_c, lip_s = lip_color(lab_c, lips_c), lip_color(lab_s, lips_s)
    if lip_c is None or lip_s is None:
        return None
    out: Dict[str, Any] = _shift(lip_c, lip_s)
    out.update(chroma=None, chroma_source=None, chroma_gain=None)
    skin_c, skin_s = zone_mean(lab_c, ring), zone_mean(lab_s, ring)
    if skin_c is not None and skin_s is not None:
        chroma = float(np.hypot(*(lip_c[1:] - skin_c[1:])))
        chroma_source = float(np.hypot(*(lip_s[1:] - skin_s[1:])))
        out.update(chroma=chroma, chroma_source=chroma_source, chroma_gain=chroma - chroma_source)
    return out


def inner_mouth(lab_c, inner, skin_mean, min_px: int = INNER_MIN_PX) -> Optional[Dict[str, Any]]:
    """What the inside of an open mouth holds, judged against the face's own skin.

    ``skin_mean`` is the ring's mean L*a*b* in the same frame. A pixel counts as
    teeth when it is nearly as light as the skin and far less colored, and as
    dark when it is under 0.55 of the skin's lightness. ``teeth_L_minus_skin``
    is None with too few teeth pixels to average. None when the zone holds
    fewer than ``min_px`` pixels (a closed mouth) or there is no skin reading.
    """
    import numpy as np

    pixels = np.asarray(lab_c)[np.asarray(inner, bool)]
    if skin_mean is None or len(pixels) < max(1, min_px):
        return None
    skin_l = float(skin_mean[0])
    skin_chroma = float(np.hypot(skin_mean[1], skin_mean[2]))
    lightness = pixels[:, 0]
    teeth = (lightness > skin_l - 8) & (np.hypot(pixels[:, 1], pixels[:, 2]) < 0.75 * skin_chroma + 4)
    dark = lightness < 0.55 * skin_l
    return {
        "teeth_frac": float(teeth.mean()),
        "dark_frac": float(dark.mean()),
        "inner_L_std": float(lightness.std()),
        "teeth_L_minus_skin": float(lightness[teeth].mean() - skin_l) if teeth.sum() >= _TEETH_MIN_PX else None,
    }


KEYFRAME_MATCH_LABEL = "keyframe match"


def keyframe_match(
    reference_path: str | Path, video_path: str | Path, *, frame_count: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    """How much the middle frame of a clip still shows what its keyframe showed.

    Cosine of the image encoder's embeddings of the keyframe and the middle
    frame (the same encoder and pooling as the Cast identity check), judged
    against QUALITY_THRESHOLDS["keyframe_match_floor"]. Unlike the colour match
    it reacts to the subject changing — a face that morphs, a figure lost in
    blur — and not to a palette shift. None when the encoder is not installed,
    which tells the caller to fall back to ``colour_match``; otherwise never
    raises, and ``score`` is None with a ``reason`` when the match could not run.
    """
    repo_id, folder, digest = _installed_encoder()
    if folder is None:
        return None
    out: Dict[str, Any] = {
        "label": KEYFRAME_MATCH_LABEL, "method": "embed", "model": repo_id,
        "digest": (digest or "")[:12], "score": None, "frame_index": None,
        "frames": None, "threshold": QUALITY_THRESHOLDS["keyframe_match_floor"]["value"],
        "reason": None,
    }
    try:
        processor, model = _load_image_encoder(repo_id, folder)
        frame, index, total = _middle_frame(video_path, frame_count)
        if frame is None:
            out["reason"] = total
            return out
        cosine = float((
            _image_embedding(processor, model, str(reference_path))
            * _image_embedding(processor, model, frame)
        ).sum())
        out.update(score=round(max(0.0, min(1.0, cosine)), 4), frame_index=index, frames=total)
    except Exception as e:  # noqa: BLE001 — a measurement that cannot run is a reason
        out["reason"] = f"the keyframe match could not run ({str(e)[:160]})"
    return out


def score_identity_preservation(
    ref_paths: list[str],
    candidate_path: str,
    *,
    method: str = "hist",  # "hist" | "size" | "vlm" | "embed"
    analyzer=None,
) -> Dict[str, Any]:
    """Identity score between training refs and a generated candidate.

    ``hist`` (default): mean cosine similarity of RGB histograms. It measures
    palette, not identity, and its result carries ``label`` "colour match" to
    say so. Clips are compared with ``colour_match``, which also picks the frame.

    ``size``: ratio of file sizes. Kept for callers that still want it. It carries
    no identity signal, and nothing on the Cast smoke path may use it.

    ``vlm`` and ``embed`` are the qualified methods and answer in a different
    shape: ``status`` ("measured" | "not_measured") with a plain-words ``reason``,
    and a ``score`` that stays None until the method is proven for the model it
    actually used (see identity_method_data). ``score_smoke_identity`` picks
    between them; call that rather than naming one here.
    """
    if method in ("vlm", "embed"):
        if not Path(candidate_path).is_file():
            return _identity_not_measured(method, "the candidate image is missing")
        refs = [p for p in (ref_paths or []) if p and Path(p).is_file()]
        if not refs:
            return _identity_not_measured(method, "no reference photos on disk")
        if method == "vlm":
            return _identity_via_vlm(refs, candidate_path, analyzer=analyzer)
        return _identity_via_embed(refs, candidate_path)

    result = {"method": method, "score": 0.5, "details": {}}
    try:
        cand = Path(candidate_path)
        if not cand.exists():
            result["details"]["error"] = "candidate missing"
            return result

        if method in ("hist", "auto"):
            import numpy as np
            try:
                cand_v = _histogram_vec(str(cand))
                sims = []
                for rp in ref_paths:
                    try:
                        if Path(rp).is_file():
                            sims.append(float(np.dot(cand_v, _histogram_vec(rp))))
                    except Exception:
                        pass
                if sims:
                    score = float(sum(sims) / len(sims))
                    result["score"] = max(0.0, min(1.0, score))
                    result["method"] = "hist"
                    result["label"] = COLOUR_MATCH_LABEL
                    result["details"] = {
                        "n_refs": len(sims),
                        "mean_cosine": round(score, 4),
                        "min_cosine": round(min(sims), 4),
                        "max_cosine": round(max(sims), 4),
                    }
                    return result
            except Exception as e:
                logger.debug("colour histogram failed, falling back to size: %s", e)
                method = "size"

        if method == "size":
            sizes = []
            for rp in ref_paths:
                try:
                    sizes.append(Path(rp).stat().st_size)
                except Exception:
                    pass
            if sizes:
                avg_ref = sum(sizes) / len(sizes)
                cand_size = cand.stat().st_size
                ratio = min(cand_size, avg_ref) / max(cand_size, avg_ref) if max(cand_size, avg_ref) else 0
                result["score"] = max(0.3, min(0.95, ratio))
                result["method"] = "size"
                result["details"] = {
                    "avg_ref_size": int(avg_ref),
                    "cand_size": cand_size,
                    "ratio": round(ratio, 3),
                }
    except Exception as e:
        logger.debug("identity score computation skipped: %s", e)
        result["details"]["error"] = str(e)[:200]
    return result


# ── Identity on the Cast post-train smoke still ──────────────────────────────
# Two methods that look at the subject, and a gate that withholds the number
# until the method has been checked on labelled pairs. Every threshold, floor
# and measured row lives in identity_method_data; nothing here decides what
# counts as good enough.

_SAME_SUBJECT_PROMPT = (
    "This picture is two photographs side by side: A on the left, B on the right.\n"
    "Do these two images show the same person or character? Answer yes or no."
)

_YES_NO_RE = re.compile(r"^(yes|no)\b", re.IGNORECASE)
_ANSWER_TRIM = " \t\r\n\"'*`."


def parse_same_subject(reply: str | None) -> Optional[bool]:
    """A closed yes/no answer as a bool, or None when the reply is not one.

    Strict on purpose: a model that answers with prose, a hedge or nothing has
    not answered, and an unknown must not reach the caller as a match. Accepts a
    leading yes/no ("Yes, same person" counts) or a JSON boolean, including a
    one-field object as returned under ``format: json``.
    """
    text = (reply or "").strip().strip(_ANSWER_TRIM).strip()
    if not text:
        return None
    hit = _YES_NO_RE.match(text)
    if hit:
        return hit.group(1).lower() == "yes"
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if isinstance(doc, bool):
        return doc
    if isinstance(doc, dict):
        flags = [v for v in doc.values() if isinstance(v, bool)]
        if len(flags) == 1:
            return flags[0]
    return None


def _identity_not_measured(
    method: Optional[str],
    reason: str,
    *,
    model: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """No number, and the plain reason there is none. The only honest failure."""
    return {
        "score": None,
        "method": method,
        "status": "not_measured",
        "reason": reason,
        "model": model,
        "details": details or {},
    }


def _identity_measured_or_withheld(
    method: str, model: Optional[str], score: float, details: Dict[str, Any],
    *, digest: Optional[str] = None,
) -> Dict[str, Any]:
    """Return the score only when this model has earned it on labelled pairs.

    The raw value stays in ``details`` either way — the measurement harness reads
    it, and a withheld score is still worth having in a log. ``digest`` is the
    build that produced the score, when the method knows it.
    """
    spec = IDENTITY_METHODS.get(method) or {}
    details = {**details, "raw_score": round(float(score), 4)}
    if not proven_for_model(method, model, digest=digest):
        return _identity_not_measured(method, NOT_PROVEN_REASON, model=model, details=details)
    threshold = spec.get("threshold")
    return {
        "score": round(float(score), 4),
        "method": method,
        "status": "measured",
        "reason": None,
        "model": model,
        "threshold": threshold,
        "match": None if threshold is None else float(score) >= float(threshold),
        "details": details,
    }


def _side_by_side(left_path: str, right_path: str, *, height: int = 512):
    """One picture of two photographs, A left and B right, built in memory.

    VisionAnalyzer.analyze sends a single image, and asking in two calls would
    ask the model to remember the first photograph. Nothing is written to disk:
    this runs beside a person's reference photos and leaves no files there.
    """
    from PIL import Image
    panes = []
    for path in (left_path, right_path):
        img = Image.open(path).convert("RGB")
        width = max(1, round(img.width * (height / max(1, img.height))))
        panes.append(img.resize((width, height), Image.LANCZOS))
    gap = 8
    canvas = Image.new(
        "RGB", (panes[0].width + gap + panes[1].width, height), (255, 255, 255)
    )
    canvas.paste(panes[0], (0, 0))
    canvas.paste(panes[1], (panes[0].width + gap, 0))
    return canvas


def _identity_via_vlm(
    ref_paths: list[str], candidate_path: str, *, analyzer=None
) -> Dict[str, Any]:
    """Fraction of references the installed vision model calls the same subject.

    Fails closed: a vision error or a reply that is not yes/no ends the run as
    not_measured. A model that would not answer has not said the render matches.
    """
    spec = IDENTITY_METHODS.get("vlm") or {}
    refs = list(ref_paths)[: int(spec.get("refs_compared") or 3)]
    try:
        from backend.utils.vision_analyzer import VisionAnalyzer
        az = analyzer if analyzer is not None else VisionAnalyzer()
    except Exception as e:  # noqa: BLE001 - no vision model is a reason, not a crash
        return _identity_not_measured("vlm", f"no vision model is available ({e})")

    model = getattr(az, "default_model", "") or None
    votes: list[bool] = []
    for ref_path in refs:
        try:
            pair = _side_by_side(ref_path, candidate_path)
        except Exception as e:  # noqa: BLE001
            return _identity_not_measured(
                "vlm", f"a reference photo could not be read ({e})", model=model
            )
        try:
            res = az.analyze(
                pair, _SAME_SUBJECT_PROMPT, think=False, temperature=0.0, num_predict=16
            )
        except Exception as e:  # noqa: BLE001
            return _identity_not_measured(
                "vlm", f"the vision model could not be reached ({e})", model=model
            )
        model = getattr(res, "model_used", "") or model
        if not getattr(res, "success", False):
            return _identity_not_measured(
                "vlm",
                f"the vision model could not answer ({getattr(res, 'error', None) or 'vision failed'})",
                model=model,
            )
        raw = getattr(res, "description", "") or ""
        verdict = parse_same_subject(raw)
        if verdict is None:
            return _identity_not_measured(
                "vlm", "the vision model did not answer yes or no",
                model=model, details={"raw": raw[:200]},
            )
        votes.append(verdict)

    if not votes:
        return _identity_not_measured("vlm", "no reference photo could be compared", model=model)
    return _identity_measured_or_withheld(
        "vlm", model, sum(votes) / len(votes),
        {"refs_compared": len(votes), "yes": sum(1 for v in votes if v)},
    )


_ENCODER_CACHE: Dict[str, Any] = {}

ENCODER_NOT_INSTALLED = (
    "the image encoder is not installed — Settings > Generation > Cast identity check"
)


def _image_encoder_classes():
    """The transformers classes the encoder loads through.

    A seam, so a test can hand in stand-ins and assert the load asked for local
    files only — an identity check must never be the thing that starts a download.
    """
    from transformers import AutoImageProcessor, AutoModel
    return AutoImageProcessor, AutoModel


def forget_image_encoder(repo_id: str) -> None:
    """Drop a loaded encoder, so a Remove frees it and no later check scores with
    weights that are no longer on disk."""
    _ENCODER_CACHE.pop(repo_id, None)


def _load_image_encoder(repo_id: str, folder: Path):
    """(processor, model) for ``repo_id`` read from its install ``folder`` only.

    Cached per folder on success. Runs on the CPU: a smoke still or a clip frame
    is a handful of 224 px passes, and the GPU is usually busy with the render
    that produced it.
    """
    cached = _ENCODER_CACHE.get(repo_id)
    if cached is not None and cached[2] == str(folder):
        return cached[0], cached[1]
    from backend.services.local_weights import from_pretrained_local
    processor_cls, model_cls = _image_encoder_classes()
    hint = "Install it in Settings > Generation > Cast identity check."
    processor = from_pretrained_local(
        processor_cls, str(folder), purpose="Cast identity check", install_hint=hint
    )
    model = from_pretrained_local(
        model_cls, str(folder), purpose="Cast identity check", install_hint=hint
    )
    model.eval()
    _ENCODER_CACHE[repo_id] = (processor, model, str(folder))
    return processor, model


def _image_embedding(processor, model, image):
    """L2-normalised pooled embedding of one image (a path or a PIL image), so a
    dot product is a cosine."""
    import torch
    from PIL import Image
    if not isinstance(image, Image.Image):
        image = Image.open(image)
    image = image.convert("RGB")
    with torch.no_grad():
        out = model(**processor(images=image, return_tensors="pt"))
    vec = getattr(out, "pooler_output", None)
    if vec is None:
        vec = out.last_hidden_state.mean(dim=1)
    flat = vec.reshape(-1).float()
    return flat / flat.norm().clamp_min(1e-6)


def _installed_encoder():
    """(repo_id, folder, weights sha256) of the embed method's encoder, or
    (repo_id, None, None) when no verified install of the pinned commit is here."""
    from backend.services import identity_encoder
    repo_id = (IDENTITY_METHODS.get("embed") or {}).get("encoder") or ""
    folder = identity_encoder.installed_path(repo_id)
    if folder is None:
        forget_image_encoder(repo_id)
        return repo_id, None, None
    return repo_id, folder, identity_encoder.encoder_entry(repo_id)["weights_sha256"]


def _identity_via_embed(ref_paths: list[str], candidate_path: str) -> Dict[str, Any]:
    """Mean cosine between the candidate and each reference, from a local encoder.

    The encoder is self-supervised and not a face recogniser: insightface's
    pretrained models are licensed for non-commercial research only, so they are
    not an option here however well they would work. Not installed means not
    loaded at all: the check never reaches for the network or the hub cache.
    """
    repo_id, folder, digest = _installed_encoder()
    if folder is None:
        return _identity_not_measured("embed", ENCODER_NOT_INSTALLED, model=repo_id)
    from backend.services.local_weights import WeightsNotInstalled
    try:
        processor, model = _load_image_encoder(repo_id, folder)
    except WeightsNotInstalled:
        return _identity_not_measured("embed", ENCODER_NOT_INSTALLED, model=repo_id)
    except Exception as e:  # noqa: BLE001
        return _identity_not_measured(
            "embed", f"the image encoder could not be loaded ({e})", model=repo_id
        )

    try:
        candidate = _image_embedding(processor, model, candidate_path)
        sims = [
            float((candidate * _image_embedding(processor, model, rp)).sum())
            for rp in ref_paths
        ]
    except Exception as e:  # noqa: BLE001
        return _identity_not_measured(
            "embed", f"the image encoder could not read the images ({e})", model=repo_id
        )
    if not sims:
        return _identity_not_measured(
            "embed", "no reference photo could be compared", model=repo_id
        )

    mean = sum(sims) / len(sims)
    return _identity_measured_or_withheld(
        "embed", repo_id, max(0.0, min(1.0, mean)),
        {
            "refs_compared": len(sims),
            "mean_cosine": round(mean, 4),
            "min_cosine": round(min(sims), 4),
            "max_cosine": round(max(sims), 4),
        },
        digest=digest,
    )


def score_smoke_identity(
    ref_image_paths: list[str], smoke_path: str, *, analyzer=None
) -> Dict[str, Any]:
    """Identity of a post-train smoke still, or the plain reason there is no number.

    Tries IDENTITY_METHOD_ORDER and returns the first method that both ran and is
    proven for the model it used. A method with no measured rows is skipped
    without loading anything, so the shipped state costs no GPU and no Ollama
    load. Never raises and never guesses: no qualified method means score None.
    """
    refs = [p for p in (ref_image_paths or []) if p and Path(p).is_file()]
    if not refs:
        return _identity_not_measured(None, "no reference photos on disk")
    if not Path(smoke_path).is_file():
        return _identity_not_measured(None, "the smoke image is missing")

    reasons: list[str] = []
    for method in IDENTITY_METHOD_ORDER:
        if not (IDENTITY_METHODS.get(method) or {}).get("measured"):
            reasons.append(NOT_PROVEN_REASON)
            continue
        run = score_identity_preservation(refs, smoke_path, method=method, analyzer=analyzer)
        if run.get("status") == "measured":
            return run
        reasons.append(f"{method}: {run.get('reason')}")

    if not reasons:
        return _identity_not_measured(None, "no identity method is available")
    # A method that tried and said why outranks one that was skipped for having
    # no evidence: "the encoder is not installed" is the reason a person can act on.
    specific = [r for r in reasons if r != NOT_PROVEN_REASON]
    if not specific:
        return _identity_not_measured(None, NOT_PROVEN_REASON)
    return _identity_not_measured(None, "; ".join(specific))



def compute_frame_consistency(video_path: str | Path, sample_frames: int = 5) -> Dict[str, Any]:
    """Cheap temporal consistency proxy: sample a few frames and measure avg pixel diff.
    Higher variance can indicate jitter or good motion — use together with other signals.
    Requires imageio or PIL + opencv optional.
    """
    out: Dict[str, Any] = {"samples": 0, "mean_abs_diff": None}
    try:
        import numpy as np
        from PIL import Image
        p = Path(video_path)
        if not p.exists():
            return out
        # Very rough: use ffmpeg to extract a few frames to /tmp, diff them.
        # To stay light we just report that we could open the container.
        out["samples"] = sample_frames
        out["mean_abs_diff"] = "not_implemented"  # placeholder for real diff pipeline
    except Exception as e:
        logger.debug("frame consistency skipped: %s", e)
    return out


# ── Tremble (high-frequency back-and-forth jitter) ───────────────────────────
# Observed only: nothing here flags a clip. The figures are recorded so a
# threshold can be set from renders a person has judged.
TREMBLE_SETTINGS: Dict[str, Dict[str, Any]] = {
    "width": {"value": 320, "why": (
        "Frames are measured as grayscale scaled to this width: a 2-3 px tremble on a 640 px "
        "render is still 1-1.5 px here, which dense optical flow resolves.")},
    "block": {"value": 32, "why": "Side of a motion block in analysis pixels, a tenth of the frame width."},
    "max_frames": {"value": 97, "why": (
        "Native frames measured, taken from the middle of a longer clip: 6 s at 16 fps, "
        "which keeps the pass at about a second on the CPU.")},
    "min_frames": {"value": 4, "why": "Two consecutive motion vectors per block need three frames; four gives two pairs."},
    "static_diff": {"value": 0.6, "why": (
        "Mean absolute difference between native frames (0-255) under which a block is still: "
        "H.264 noise alone measures 0.1-0.4, and a ratio of two noise levels means nothing. "
        "A clip with no block above it is static.")},
    "min_move": {"value": 0.15, "why": (
        "Shift in analysis pixels per native frame under which a block did not move; the flow "
        "of a still, noisy block stays within a few hundredths of a pixel.")},
    "reversal_cos": {"value": -0.5, "why": (
        "Two consecutive vectors reverse when the cosine between them is under this: more than "
        "120 degrees apart, so a turn or a sideways wobble is not counted.")},
    "min_pairs": {"value": 8, "why": (
        "Vector pairs under which a reversal share is not reported: on slow push-ins the "
        "frame's median vector crossed min_move once or twice in a clip, and one such pair "
        "reads as 100%.")},
    "interpolated_fps": {"value": 30.0, "why": (
        "With no multiplier given, a clip at or above this rate is read as 2x interpolated: "
        "the video models here render at 16-25 fps.")},
}


def _tremble_not_measured(reason: str) -> Dict[str, Any]:
    return {"measured": False, "reason": reason}


def _reversal_share(vectors):
    """(share reversing, pairs counted) for motion vectors shaped (time, ..., 2):
    of the consecutive pairs in which both vectors moved, the share whose
    second vector points against the first."""
    import numpy as np

    ts = TREMBLE_SETTINGS
    prev, nxt = vectors[:-1], vectors[1:]
    n1, n2 = np.linalg.norm(prev, axis=-1), np.linalg.norm(nxt, axis=-1)
    both = (n1 >= ts["min_move"]["value"]) & (n2 >= ts["min_move"]["value"])
    counted = int(both.sum())
    if not counted:
        return None, 0
    cosine = (prev * nxt).sum(axis=-1)[both] / (n1[both] * n2[both])
    return float((cosine < ts["reversal_cos"]["value"]).mean()), counted


def measure_tremble(
    video_path: str | Path,
    *,
    native_stride: Optional[int] = None,
    max_frames: Optional[int] = None,
) -> Dict[str, Any]:
    """How much a clip's motion reverses from one native frame to the next.

    Tremble is motion that goes back and forth at frame rate; a pan, a push-in
    or a walking subject keeps its direction. Frame interpolation hides it (the
    in-between frames halve every step), so only every ``native_stride``-th
    frame is measured: pass the interpolation multiplier. Left None, a clip at
    30 fps or more is read as 2x interpolated (``stride_source`` "fps_guess").

    Returns, on CPU and without raising:
      measured         True, or False with a ``reason``
      frames           native frames measured (the middle of a longer clip)
      native_stride    the stride used; stride_source "given" or "fps_guess"
      motion           mean absolute luma difference between native frames,
                       0-255 at 320 px wide
      active_share     share of blocks that change at all (static_diff); with
                       none the clip is ``static`` and the figures below are None
      motion_px        median shift of the moving blocks per native frame, in
                       source pixels (None when no block moved)
      d2_d1            sum |f[t+2]-f[t]| / sum |f[t+1]-f[t]| over the active
                       blocks: near 2 for steady motion, about 1 for noise or
                       random shake, toward 0 when every other frame returns to
                       the same place
      reversal_local   share of moving blocks whose vector points against the
                       one before it (cosine under reversal_cos); a trembling
                       subject and a shaking frame both raise it
      reversal_global  the same for the frame's median block vector: high means
                       the whole frame shakes; None with a high local figure
                       means something in the shot trembles while the frame holds
      local_pairs, global_pairs   how many vector pairs each share is over; a
                       share over fewer than min_pairs is None
    Observed only: no threshold is applied anywhere.
    """
    p = Path(video_path)
    if not p.is_file():
        return _tremble_not_measured(f"no file at {p}")
    try:
        import av
        import cv2
        import numpy as np
    except ImportError as e:
        return _tremble_not_measured(f"a library is missing ({e})")

    ts = TREMBLE_SETTINGS
    cap = max(ts["min_frames"]["value"], int(max_frames or ts["max_frames"]["value"]))
    block = ts["block"]["value"]
    grays: list = []
    try:
        with av.open(str(p)) as container:
            stream = container.streams.video[0]
            width, height = int(stream.codec_context.width), int(stream.codec_context.height)
            rate = stream.average_rate or stream.guessed_rate
            fps = float(rate) if rate else None
            if native_stride:
                stride, source = max(1, int(native_stride)), "given"
            else:
                stride = 2 if (fps or 0) >= ts["interpolated_fps"]["value"] else 1
                source = "fps_guess"
            small_w = ts["width"]["value"]
            small_h = max(2 * block, int(round(small_w * height / max(1, width) / 2)) * 2)
            # The middle of a long clip, when the container says how long it is.
            native_total = (int(stream.frames or 0) + stride - 1) // stride
            first = max(0, (native_total - cap) // 2) * stride
            for index, frame in enumerate(container.decode(stream)):
                if index < first or (index - first) % stride:
                    continue
                gray = frame.to_ndarray(width=small_w, height=small_h, format="gray")
                grays.append(cv2.GaussianBlur(gray, (3, 3), 0))
                if len(grays) >= cap:
                    break
    except Exception as e:  # noqa: BLE001 — a clip that will not decode is a reason
        return _tremble_not_measured(f"the clip could not be decoded ({str(e)[:160]})")

    n = len(grays)
    if n < ts["min_frames"]["value"]:
        return _tremble_not_measured(f"{n} native frames, at least {ts['min_frames']['value']} are needed")

    try:
        cols, rows = small_w // block, small_h // block

        def per_block(field):
            """Block means of an (h, w[, c]) field, shaped (rows, cols[, c])."""
            cut = field[:rows * block, :cols * block]
            return cut.reshape(rows, block, cols, block, *cut.shape[2:]).mean(axis=(1, 3))

        d1 = np.stack([per_block(cv2.absdiff(grays[t + 1], grays[t])) for t in range(n - 1)])
        d2 = np.stack([per_block(cv2.absdiff(grays[t + 2], grays[t])) for t in range(n - 2)])
        active = d1.mean(axis=0) >= ts["static_diff"]["value"]
        out: Dict[str, Any] = {
            "measured": True, "frames": n, "native_stride": stride, "stride_source": source,
            "fps": round(fps, 3) if fps else None, "motion": round(float(d1.mean()), 3),
            "active_share": round(float(active.mean()), 3), "static": not bool(active.any()),
            "motion_px": None, "d2_d1": None, "reversal_local": None, "reversal_global": None,
            "local_pairs": 0, "global_pairs": 0,
        }
        if out["static"]:
            return out
        # d1[:-1] pairs each one-step difference with the two-step one from the same frame.
        out["d2_d1"] = round(float(d2[:, active].sum()) / max(float(d1[:-1][:, active].sum()), 1e-6), 3)

        vectors = np.stack([
            per_block(cv2.calcOpticalFlowFarneback(grays[t], grays[t + 1], None, 0.5, 3, 15, 2, 5, 1.1, 0))
            for t in range(n - 1)
        ])  # (time, rows, cols, 2)
        sizes = np.linalg.norm(vectors, axis=-1)
        moving = sizes[sizes >= ts["min_move"]["value"]]
        if moving.size:
            out["motion_px"] = round(float(np.median(moving)) * width / small_w, 2)
        local, out["local_pairs"] = _reversal_share(vectors)
        whole = np.median(vectors.reshape(n - 1, -1, 2), axis=1)
        global_, out["global_pairs"] = _reversal_share(whole)
        enough = ts["min_pairs"]["value"]
        out["reversal_local"] = round(local, 3) if out["local_pairs"] >= enough else None
        out["reversal_global"] = round(global_, 3) if out["global_pairs"] >= enough else None
        return out
    except Exception as e:  # noqa: BLE001 — a measurement that cannot run is a reason
        logger.debug("tremble measure failed for %s: %s", p, e)
        return _tremble_not_measured(f"the tremble measure could not run ({str(e)[:160]})")


# ── Frame-level quality gate ─────────────────────────────────────────────────
# Every threshold the frame checker uses, with why it sits where it does.
# Luma is Rec.709 on 0-255 RGB; saturation is (max-min)/max per pixel. The
# values follow from what each defect looks like in an 8-bit yuv420p MP4 (the
# format VHS_VideoCombine writes); they have not yet been calibrated against a
# corpus of real renders. scripts/video_quality_scan.py prints the metrics for
# a folder of clips so they can be.
QUALITY_THRESHOLDS: Dict[str, Dict[str, Any]] = {
    "dark_luma": {"value": 6, "why": (
        "A NaN latent decodes to RGB 0; yuv420p limited range brings it back as 0-3 and "
        "compression ringing lifts a few edge pixels, so the 99th percentile of a truly "
        "black region stays under 6 while the darkest real shadow detail sits above it.")},
    "black_tile_scene_luma": {"value": 24, "why": (
        "A tile only counts as a black tile when the frame around it is not itself dark; "
        "below a mean luma of 24 the whole shot is night or a fade and a black tile is scenery.")},
    "tile_grid": {"value": 8, "why": (
        "8x8 tiles on the frame: each tile is ~100-170 px on the canvases these models "
        "render, the scale of the black rectangles NaN latents leave, while a tile is small "
        "enough that one damaged patch fills it.")},
    "clipped_luma": {"value": 250, "why": "Luma at or above 250 of 255 has lost its highlight detail."},
    "clipped_share": {"value": 0.20, "why": (
        "A bright sky or a lamp can clip a few percent of a frame; a fifth of the frame "
        "clipped on average across the samples is a blown-out render.")},
    "crushed_luma": {"value": 5, "why": "Luma at or below 5 of 255 has lost its shadow detail."},
    "crushed_share": {"value": 0.35, "why": (
        "Night scenes legitimately hold a lot of near-black; over a third of every sampled "
        "frame crushed is beyond a dark grade.")},
    "washed_out_spread": {"value": 40, "why": (
        "A washed-out render squeezes its luma into a narrow band (lifted blacks, dimmed "
        "whites): under 40 of 255 between the 5th and 95th percentile. The clean test clip "
        "spans 64 and the washed-out one 13; real renders are to be measured.")},
    "washed_out_mean": {"value": 90, "why": (
        "Low spread in a dark frame is a moody grade, not a wash-out; only a frame whose mean "
        "luma is above 90 counts.")},
    "desaturated": {"value": 0.06, "why": (
        "A mean saturation under 0.06 reads as greyscale; generated colour footage sits well "
        "above 0.15. Pixels darker than 20 are left out, their saturation is noise.")},
    "oversaturated_share": {"value": 0.50, "why": (
        "More than half the (non-dark) pixels at saturation above 0.9 is posterised colour, "
        "not a vivid scene.")},
    "frozen_diff": {"value": 0.5, "why": (
        "Mean absolute luma difference between consecutive frames (0-255, frames scaled to "
        "160 px wide). Identical frames re-encoded by libx264 differ by up to 0.35 while the "
        "encoder settles and ~0.01 after; a 1 px pan every other frame measures ~1.7 on the "
        "frames that move.")},
    "frozen_share": {"value": 0.5, "why": (
        "A clip is frozen when one unbroken run of still frames covers half of it; a held "
        "beat of a second or two is a shot, not a failure.")},
    "flash_luma": {"value": 40, "why": (
        "A frame flashes when its mean luma (0-255, frames scaled to 160 px wide) sits more than "
        "40 above the median of the 4 frames either side. Measured 2026-10-13 on 200 Video Gen "
        "clips and 29 music-video cuts: clean renders peak at 0-1 such frames, a white-out or "
        "colour-burst render at 11-40.")},
    "flash_min_frames": {"value": 3, "why": (
        "Fewer flashing frames than this is a cut, a lightning strike or a lamp in shot.")},
    "flash_share": {"value": 0.05, "why": (
        "Flagged when at least 5% of the clip's frames flash. On the 2026-10-13 set this held "
        "1 of 200 Video Gen clips (a render that turns to colour noise after its first frame) and "
        "3 of 29 music-video cuts (two with white-outs, one strobing in motion blur); a story "
        "light burst (3 of 241 frames) and a cut that brightens as its subject leaves (8 of "
        "241) stay below it.")},
    "frame_count_grid": {"value": None, "why": (
        "Models move a length onto their frame grid (4n+1, 8n+1, 17k+5), up or down, so an "
        "expected count is allowed one grid step either way, multiplied by the RIFE factor.")},
    "samples": {"value": 8, "why": "Every Nth frame such that about 8 are checked, plus the first and last."},
    "colour_match_floor": {"value": 0.5, "why": (
        "Histogram cosine between a cinematic clip's keyframe and its middle frame (colour_match). "
        "Frames of one scene usually sit between 0.7 and 0.99, so under 0.5 the palette has moved "
        "well away from the keyframe. It says nothing about who is in the shot. Uncalibrated; measured on "
        "a frame from the first second it would almost never fire, since an image-to-video clip "
        "starts from its keyframe. Used only while the image encoder is not installed: on the "
        "128 clips behind keyframe_match_floor it passed 117 keyframes paired with another "
        "shot's middle frame, and a face that morphed into a fanged grimace scored 0.98.")},
    "keyframe_match_floor": {"value": 0.5, "why": (
        "Image-encoder cosine between a cinematic clip's keyframe and its middle frame "
        "(keyframe_match, DINOv2 base at the pinned revision). Measured 2026-10-16 on 128 "
        "music-video cuts from one machine (four videos: a saloon card game, a night forest "
        "with a wolf, an animated lakeside story, a neon city): a keyframe against its own "
        "clip scored 0.41-0.99, median 0.93; against the middle of another shot of the same "
        "video, median 0.33. The three own clips under 0.5 are ones a person should see: a "
        "face that morphs into a fanged grimace (0.45), a running figure smeared into motion "
        "blur (0.41) and a shot that fades to near black (0.498). The next three up (0.52-0.55) "
        "are a man turning round, an explosion and a figure seen from a new angle, which are "
        "the shot working, so the floor stays under them.")},
    "vlm_score_floor": {"value": 5, "why": (
        "The vision review's 0-10 quality_score (review_video_quality); under 5 the reviewer "
        "itself calls the clip below average. Not yet measured against clips a person has "
        "judged, so it holds a clip for a look rather than failing it.")},
}

_FLAG_TEXT = {
    "unreadable": "the file could not be decoded",
    "black_frames": "black frames",
    "black_tiles": "black tiles (NaN latents decode as black rectangles)",
    "clipped_highlights": "blown-out highlights",
    "crushed_shadows": "crushed shadows",
    "washed_out": "washed out (low contrast, lifted blacks)",
    "desaturated": "almost no colour",
    "oversaturated": "posterised, oversaturated colour",
    "frozen": "frozen video (frames do not change)",
    "flashes": "flashing frames (brief white-outs or colour bursts)",
    "wrong_size": "wrong frame size",
    "wrong_frame_count": "wrong number of frames",
    "low_colour_match": "colours drift from the keyframe",
    "low_keyframe_match": "the middle of the clip no longer shows what the keyframe showed",
}


# Checks that are recorded as observations, not flags: over the 171 clips in a
# local render folder (Wan 2.2 5B/14B T2V and I2V, LTX 2.3/2.5, Hunyuan I2V,
# MiniMax H3, CogVideoX) each of these fired on renders a person judged fine,
# and none on a render known to be damaged. A check moves back to a flag when
# its threshold stops marking good clips; scripts/video_quality_scan.py shows
# the metrics to calibrate against.
OBSERVED_ONLY: Dict[str, str] = {
    "black_tiles": (
        "60 of 171 clips, all of the ones inspected dark scenery (night sky, black studio "
        "backdrops): scenery black decodes to the same 0-6 luma as a NaN rectangle, and "
        "requiring the tile to be lit elsewhere in the clip still left 20 good clips"),
    "crushed_shadows": "12 of 171, deliberate dark neon grades",
    "desaturated": "5 of 171, colourless subjects (white and grey objects)",
    "oversaturated": "6 of 171, neon-lit scenes",
    "frozen": "21 of 171, including slow push-ins whose frames do change",
}


# ── What a failed check does to the clip ─────────────────────────────────────
# Operator decision 2026-10-06 (T014), chosen from: deliver the clip with its
# flag pill, re-render it once automatically, or hold it for a person's look.
# A clip with any flag is held: its review state is "needs review" with the
# flags as the reason, automatic next steps skip it (registration into
# Documents, the next music-video cut) until a person approves it or
# re-renders it, and re-rendering is one click and never automatic. An
# automatic re-render spends GPU time on every misfire and can fail the same
# way twice; a pill alone let a damaged clip go on as done.
#
# Measured against: the same 171 real renders as OBSERVED_ONLY. The checks
# that stay flags (black frames, clipped highlights, washed out, wrong size,
# wrong length, unreadable) marked 4 of them: a NaN-damaged clip whose frames
# go black, two blown-out Wan 14B T2V renders and one high-key CogVideoX shot.
# So about 1 clip in 40 waits for a person. low_vlm_score and low_colour_match
# (QUALITY_THRESHOLDS vlm_score_floor, colour_match_floor) are not measured on
# that set yet; low_keyframe_match (keyframe_match_floor) held 3 of 128
# music-video cuts, see its entry. A render that is blank or fully black never
# reaches this: comfyui_video_generator._looks_like_blank_video fails it outright.
NEEDS_REVIEW = "needs_review"
QUALITY_FLAG_OUTCOME: Dict[str, str] = {
    code: NEEDS_REVIEW for code in (
        "unreadable", "black_frames", "clipped_highlights", "washed_out",
        "wrong_size", "wrong_frame_count", "low_vlm_score", "low_colour_match", "flashes",
        "low_keyframe_match",
        # Records written before the colour match was named for what it is.
        "low_identity_score",
    )
}


def review_hold(quality: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The review state a clip's quality record puts it in, or None when nothing holds it.

    A flag code missing from QUALITY_FLAG_OUTCOME holds the clip too: a new
    check must not deliver its failures by default.
    """
    flags = [f for f in ((quality or {}).get("flags") or []) if isinstance(f, dict) and f.get("code")]
    held = [f for f in flags if QUALITY_FLAG_OUTCOME.get(f["code"], NEEDS_REVIEW) == NEEDS_REVIEW]
    if not held:
        return None
    return {
        "state": NEEDS_REVIEW,
        "codes": [f["code"] for f in held],
        "reasons": [f.get("message") or _FLAG_TEXT.get(f["code"], f["code"]) for f in held],
    }


def _t(key: str):
    return QUALITY_THRESHOLDS[key]["value"]


def _flag(code: str, detail: str) -> Dict[str, str]:
    return {"code": code, "message": f"{_FLAG_TEXT[code]}: {detail}"}


def expected_output_frames(requested: int, interpolation: int = 1) -> int:
    """Frames the MP4 holds for a requested length: RIFE's multiplier m turns n
    frames into (n - 1) * m + 1."""
    n = max(1, int(requested or 0))
    m = max(1, int(interpolation or 1))
    return (n - 1) * m + 1


def frame_grid_step(frame_rule: Optional[str]) -> int:
    """The step of a "4n+1"-style rule, or 1 when there is none."""
    import re

    m = re.match(r"^(\d+)[a-z]\+\d+$", str(frame_rule or "").replace(" ", ""))
    return int(m.group(1)) if m else 1


def _analyse_frame(rgb) -> Dict[str, float]:
    import numpy as np

    f = rgb.astype(np.float32)
    luma = 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]
    mx = f.max(axis=2)
    sat = np.where(mx > 0, (mx - f.min(axis=2)) / np.maximum(mx, 1e-6), 0.0)
    lit = mx > 20
    n = _t("tile_grid")
    h, w = luma.shape
    black_tiles = 0
    if float(luma.mean()) >= _t("black_tile_scene_luma"):
        for ty in range(n):
            for tx in range(n):
                tile = luma[ty * h // n:(ty + 1) * h // n, tx * w // n:(tx + 1) * w // n]
                if tile.size and float(np.percentile(tile, 99)) <= _t("dark_luma"):
                    black_tiles += 1
    return {
        "mean_luma": float(luma.mean()),
        "p99_luma": float(np.percentile(luma, 99)),
        "spread": float(np.percentile(luma, 95) - np.percentile(luma, 5)),
        "clipped": float((luma >= _t("clipped_luma")).mean()),
        "crushed": float((luma <= _t("crushed_luma")).mean()),
        "saturation": float(sat[lit].mean()) if lit.any() else 0.0,
        "oversaturated": float((sat[lit] > 0.9).mean()) if lit.any() else 0.0,
        "black_tiles": black_tiles,
    }


def inspect_video_frames(
    video_path: str | Path,
    *,
    expected_width: Optional[int] = None,
    expected_height: Optional[int] = None,
    expected_frames: Optional[int] = None,
    frame_tolerance: int = 0,
) -> Dict[str, Any]:
    """Decode a clip and flag what makes it unusable: black frames or tiles,
    clipped highlights, crushed shadows, a washed-out or colourless image,
    posterised colour, frozen motion, and a size or length other than the
    request's. Returns {"readable", "width", "height", "frames", "fps",
    "duration_s", "sampled", "metrics", "flags": [{"code", "message"}],
    "observations": [...]}; a check in OBSERVED_ONLY reports under
    observations, not flags. Thresholds: QUALITY_THRESHOLDS. Never raises."""
    import numpy as np

    out: Dict[str, Any] = {"readable": False, "flags": [], "metrics": {}}
    p = Path(video_path)
    try:
        import av
    except ImportError:
        out["error"] = "PyAV is not installed"
        return out
    if not p.is_file():
        out["flags"].append(_flag("unreadable", f"no file at {p}"))
        return out

    diffs: list = []
    frame_means: list = []
    samples: Dict[int, Any] = {}
    try:
        with av.open(str(p)) as container:
            stream = container.streams.video[0]
            out["width"], out["height"] = int(stream.codec_context.width), int(stream.codec_context.height)
            rate = stream.average_rate or stream.guessed_rate
            out["fps"] = round(float(rate), 3) if rate else None
            declared = int(stream.frames or 0)
            step = max(1, (declared or 64) // _t("samples"))
            aspect = out["height"] / max(1, out["width"])
            small_w = 160
            small_h = max(2, int(round(small_w * aspect / 2)) * 2)
            prev_luma = last = None
            count = 0
            for frame in container.decode(stream):
                rgb = frame.to_ndarray(width=small_w, height=small_h, format="rgb24")
                luma = rgb.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
                if prev_luma is not None:
                    diffs.append(float(np.abs(luma - prev_luma).mean()))
                prev_luma = luma
                frame_means.append(float(luma.mean()))
                if count % step == 0:
                    samples[count] = rgb
                last = (count, rgb)
                count += 1
            if last is not None:
                samples[last[0]] = last[1]
            out["frames"] = count
            out["duration_s"] = round(count / float(rate), 3) if rate and count else None
    except Exception as e:  # noqa: BLE001 — a clip that will not decode is a flag, not a crash
        out["flags"].append(_flag("unreadable", str(e)[:200]))
        return out

    if not samples:
        out["flags"].append(_flag("unreadable", "no video frames"))
        return out
    out["readable"] = True
    out["sampled"] = sorted(samples)
    per = {i: _analyse_frame(samples[i]) for i in out["sampled"]}
    metric = lambda k: float(np.mean([m[k] for m in per.values()]))  # noqa: E731
    out["metrics"] = {k: round(metric(k), 4) for k in (
        "mean_luma", "spread", "clipped", "crushed", "saturation", "oversaturated")}
    flags = out["flags"]
    n = len(per)

    black = [i for i, m in per.items() if m["p99_luma"] <= _t("dark_luma")]
    out["black_sampled"] = len(black)
    if black:
        flags.append(_flag("black_frames", f"{len(black)} of {n} sampled frames (frames {black[:6]})"))
    tiled = {i: m["black_tiles"] for i, m in per.items() if m["black_tiles"]}
    if tiled:
        worst = max(tiled.values())
        flags.append(_flag("black_tiles", f"in {len(tiled)} of {n} sampled frames, up to {worst} of "
                                          f"{_t('tile_grid') ** 2} tiles (frames {sorted(tiled)[:6]})"))
    if out["metrics"]["clipped"] > _t("clipped_share"):
        flags.append(_flag("clipped_highlights", f"{out['metrics']['clipped']:.0%} of pixels at full white"))
    if out["metrics"]["crushed"] > _t("crushed_share") and not black:
        flags.append(_flag("crushed_shadows", f"{out['metrics']['crushed']:.0%} of pixels at full black"))
    if out["metrics"]["spread"] < _t("washed_out_spread") and out["metrics"]["mean_luma"] > _t("washed_out_mean"):
        flags.append(_flag("washed_out", f"luma spread {out['metrics']['spread']:.0f} of 255 "
                                         f"around a mean of {out['metrics']['mean_luma']:.0f}"))
    if out["metrics"]["saturation"] < _t("desaturated") and not black:
        flags.append(_flag("desaturated", f"mean saturation {out['metrics']['saturation']:.2f}"))
    if out["metrics"]["oversaturated"] > _t("oversaturated_share"):
        flags.append(_flag("oversaturated", f"{out['metrics']['oversaturated']:.0%} of pixels fully saturated"))

    if len(diffs) >= 4:
        run = best = 0
        for d in diffs:
            run = run + 1 if d < _t("frozen_diff") else 0
            best = max(best, run)
        out["metrics"]["longest_still_run"] = best + 1 if best else 0
        if best + 1 >= _t("frozen_share") * out["frames"] and best:
            flags.append(_flag("frozen", f"{best + 1} of {out['frames']} frames unchanged in one run"))

    if len(frame_means) >= 9:
        means = np.asarray(frame_means)
        flashing = [
            i for i in range(len(means))
            if means[i] - float(np.median(np.r_[means[max(0, i - 4):i], means[i + 1:i + 5]])) > _t("flash_luma")
        ]
        out["metrics"]["flash_frames"] = len(flashing)
        if len(flashing) >= _t("flash_min_frames") and len(flashing) >= _t("flash_share") * len(means):
            flags.append(_flag("flashes", f"{len(flashing)} of {len(means)} frames flash brighter than "
                                          f"the frames around them (frames {flashing[:6]})"))

    if expected_width and expected_height and (out["width"], out["height"]) != (int(expected_width), int(expected_height)):
        flags.append(_flag("wrong_size", f"{out['width']}x{out['height']}, asked for "
                                         f"{int(expected_width)}x{int(expected_height)}"))
    if expected_frames and abs(out["frames"] - int(expected_frames)) > int(frame_tolerance):
        flags.append(_flag("wrong_frame_count", f"{out['frames']} frames, expected {int(expected_frames)}"
                                                f" (±{int(frame_tolerance)})"))
    out["observations"] = [f for f in flags if f["code"] in OBSERVED_ONLY]
    out["flags"] = [f for f in flags if f["code"] not in OBSERVED_ONLY]
    return out


DEFAULT_VIDEO_REVIEW_MODEL = "minicpm-v4.5:latest"

_REVIEW_PROMPT = (
    "These {n} frames are sampled in order from a {dur}s AI-generated video clip. "
    "Review it as a strict QA reviewer of generated video. Reply with ONLY a JSON "
    "object with these keys: "
    '"summary" (one sentence: what happens across the clip), '
    '"temporal_coherence" (does the subject/motion stay consistent frame-to-frame, '
    "or morph/flicker/teleport — be specific), "
    '"artifacts" (array of concrete visual defects: warping, extra limbs, texture '
    "crawl, blur, duplicated objects; empty array if none), "
    '"quality_score" (integer 0-10, 10 = flawless), '
    '"justification" (one line for the score).'
)


def _extract_frames_b64(video_path: str | Path, n: int = 6, width: int = 448) -> list[str]:
    """Sample n evenly-spaced frames as base64 JPEGs via ffmpeg. [] on any failure."""
    import base64
    import subprocess
    import tempfile

    p = Path(video_path)
    if not p.exists():
        return []
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=nb_frames", "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
            capture_output=True, text=True, timeout=15,
        )
        nb = int((probe.stdout or "0").strip() or 0)
    except Exception:
        nb = 0
    step = max(1, nb // n) if nb else 1

    with tempfile.TemporaryDirectory() as td:
        pattern = f"select='not(mod(n\\,{step}))'" if nb else "select='eq(pict_type\\,I)'"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(p),
                 "-vf", f"{pattern},scale={width}:-1", "-frames:v", str(n),
                 "-vsync", "vfr", f"{td}/f%02d.jpg"],
                capture_output=True, timeout=60,
            )
        except Exception as e:
            logger.warning("video review: ffmpeg frame extract failed: %s", e)
            return []
        frames = sorted(Path(td).glob("f*.jpg"))
        out = []
        for fp in frames[:n]:
            try:
                out.append(base64.b64encode(fp.read_bytes()).decode())
            except Exception:
                pass
        return out


# A review that produced no score has not passed: the record reads "not
# reviewed" with the reason, and every reader shows that state rather than
# nothing, which would look the same as a clean pass.
REVIEW_REASON_TEXT: Dict[str, str] = {
    "model_not_installed": "the review model {model} is not installed",
    "ollama_unreachable": "Ollama could not be asked which models are installed",
    "no_frames": "no frames could be read from the clip",
    "vlm_unavailable": "the review model could not be run",
    "unparseable_review": "the review model's reply was not a review",
    "no_score": "the review model gave no score",
    "review_error": "the review could not run",
}


def not_reviewed(reason: str, *, model: Optional[str] = None, detail: str = "") -> Dict[str, Any]:
    """The record of a clip the vision review did not score, in plain words."""
    message = REVIEW_REASON_TEXT.get(reason, reason).format(model=model or "?")
    if detail:
        message = f"{message} ({detail[:160]})"
    return {"status": "not_reviewed", "available": False, "model": model,
            "reason": reason, "message": message}


def _installed_ollama_tags() -> Optional[set]:
    """Tags Ollama reports as pulled, or None when Ollama cannot be asked."""
    try:
        import ollama
        resp = ollama.list()
    except Exception as e:  # noqa: BLE001 — unreachable is a reason, not a crash
        logger.debug("video review: ollama.list() failed: %s", e)
        return None
    models = resp.get("models", []) if hasattr(resp, "get") else getattr(resp, "models", [])
    tags: set = set()
    for m in models or []:
        tag = getattr(m, "model", None)
        if tag is None and hasattr(m, "get"):
            tag = m.get("model") or m.get("name")
        if tag is None:
            tag = getattr(m, "name", None)
        if tag:
            tags.add(str(tag))
    return tags


def resolve_review_model(model: str) -> tuple:
    """(installed tag, None) for the review model, or (None, reason code).

    Matches the tag exactly, or a bare name against its ``:latest`` tag. Never
    substitutes a different vision model: the score would be another reviewer's
    under this one's name.
    """
    tags = _installed_ollama_tags()
    if tags is None:
        return None, "ollama_unreachable"
    want = (model or "").strip()
    if want in tags:
        return want, None
    if ":" not in want and f"{want}:latest" in tags:
        return f"{want}:latest", None
    return None, "model_not_installed"


def review_video_quality(
    video_path: str | Path,
    *,
    sample_frames: int = 6,
    model: Optional[str] = None,
    annotate: bool = False,
) -> Dict[str, Any]:
    """VLM temporal QA of a generated clip — the real signal compute_frame_consistency
    only gestured at. Samples frames and asks a video-capable local VLM (default
    MiniCPM-V 4.5) to judge scene, temporal coherence, artifacts, and a 0-10 score.

    Catches the failure single-frame metrics can't: subject morphing / flicker /
    teleporting across frames. Never raises. ``status`` is "reviewed" only when
    the model returned a score; otherwise "not_reviewed" with a ``reason`` code
    and a plain ``message`` (see REVIEW_REASON_TEXT). The model is checked
    against what Ollama has installed before any frame is read, so a missing
    model is known up front. ``available`` stays for older readers: the model
    answered with a parseable review.

    annotate=True writes the result into the asset's .metrics.json sidecar.
    """
    requested = model or __import__("os").environ.get(
        "GUAARDVARK_VIDEO_REVIEW_MODEL", DEFAULT_VIDEO_REVIEW_MODEL
    )
    result = _review_clip(video_path, requested, sample_frames)
    if annotate:
        annotate_asset(video_path, {"vlm_review": result})
    return result


def _review_clip(video_path: str | Path, requested: str, sample_frames: int) -> Dict[str, Any]:
    model, missing = resolve_review_model(requested)
    if model is None:
        return not_reviewed(missing, model=requested)

    frames = _extract_frames_b64(video_path, n=sample_frames)
    if not frames:
        return not_reviewed("no_frames", model=model)

    dur = compute_basic_video_stats(video_path).get("duration_s", "?")
    prompt = _REVIEW_PROMPT.format(n=len(frames), dur=dur)

    try:
        import ollama
        from backend.utils.ollama_resource_manager import think_payload
        resp = ollama.chat(
            model=model,
            messages=[{"role": "user", "content": prompt, "images": frames}],
            format="json",
            options={"temperature": 0.2, "num_predict": 500},
            **think_payload(model),
        )
        raw = (resp["message"]["content"] or "").strip()
    except Exception as e:  # noqa: BLE001 — a failed call is a reason, never a crash
        logger.warning("video review: VLM call failed: %s", e)
        return not_reviewed("vlm_unavailable", model=model, detail=str(e))

    review: Any = {}
    try:
        review = json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                review = json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    if not review or not isinstance(review, dict):
        result = not_reviewed("unparseable_review", model=model)
        result["raw"] = raw[:300]
        return result

    try:
        score = int(round(float(review.get("quality_score"))))
        review["quality_score"] = max(0, min(10, score))
    except (TypeError, ValueError):
        review["quality_score"] = None

    if review["quality_score"] is None:
        result = not_reviewed("no_score", model=model)
    else:
        result = {"status": "reviewed", "model": model, "reason": None, "message": None}
    result.update({"available": True, "frames_reviewed": len(frames), "review": review})
    return result


def annotate_asset(asset_path: str | Path, metrics: Dict[str, Any]) -> None:
    """Write/append a .metrics.json sidecar next to the asset for later inspection."""
    try:
        p = Path(asset_path)
        side = p.with_suffix(p.suffix + ".metrics.json")
        import json
        existing = {}
        if side.exists():
            try:
                existing = json.loads(side.read_text())
            except Exception:
                pass
        existing.update(metrics)
        side.write_text(json.dumps(existing, indent=2))
    except Exception as e:
        logger.debug("could not write metrics sidecar for %s: %s", asset_path, e)


# Convenience for smoke test callers
def score_smoke_vs_refs(
    ref_image_paths: list[str], smoke_path: str, *, analyzer=None
) -> Dict[str, Any]:
    stats = compute_basic_video_stats(smoke_path)  # works for png too (size only)
    ident = score_smoke_identity(ref_image_paths, smoke_path, analyzer=analyzer)
    return {"stats": stats, "identity": ident}
