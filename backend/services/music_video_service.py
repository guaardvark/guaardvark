"""Music-video pipeline state machine. DB-persisted, crash-resumable.

Owns the transition graph for a MusicVideo through its stages:
  draft → analyzing → awaiting_approval → generating → assembling → complete

Cloned 1:1 from production_service.py (the proven swarm pattern): every
transition is a single atomic UPDATE-WHERE commit, so re-dispatching at a stage
other than an agent's expected predecessor is a no-op. That idempotency is what
makes crash-resume + the per-clip tail-call dispatch (see music_video_tasks.py)
safe against double-fires.

Also home to the PURE, deterministic cut-cadence planner (`compute_cut_plan`) —
no I/O, no GPU — so it unit-tests in isolation.
"""
from __future__ import annotations

import logging
import math
import os
import re
import subprocess
import time
import uuid
from fractions import Fraction
from math import gcd
from pathlib import Path
from typing import Any, Optional

from backend.models import MusicVideo
from backend.services.music_video_performance import PERFORMANCE_KIND
from backend.services.pipeline_service import (
    PipelineService,
    TERMINAL_STATUSES,  # noqa: F401  re-exported for back-compat
    _coerce_error,      # noqa: F401  re-exported for back-compat
)

log = logging.getLogger(__name__)


VALID_TRANSITIONS: dict[str, str] = {
    "draft": "analyzing",
    "analyzing": "awaiting_approval",
    "awaiting_approval": "generating",
    "generating": "assembling",
    "assembling": "complete",
    # "cancelled" is a terminal state set directly by the cancel handler (not via
    # normal advance). Listed here for completeness / introspection even though
    # the state machine doesn't transition *into* it the normal way.
    "cancelled": "cancelled",
}


# Maps a current_stage to the agent that resumes work there. None means the
# stage is user-gated (no auto-resume on boot).
STAGE_TO_AGENT: dict[str, str | None] = {
    "draft": None,                 # pre-pipeline — kickoff advances out of it
    "analyzing": "analyzer",
    "awaiting_approval": None,      # USER GATE: cost approval before any GPU spend
    "generating": "clip_generator",  # self-re-dispatching per-clip generator
    "assembling": "assembler",
    "cancelled": None,             # terminal via explicit user cancel; no agent
}


def held_cuts(clips: list | None) -> list:
    """Rendered cuts a quality check holds for review (state "needs review").

    The video is not assembled while any is held: a person approves or
    re-renders each one (video_consistency_metrics.QUALITY_FLAG_OUTCOME).
    """
    from backend.services.video_consistency_metrics import NEEDS_REVIEW
    return [
        c for c in clips or []
        if c.get("status") == "done" and (c.get("review") or {}).get("state") == NEEDS_REVIEW
    ]


# --- Cut cadence (pure) ------------------------------------------------------

MIN_CLIP_S = 0.6   # floor: never emit a cut shorter than this


def _beats_per_cut(energy: float, emin: float, emax: float) -> int:
    """Map a section's energy to how many beats one cut should span.

    High energy → cut every beat (K=1); quietest → every 8 beats. Normalized
    WITHIN this song so the spread is relative, not absolute.
    """
    if emax <= emin:
        return 2
    t = (energy - emin) / (emax - emin)   # 0..1
    return max(1, round(8 - 7 * t))       # t=1 → 1 beat; t=0 → 8 beats


def _section_for(t: float, sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Section covering time ``t`` (seconds); falls back to the last section."""
    for sec in sections:
        if sec["start"] <= t < sec["end"]:
            return sec
    return sections[-1]


def _split_long_cuts(cuts: list[dict[str, Any]], max_cut_s: float | None) -> list[dict[str, Any]]:
    """Split any cut longer than ``max_cut_s`` into near-equal forward sub-cuts.

    WHY: a generated i2v clip is at most ~``max_clip_s`` seconds of real forward
    motion (the WAN frame clamp). If the planner emits a slot longer than a clip
    can fill, the only ways to cover it are reverse (the moonwalk) or a freeze. So
    instead we make the planner size its slots to what a forward clip can deliver:
    a cut of length L becomes ``ceil(L / max_cut_s)`` equal sub-cuts, each ≤
    max_cut_s. One clip per sub-cut, all forward. ``max_cut_s`` is
    ``max_clip_s × max_stretch`` — the per-video stretch budget (see _settings).

    No-op when ``max_cut_s`` is falsy (keeps the planner pure for unit tests).
    """
    if not max_cut_s or max_cut_s <= 0:
        return cuts
    out: list[dict[str, Any]] = []
    for c in cuts:
        length = c["end_s"] - c["start_s"]
        if length <= max_cut_s + 1e-6:
            out.append(c)
            continue
        n_sub = math.ceil(length / max_cut_s)
        sub = length / n_sub
        for j in range(n_sub):
            s0 = c["start_s"] + j * sub
            s1 = c["end_s"] if j == n_sub - 1 else c["start_s"] + (j + 1) * sub
            out.append({**c, "start_s": s0, "end_s": s1})
    return out


def _coarsen_cuts_for_slow_pace(cuts: list[dict[str, Any]], duration: float) -> list[dict[str, Any]]:
    """When the user/treatment asked for slow/dreamlike pacing, aggressively merge
    adjacent cuts so the final edit has fewer, longer, more atmospheric holds instead
    of frantic beat-sliced micro-cuts. This runs *after* the energy-based grouping
    but *before* the max_cut_s split (so we don't fight the forward-clip budget).
    Target: roughly one cut every 2-4s for dreamy material (user can still override
    via max_stretch for the fill slowdown).
    """
    if not cuts or len(cuts) <= 1:
        return cuts
    # Rough target: for a short song aim for ~8-14 cuts max; for longer scale gently.
    target_max = max(6, int(duration / 2.2))
    if len(cuts) <= target_max:
        return cuts

    out: list[dict[str, Any]] = [dict(cuts[0])]
    for c in cuts[1:]:
        if len(out) >= target_max:
            out.append(dict(c))
            continue
        prev = out[-1]
        p_len = prev["end_s"] - prev["start_s"]
        c_len = c["end_s"] - c["start_s"]
        e_delta = abs(float(prev.get("energy", 0.0)) - float(c.get("energy", 0.0)))
        # Merge if combined is still reasonable or energies are similar (calm section)
        if (p_len + c_len < 5.5) or (e_delta < 0.18 and p_len < 4.0):
            prev["end_s"] = c["end_s"]
            prev["energy"] = (float(prev.get("energy", 0.0)) + float(c.get("energy", 0.0))) / 2.0
        else:
            out.append(dict(c))
    return out


def compute_cut_plan(
    beat_times: list[float],
    sections: list[dict[str, Any]],
    duration: float,
    max_cut_s: float | None = None,
    slow_pace: bool = False,
    min_cut_s: float | None = None,
) -> list[dict[str, Any]]:
    """Build an energy-aware, beat-snapped cut plan covering [0, duration].

    Returns ordered cuts: [{index, start_s, end_s, energy, section_label}].
    - Boundaries (except the final one) are exact beat timestamps.
    - Slow cuts in low-energy sections, near-every-beat in high-energy ones.
    - Every cut respects MIN_CLIP_S; the final cut is snapped to the song end so
      audio and video coterminate. Deterministic — same inputs → same plan.
    - When ``max_cut_s`` is given, no cut exceeds it (long holds are split into
      forward sub-cuts) so a forward clip can always fill its slot without a
      reverse. ``None`` (default) leaves cut lengths untouched.
    - When BOTH ``min_cut_s`` and ``max_cut_s`` are given, each cut is sized toward
      an energy-mapped TARGET length in ``[min_cut_s, max_cut_s]`` (high energy →
      min, calm → max), beat-snapped. This is how the Clip Stretch setting actually
      lengthens clips: the caller passes ``min/max = wan_motion_s × stretch-derived``
      bounds, and ``fill_clip_to_duration`` later time-stretches the ~2s WAN motion
      up to fill the longer slot. When either is ``None`` the legacy energy-only
      ``_beats_per_cut`` mapping is used (keeps the pure planner unit tests intact).
    """
    if not sections:
        sections = [{"label": "unlabeled", "start": 0.0, "end": duration, "mean_energy": 0.0}]

    # No beats detected → one cut for the whole song (degenerate but valid).
    if not beat_times:
        sec = sections[0]
        cuts = [{
            "start_s": 0.0, "end_s": duration,
            "energy": sec.get("mean_energy", 0.0), "section_label": sec.get("label", "unlabeled"),
        }]
        cuts = _split_long_cuts(cuts, max_cut_s)
        for i, c in enumerate(cuts):
            c["index"] = i
        return cuts

    energies = [s.get("mean_energy", 0.0) for s in sections]
    emin, emax = min(energies), max(energies)

    cuts: list[dict[str, Any]] = []
    n = len(beat_times)
    bi = 0          # index of the next beat to consume
    cut_start = 0.0

    # When a [min_cut_s, max_cut_s] band is supplied we size cuts toward an energy-mapped
    # target length (scaled by Clip Stretch upstream) instead of the legacy energy→beats map.
    # Needs a representative beat spacing to convert a target length into a whole-beat count.
    use_target = (
        min_cut_s is not None and max_cut_s is not None
        and max_cut_s >= min_cut_s > 0
    )
    if use_target and n >= 2:
        _diffs = sorted(beat_times[i + 1] - beat_times[i] for i in range(n - 1))
        beat_period = _diffs[len(_diffs) // 2]  # median beat interval (tempo-robust)
    else:
        beat_period = 0.0

    while bi < n:
        sec = _section_for(cut_start, sections)
        if use_target and beat_period > 0:
            # high energy (t→1) → shorter target (min_cut_s); calm (t→0) → longer (max_cut_s)
            t = (sec.get("mean_energy", 0.0) - emin) / (emax - emin) if emax > emin else 0.5
            t = min(1.0, max(0.0, t))
            target_s = max_cut_s - t * (max_cut_s - min_cut_s)
            k = max(1, round(target_s / beat_period))
        else:
            k = _beats_per_cut(sec.get("mean_energy", 0.0), emin, emax)
        if slow_pace:
            # For slow/dreamlike treatments, force longer cuts even on high detected energy.
            # Stronger bias + post-merge below so a 29s dreamy song doesn't become 20+ micro-cuts.
            k = max(k, 4)
            k = int(k * 2.5)
        end_i = min(bi + k - 1, n - 1)      # beat index that ends this cut
        cut_end = beat_times[end_i]
        # Floor: extend forward by whole beats until the cut clears MIN_CLIP_S.
        while cut_end - cut_start < MIN_CLIP_S and end_i < n - 1:
            end_i += 1
            cut_end = beat_times[end_i]
        cuts.append({
            "start_s": cut_start,
            "end_s": cut_end,
            "energy": sec.get("mean_energy", 0.0),
            "section_label": sec.get("label", "unlabeled"),
        })
        cut_start = cut_end
        bi = end_i + 1

    # Tail: snap the last boundary to the song end (covers the post-final-beat
    # outro) so the video runs exactly as long as the audio.
    cuts[-1]["end_s"] = duration
    # If snapping somehow left a sub-floor runt, fold it into its predecessor.
    if len(cuts) > 1 and (cuts[-1]["end_s"] - cuts[-1]["start_s"]) < MIN_CLIP_S:
        cuts[-2]["end_s"] = duration
        cuts.pop()

    if slow_pace:
        cuts = _coarsen_cuts_for_slow_pace(cuts, duration)

    # Size every slot to what a forward clip can fill (no reverse needed).
    cuts = _split_long_cuts(cuts, max_cut_s)

    for i, c in enumerate(cuts):
        c["index"] = i
    return cuts


# Bars per cut by the loudness (0..1 within the song) of the two bars a cut starts
# on: loud passages cut every bar, quiet ones hold up to eight. Measured on two
# songs, at 112 BPM and 123 BPM: quiet parts
# 7-8 cuts/min, loud parts 23-29 cuts/min, Wan 2.2 5B render time +14% over the
# energy-quarter planner for the same song (43 cuts against 28).
BARS_PER_CUT_BY_LOUDNESS = ((0.75, 1), (0.45, 2), (0.20, 4), (0.0, 8))
MIN_BAR_CUT_S = 1.5   # a bar shorter than this (fast tempo) cuts every two bars


def compute_bar_cut_plan(
    downbeat_times: list[float],
    bar_energy: list[float],
    sections: list[dict[str, Any]],
    duration: float,
    *,
    beat_times: list[float] | None = None,
    max_cut_s: float | None = None,
    slow_pace: bool = False,
) -> list[dict[str, Any]]:
    """Cut plan on the song's bar grid, paced by its loudness.

    ``downbeat_times``, ``bar_energy`` and ``sections`` come from the analyzer's
    read-the-song mode (song_structure, ``section_count=None``). Every boundary
    is a bar start, a section start always starts a cut, and a cut spans 1, 2, 4
    or 8 bars by ``BARS_PER_CUT_BY_LOUDNESS`` (doubled for ``slow_pace``). A cut
    is never longer than ``max_cut_s`` (what a forward clip can fill) unless a
    single bar is. Returns ``[{index, start_s, end_s, energy, section_label}]``
    like ``compute_cut_plan``, with ``energy`` the 0..1 loudness the cut was
    paced by.
    """
    bars = [float(b) for b in downbeat_times]
    n = len(bars)
    if n == 0:
        return compute_cut_plan(beat_times or [], sections, duration, max_cut_s=max_cut_s,
                                slow_pace=slow_pace)
    energy = [float(e) for e in bar_energy] + [0.0] * max(0, n - len(bar_energy))
    section_starts = {
        i for i, b in enumerate(bars) if i > 0
        and any(abs(b - float(s.get("start", -1))) < 1e-3 for s in sections)
    }
    deltas = sorted(b - a for a, b in zip(bars, bars[1:]))
    bar_len = deltas[len(deltas) // 2] if deltas else duration

    def at(i: int) -> float:
        return bars[i] if i < n else duration

    cuts: list[dict[str, Any]] = []
    i = 0
    while i < n:
        start = 0.0 if i == 0 else bars[i]
        window = energy[i:i + 2]
        loudness = sum(window) / len(window)
        k = next(b for t, b in BARS_PER_CUT_BY_LOUDNESS if loudness >= t)
        if slow_pace:
            k = min(8, k * 2)
        while k * bar_len < MIN_BAR_CUT_S:
            k *= 2
        while k > 1 and max_cut_s and at(min(i + k, n)) - start > max_cut_s:
            k //= 2
        j = i + 1
        while j < i + k and j < n and j not in section_starts:
            j += 1
        cuts.append({
            "start_s": start,
            "end_s": at(j),
            "energy": loudness,
            "section_label": _section_for(start, sections).get("label", "unlabeled") if sections else "unlabeled",
        })
        i = j

    # The tail after the last bar rides on the last cut; split it on a beat if that
    # leaves the cut longer than a clip can fill.
    if max_cut_s and beat_times:
        last = cuts[-1]
        while last["end_s"] - last["start_s"] > max_cut_s:
            inside = [b for b in beat_times if last["start_s"] + MIN_BAR_CUT_S <= b <= last["start_s"] + max_cut_s]
            split = inside[-1] if inside else last["start_s"] + max_cut_s
            cuts.append({**last, "start_s": split})
            last["end_s"] = split
            last = cuts[-1]
    cuts[-1]["end_s"] = duration

    for idx, c in enumerate(cuts):
        c["index"] = idx
    return cuts


# Keyframe and storyboard models in the order a new project prefers them, and
# where each one's install state is read: the Images page's catalog for an
# offline pipeline, the video registry's install plan (unet, encoders, VAE) for
# a ComfyUI one, and the SDXL graph's own check for SDXL, which renders on the
# Images page's SDXL Base ("sd-xl") linked into ComfyUI.
#
# "renders": "stills" means a keyframe without a cast renders as the Images
# page renders that catalog model through ComfyUI
# (music_video_tasks._render_stills_keyframe): steps, guidance, negative and
# canvas limits come from the model's registry rows, not from Music Video's own
# keyframe defaults.
KEYFRAME_MODELS = (
    {"id": "moss-image", "name": "MOSS-Image", "image_model": "moss-image", "renders": "stills"},
    {"id": "zimage-turbo", "name": "Z-Image Turbo", "image_model": "zimage-turbo"},
    # "loras": False: the schnell graph has no LoRA loader, so image LoRAs are
    # refused for it (image_lora_choices.keyframe_model_refusal).
    {"id": "flux-schnell", "name": "FLUX.1 Schnell", "video_model": "flux-schnell", "loras": False},
    {"id": "flux-dev-lora", "name": "FLUX.1 Dev + LoRA", "video_model": "flux-dev"},
    {"id": "sdxl", "name": "SDXL", "sdxl_base": "sd-xl"},
    {"id": "sdxl-lora", "name": "SDXL + LoRAs", "sdxl_base": "sd-xl"},
)
# What a machine with none of them installed opens on.
KEYFRAME_CATALOG_DEFAULT = "flux-schnell"


# The variables that point a FLUX keyframe graph at files other than the
# catalog's (comfyui_image_generator.FLUX_* and FLUX_DEV_*), per video model.
# A video can name the same files itself (settings flux_unet, flux_t5,
# flux_clip, flux_vae). Either way the install plan cannot say whether the
# model is there, so it reads as unknown and is not refused.
_FLUX_FILE_ENV = {
    "flux-schnell": ("GUAARDVARK_FLUX_UNET", "GUAARDVARK_FLUX_T5", "GUAARDVARK_FLUX_CLIP", "GUAARDVARK_FLUX_VAE"),
    "flux-dev": ("GUAARDVARK_FLUX_DEV_UNET", "GUAARDVARK_FLUX_DEV_T5", "GUAARDVARK_FLUX_CLIP", "GUAARDVARK_FLUX_VAE"),
}
_FLUX_FILE_SETTINGS = ("flux_unet", "flux_t5", "flux_clip", "flux_vae")


def _keyframe_install(entry: dict) -> dict:
    """How the page installs a keyframe model: the model downloader it goes
    through (``kind``, as frontend/src/stores/useModelDownloadsStore.js names
    them) and the body that downloader's start route takes."""
    if "video_model" in entry:
        return {"kind": "video", "body": {"model_id": entry["video_model"]}}
    return {"kind": "image", "body": {"model_path": entry.get("image_model") or entry["sdxl_base"]}}


def keyframe_model_rows() -> list[dict]:
    """``{"id", "name", "installed", "install"}`` for each of KEYFRAME_MODELS,
    in order. ``installed`` is None where this machine's state cannot be read;
    ``install`` is what the page sends to install the model (_keyframe_install)."""
    image_models = None
    rows = []
    for entry in KEYFRAME_MODELS:
        installed = None
        try:
            if "image_model" in entry:
                if image_models is None:
                    from backend.services.offline_image_generator import get_image_generator
                    image_models = get_image_generator().get_available_models() or {}
                info = image_models.get(entry["image_model"]) or {}
                installed = info.get("availability") == "ready"
            elif "video_model" in entry:
                from backend.services.video_model_registry import is_plan_installed
                installed = is_plan_installed(entry["video_model"])
                if not installed and any(os.environ.get(name) for name in _FLUX_FILE_ENV[entry["video_model"]]):
                    # The graph loads the person's own files; the install plan
                    # only knows the catalog's file names.
                    installed = None
            elif "sdxl_base" in entry:
                from backend.services.comfyui_image_generator import sdxl_lora_graph_problem
                installed = sdxl_lora_graph_problem(entry["id"]) is None
        except Exception:  # noqa: BLE001 — an unreadable state is reported as unknown
            installed = None
        rows.append({"id": entry["id"], "name": entry["name"], "installed": installed,
                     "install": _keyframe_install(entry)})
    return rows


def keyframe_install_problem(settings: dict | None, rows: list[dict] | None = None) -> dict | None:
    """Why this video's keyframes cannot be drawn here, or None.

    ``{"error", "keyframe_model", "install"}`` when the keyframe model its
    settings name is known not to be installed; ``install`` is the row's, so a
    caller with a page can install it. A model whose state cannot be read is
    let through. A video that stars photos draws no keyframes of its own, and a
    cast with LoRA consistency picks the model from the LoRA
    (music_video_tasks._settings), so neither is checked here.
    """
    settings = settings or {}
    if settings.get("source_photos"):
        return None
    key = str(settings.get("keyframe_model") or "").strip().lower()
    cast_reachable = bool(settings.get("loras") or settings.get("lora_paths") or settings.get("subject_ids"))
    if settings.get("use_lora_consistency") and cast_reachable and not ("flux" in key and "dev" in key):
        return None
    if "flux" in key and any(settings.get(name) for name in _FLUX_FILE_SETTINGS):
        return None
    rows = keyframe_model_rows() if rows is None else rows
    row = next((r for r in rows if r["id"] == key), None)
    if row is None or row["installed"] is not False:
        return None
    ready = [r["name"] for r in rows if r["installed"]]
    where = "Manage Video Models" if row["install"]["kind"] == "video" else "Manage Image Models"
    step = (f"Pick it under Keyframe model on the Music Video page to install it (or Install it in {where})")
    if ready:
        step += f", or use an installed keyframe model: {', '.join(ready)}"
    return {
        "error": f"The keyframe model {row['name']} is not installed, so no keyframe can be drawn. {step}.",
        "keyframe_model": row["id"],
        "install": row["install"],
    }


def melt_found() -> bool:
    """Whether melt, which the Video Editor plugin renders with, is on this machine.

    The plugin's ``/status`` is believed when it reports melt found. It
    resolves melt once at start, so a "not found" from it, or no answer at all
    (the plugin starts with the stage that needs it), is checked against the
    machine: the search VarkVid uses and the path in the plugin's config.yaml.
    Shared by the Music Video and Video Editor pages.
    """
    try:
        import requests
        from backend.services.plugin_bridge import _registry_and_user_prefs
        meta = _registry_and_user_prefs()[0].get_plugin("video_editor")
        base = meta.config.service_url or f"http://127.0.0.1:{meta.port}"
        status = requests.get(f"{base.rstrip('/')}/status", timeout=2).json()
        if ((status.get("prereqs") or {}).get("melt") or {}).get("found"):
            return True
    except Exception:  # noqa: BLE001 - a stopped plugin says nothing about melt
        pass
    from backend.services.varkvid.render import resolve_melt
    if resolve_melt():
        return True
    try:
        import yaml
        config = Path(__file__).resolve().parents[2] / "plugins" / "video_editor" / "config.yaml"
        configured = ((yaml.safe_load(config.read_text()) or {}).get("melt") or {}).get("path")
        if configured and os.access(configured, os.X_OK):
            return True
    except Exception:  # noqa: BLE001 - no readable config means no configured path
        pass
    return False


def melt_problem() -> str | None:
    """Why a finished music video could not be assembled on this machine, or
    None: the Video Editor plugin renders the final cut with melt (melt_found)."""
    if melt_found():
        return None
    return ("The finished music video is assembled with melt, which is not installed on this machine. "
            "Install it (Linux: sudo apt-get install -y melt, or install Shotcut; macOS: brew install mlt)")


def stills_keyframe_model(keyframe_model: str | None) -> str | None:
    """The Images page catalog model a keyframe renders as, for an entry of
    KEYFRAME_MODELS declared ``"renders": "stills"``; None for the others."""
    key = (keyframe_model or "").strip().lower()
    for entry in KEYFRAME_MODELS:
        if entry["id"] == key and entry.get("renders") == "stills":
            return entry["image_model"]
    return None


def default_keyframe_model(rows: list[dict] | None = None) -> str:
    """The first installed model in KEYFRAME_MODELS, else KEYFRAME_CATALOG_DEFAULT."""
    rows = keyframe_model_rows() if rows is None else rows
    return next((r["id"] for r in rows if r["installed"]), KEYFRAME_CATALOG_DEFAULT)


def stored_keyframe_model(settings: dict | None) -> str:
    """The keyframe model a video's settings name. A video saved before the
    model was stored rendered on KEYFRAME_CATALOG_DEFAULT; it keeps that while
    it is installed, and otherwise takes the model a new video would."""
    named = (settings or {}).get("keyframe_model")
    if named:
        return named
    rows = keyframe_model_rows()
    if any(r["id"] == KEYFRAME_CATALOG_DEFAULT and r["installed"] for r in rows):
        return KEYFRAME_CATALOG_DEFAULT
    return default_keyframe_model(rows)


def probe_duration(path: str) -> float:
    """Duration of a media file in seconds via ffprobe. 0.0 if unknown."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=30,
        )
        return float(out.stdout.strip())
    except (ValueError, subprocess.SubprocessError, OSError):
        return 0.0


# Frame cadence. A clip reaches the timeline clean when its frames are played
# by index, one per timeline frame: every ``keep_every``-th frame kept, or each
# frame shown ``repeat`` times. Its speed is then src_fps*repeat /
# (out_fps*keep_every). Re-timing by timestamp instead (setpts then -r) drops
# or doubles a frame wherever the two rates drift apart, which shows as judder.

# Highest frame interpolation a cut is rendered with to land on a clean cadence.
# 3 covers every case of a 16 fps model on a 24 fps timeline. At 4 a 24 fps
# model (Wan 5B) could hold the 1.3x default slowdown (1.333x) instead of
# moving to 1.5x, with twice the interpolated frames held in memory; not yet
# measured on a 32 GB machine.
MAX_CADENCE_MULTIPLIER = 3
# A filled clip is encoded again by the assembler.
FILL_CRF = 14
# How far above the speed asked for a clean speed may sit (the tail of the
# clip is trimmed), and how many held frames may end a clip that falls short.
CADENCE_SNAP = 0.25
CADENCE_HOLD_FRAMES = 2
_CADENCE_EPS = 1e-3


def probe_frame_rate(path: str) -> Optional[Fraction]:
    """Frame rate of a video's picture, or None when it cannot be read."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=r_frame_rate,avg_frame_rate", "-of", "default=noprint_wrappers=1", path],
            capture_output=True, text=True, timeout=30,
        )
        found = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
        rates = []
        for key in ("r_frame_rate", "avg_frame_rate"):
            num, _, den = (found.get(key) or "").partition("/")
            if num and float(num) > 0 and float(den or 1) > 0:
                rates.append(Fraction(int(num), int(den or 1)))
            else:
                rates.append(None)
        base, avg = rates
        # The base rate is exact for a constant-rate file; a variable-rate
        # file only has its average.
        if base and (avg is None or abs(float(base) - float(avg)) <= 0.01 * float(avg)):
            return base
        return avg.limit_denominator(1001) if avg else None
    except (ValueError, ZeroDivisionError, subprocess.SubprocessError, OSError):
        return None


def plan_cadence(native_fps: float, out_fps: float, wanted_stretch: float, *, lo: float = 1.0,
                 hi: float = 2.0, interpolate: bool = True,
                 max_multiplier: int = MAX_CADENCE_MULTIPLIER) -> Optional[dict]:
    """The frame interpolation and slowdown that put a clip of ``native_fps``
    on an ``out_fps`` timeline clean: {multiplier, stretch, keep_every, repeat}
    with stretch in [lo, hi] nearest ``wanted_stretch``, or None when no clean
    speed lies in that range. Without ``interpolate`` the multiplier stays 1.
    Speeds that show each frame once come first, then the nearest, then the
    lower multiplier."""
    try:
        native, out = Fraction(native_fps).limit_denominator(1001), Fraction(out_fps).limit_denominator(1001)
    except (TypeError, ValueError):
        return None
    if native <= 0 or out <= 0:
        return None
    best = None
    for m in range(1, (max(1, int(max_multiplier)) if interpolate else 1) + 1):
        steps = [(d, 1) for d in range(1, 9) if gcd(m, d) == 1] + [(1, u) for u in range(2, 5)]
        for keep_every, repeat in steps:
            stretch = float(native * m * repeat / (out * keep_every))
            if not lo - _CADENCE_EPS <= stretch <= hi + _CADENCE_EPS:
                continue
            rank = (repeat > 1, round(abs(stretch - wanted_stretch), 6), repeat, m)
            if best is None or rank < best[0]:
                best = (rank, {"multiplier": m, "stretch": stretch, "keep_every": keep_every, "repeat": repeat})
    return best[1] if best else None


def even_cadence(src_fps, out_fps: float, src_len: float, target_s: float,
                 max_stretch: float) -> Optional[tuple]:
    """(keep_every, repeat) that plays a rendered clip onto the timeline by
    frame index and still fills ``target_s``, or None when no clean speed does.

    The speed aimed for is the slot over the clip's length, at least 1 and at
    most ``max_stretch``. A clean speed up to CADENCE_SNAP above it is taken
    (the clip's tail is trimmed); one below it only when the clip then ends at
    most CADENCE_HOLD_FRAMES short. A slot longer than ``max_stretch`` covers
    ends on a held frame either way, so there the clean speed nearest the cap
    from below is taken."""
    if not src_fps or not out_fps or src_len <= 0 or target_s <= 0:
        return None
    src, out = Fraction(src_fps).limit_denominator(1001), Fraction(out_fps).limit_denominator(1001)
    needed = target_s / src_len
    capped = needed > max_stretch + _CADENCE_EPS
    aim = min(max(needed, 1.0), max_stretch)
    best = None
    for keep_every, repeat in [(d, 1) for d in range(1, 9)] + [(1, u) for u in range(2, 5)]:
        stretch = float(src * repeat / (out * keep_every))
        if not 1.0 - _CADENCE_EPS <= stretch <= max_stretch + _CADENCE_EPS:
            continue
        if capped:
            if stretch < aim * (1.0 - CADENCE_SNAP):
                continue
        elif (stretch > aim * (1.0 + CADENCE_SNAP) + _CADENCE_EPS
              or target_s - src_len * stretch > CADENCE_HOLD_FRAMES / float(out)):
            continue
        rank = (round(abs(stretch - aim), 6), repeat)
        if best is None or rank < best[0]:
            best = (rank, (keep_every, repeat))
    return best[1] if best else None


def fill_clip_to_duration(
    src_clip: str,
    target_s: float,
    output_path: str,
    *,
    fps: int = 24,
    width: int = 1080,
    height: int = 1920,
    method: str = "forward",
    max_stretch: float = 2.0,
    trim_start_s: float = 0.0,
) -> str:
    """Fill/trim a short generated clip to EXACTLY ``target_s`` seconds.

    WHY THIS EXISTS (memory obs #721, the pipeline's highest functional risk):
    WAN i2v clamps every clip to ~0.7-2.0s regardless of the requested duration,
    and the MLT composer does NOT auto-stretch a source to fill a longer timeline
    slot — it leaves the remainder blank, so audio drifts over black. So before
    assembly each clip must be made exactly as long as its cut interval.

    METHODS (per-video ``settings_json.fill_method``):
    - ``forward`` (default): forward motion only — NO reverse. Slow the clip
      to cover the slot, capped at ``max_stretch`` so it never freezes;
      if the slot is still longer (rare — the planner sizes cuts to ≤
      max_clip_s×max_stretch, see compute_cut_plan), hold the last frame
      (``tpad``) for the remainder. Directional motion (walking crows) stays
      forward — this is the moonwalk fix. When the clip's frame rate has a
      clean relation to ``fps`` at about that speed (even_cadence), its frames
      are played by index, one per output frame; otherwise it is slowed by
      timestamp (``setpts``) and the encoder drops or doubles frames to fit.
    - ``boomerang``: the legacy forward+reverse concat (seamless, no loop-jump,
      but motion reverses halfway — the moonwalk). Kept as an opt-in because it
      reads fine for abstract/ambient clips.
    - ``loop``: forward repeat via input ``-stream_loop`` (continuous, clean
      timestamps; a visible jump at each loop seam but motion never reverses).

    A ``-t target_s`` hard-trims so the output is EXACT for any case — the
    assembler contract (music_video_tasks: source_out == cut_len) depends on it.
    ``trim_start_s`` drops that much of the source's start first (a singing
    clip's pre-roll), so frame 0 of the output is the cut's first frame.
    Pure ffmpeg — zero GPU; the caller runs it OUTSIDE the GPU gate.
    """
    src_len = probe_duration(src_clip) or 5.0
    if trim_start_s > 0:
        src_len = max(src_len - trim_start_s, 0.1)
        input_opts_trim = ["-ss", f"{trim_start_s:.4f}"]
    else:
        input_opts_trim = []
    cover = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"
    input_opts: list[str] = []

    if method == "boomerang":
        # Legacy: forward + reverse. Seamless but reverses motion (the moonwalk).
        boomerang_len = 2 * src_len
        k = (target_s / boomerang_len) if target_s > boomerang_len else 1.0
        graph = (
            f"[0:v]reverse[r];[0:v][r]concat=n=2:v=1[bm];"
            f"[bm]{cover},setpts={k:.4f}*PTS,format=yuv420p[v]"
        )
    elif method == "loop":
        # Forward-only repeat. -stream_loop loops the demuxer with continuous,
        # monotonic timestamps (no filtergraph PTS games); -t trims to exact.
        input_opts = ["-stream_loop", "-1"]
        graph = f"[0:v]{cover},format=yuv420p[v]"
    else:  # "forward" (default) — forward motion only, never reversed
        needed = (target_s / src_len) if src_len > 0 else 1.0
        # k<1 → slot shorter than clip (play forward at normal speed, trim);
        # 1≤k≤max_stretch → slow forward to fill exactly; k capped at max_stretch.
        k = min(max(needed, 1.0), max_stretch)
        clean = even_cadence(probe_frame_rate(src_clip), fps, src_len, target_s, max_stretch)
        if clean:
            # Frames by index, not by timestamp: a seek that lands between two
            # frames cannot tip the choice of which ones are kept.
            keep_every, repeat = clean
            pick = f"select='not(mod(n\\,{keep_every}))'," if keep_every > 1 else ""
            graph = f"[0:v]{pick}{cover},settb=1/{fps},setpts=N*{repeat},fps={fps},format=yuv420p"
            # Hold the last frame over whatever the clip leaves of the slot.
            graph += f",tpad=stop_mode=clone:stop_duration={target_s:.4f}"
        else:
            graph = f"[0:v]{cover},setpts={k:.4f}*PTS,format=yuv420p"
            if needed > max_stretch + 1e-6:
                # Slot longer than the max-stretched clip → hold the last frame for the
                # remainder (forward freeze, never a reverse). -t trims the held tail.
                graph += f",tpad=stop_mode=clone:stop_duration={target_s:.4f}"
        graph += "[v]"

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", *input_opts, *input_opts_trim, "-i", src_clip,
        "-filter_complex", graph, "-map", "[v]",
        "-t", f"{target_s:.4f}", "-r", str(fps), "-an",
        "-c:v", "libx264", "-crf", str(FILL_CRF), "-pix_fmt", "yuv420p", "-preset", "fast", output_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"fill_clip_to_duration failed: {result.stderr[-500:]}")
    return output_path


# --- Editing / versions helpers (pure) ---------------------------------------

# Settings that change what a clip looks like. A rendered clip whose inputs hash
# differently from its recorded input_hash is stale and is rendered again; every
# other clip is kept (revise / restore re-render only what changed).
CLIP_RENDER_SETTING_KEYS = (
    "i2v_model", "i2v_engine", "keyframe_model", "keyframe_steps", "keyframe_lora_strength",
    "i2v_width", "i2v_height", "i2v_steps", "still_width", "still_height",
    "fill_method", "max_stretch", "interpolation_multiplier", "fps", "width", "height",
    "use_lora_consistency", "subject_ids", "loras", "lora_paths", "high_consistency",
    "flux_unet", "flux_t5", "flux_clip", "flux_vae", "prompt_style",
)

# Run-time bookkeeping that never travels into a copy or a saved version.
TRANSIENT_SETTING_KEYS = (
    "stage_timings", "progress", "storyboard_generating", "storyboard_error",
    "storyboard_progress", "storyboard_generating_since", "storyboard_started_at",
    "storyboard_run", "previous_clips",
)

MAX_REVISIONS_PER_VIDEO = 50


def _file_signature(path) -> list | None:
    """[size, mtime_ns] of a file, or None when there is none. Survives a copy
    that keeps the timestamp (shutil.copy2, a hard link), so a duplicated
    video's storyboards still match the clips rendered from them."""
    import os as _os
    if not path:
        return None
    try:
        st = _os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def clip_input_hash(clip: dict, settings: dict | None, fallback_prompt: str | None = None) -> str:
    """Stable digest of everything that decides a clip's pixels.

    ``fallback_prompt`` is the video's style prompt, which a cut with no prompt
    of its own renders from. The storyboard counts by its file, so regenerating
    it in place makes the clip animated from the old one stale."""
    import hashlib
    import json as _json
    s = settings or {}
    payload = {
        "prompt": (clip.get("prompt") or fallback_prompt or "").strip(),
        "start": round(float(clip.get("start") or 0.0), 3),
        "end": round(float(clip.get("end") or 0.0), 3),
        "seed": clip.get("seed"),
        "storyboard": _file_signature(clip.get("storyboard_path")),
        "storyboard_variation": clip.get("storyboard_variation"),
        "duration": clip.get("duration_seconds"),
        # A held cut rendered again is a new take with its own file, so a saved
        # version keeps the take it was saved with.
        "rerenders": int(clip.get("rerenders") or 0),
        "settings": {k: s.get(k) for k in CLIP_RENDER_SETTING_KEYS},
    }
    # Only when set, so clips rendered before render speeds keep their digest.
    if s.get("render_speed"):
        payload["render_speed"] = s.get("render_speed")
    # Only when set, so clips rendered before per-cut cast keep their digest.
    if "subject_ids" in clip:
        payload["subject_ids"] = clip.get("subject_ids")
    # Only when the video stars a photo, so every other clip keeps its digest.
    if s.get("source_photos"):
        from backend.services.music_video_photos import photo_signature
        payload["photos"] = photo_signature(s)
        if clip.get("photo_as_is"):
            payload["photo_as_is"] = True
    # A singing cut also renders from the vocal stem and the singer settings.
    # Only for those, so every other clip keeps the digest it had before.
    if clip.get("kind") == "performance":
        from backend.services.music_video_performance import PERFORMANCE_DEFAULTS, PERFORMANCE_RENDER_KEYS
        payload["kind"] = "performance"
        payload["stem"] = (s.get("vocal_stem") or {}).get("song_signature")
        payload["perf"] = {k: s.get(k, PERFORMANCE_DEFAULTS[k]) for k in PERFORMANCE_RENDER_KEYS}
        if s.get("singer_pronoun"):
            payload["singer_pronoun"] = s.get("singer_pronoun")
        if s.get("performance_long_takes"):
            payload["long_takes"] = True
        # Pasted lyrics re-time the sung words the singer prompt quotes. Only
        # for a clip rendered since its words were recorded (``sung_text``),
        # so clips rendered before that keep their digest.
        if "sung_text" in clip:
            payload["words"] = sung_text_for(clip, s)
    # Only when image LoRAs are picked for this cut's keyframe, so every other
    # clip keeps its digest.
    image_loras = clip.get("image_loras") if isinstance(clip.get("image_loras"), list) else s.get("image_loras")
    if image_loras:
        payload["image_loras"] = [[row.get("id"), row.get("strength")] for row in image_loras if isinstance(row, dict)]
    # Only when a LoRA or text encoder reaches this cut's model, so every other
    # clip keeps its digest and a singer-only LoRA leaves the visual cuts alone.
    video_choice = clip_video_choice(clip, s)
    if video_choice:
        payload["video_choice"] = video_choice
    raw = _json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def clip_video_choice(clip: dict, settings: dict | None) -> dict:
    """The LoRAs and text encoder a cut renders with (video_adapter_choices),
    for the model that cut uses: the singer model for a singing cut, the
    video's clip model otherwise. A cut's own ``video_adapters`` replaces the
    video's LoRA list. A video whose settings name no clip model counts every
    pick."""
    from backend.services import video_adapter_choices as choices
    s = settings or {}
    override = clip.get(choices.ADAPTERS_KEY)
    if not (s.get(choices.ADAPTERS_KEY) or s.get(choices.ENCODER_KEY) or override):
        return {}
    if clip.get("kind") == "performance":
        from backend.services.music_video_performance import PERFORMANCE_MODEL
        model = s.get("performance_model") or PERFORMANCE_MODEL
    else:
        model = s.get("i2v_model")
    if not model:
        picked = {k: s[k] for k in (choices.ADAPTERS_KEY, choices.ENCODER_KEY) if s.get(k)}
        if override is not None:
            picked[choices.ADAPTERS_KEY] = override
        return {k: v for k, v in picked.items() if v}
    return choices.effective(s, model, override)


def clip_is_stale(clip: dict, settings: dict | None, fallback_prompt: str | None = None) -> bool:
    """A done clip rendered from different inputs than it has now. Clips from
    before input hashing (no input_hash) are never called stale."""
    recorded = clip.get("input_hash")
    if not recorded:
        return False
    return recorded != clip_input_hash(clip, settings, fallback_prompt)


def clip_needs_render(clip: dict, settings: dict | None, fallback_prompt: str | None = None, exists=None) -> bool:
    """Whether the clip generator would render this cut: not done, its file is
    gone, or its inputs changed since it was rendered. Cancelled cuts never are."""
    import os as _os
    if clip.get("status") == "cancelled":
        return False
    exists = exists or _os.path.exists
    on_disk = bool(clip.get("clip_path")) and exists(clip["clip_path"])
    return not (clip.get("status") == "done" and on_disk) or clip_is_stale(clip, settings, fallback_prompt)


def sung_text_for(clip: dict, settings: dict | None) -> str:
    """The heard words inside a cut, as the singer prompt quotes them; "" when
    the song's words were not heard."""
    words = ((settings or {}).get("sung_words") or {}).get("words")
    if not words:
        return ""
    from backend.services.music_video_lyrics import words_between
    return words_between(words, float(clip.get("start") or 0.0), float(clip.get("end") or 0.0))


def clip_file_name(idx: int, render_hash: str) -> str:
    """One file per cut and set of inputs. A new render never overwrites the
    footage a saved version (or a copy of the video) still points at."""
    return f"clip_{idx}_{render_hash}.mp4"


def prune_unused_clip_files(clip_dir, idx: int, keep_paths) -> list[str]:
    """Delete this cut's earlier renders that no clip list still points at.

    Only files this module names (``clip_<idx>_<16 hex>.mp4``) in the video's
    own clip folder are considered, so a hand-placed file or a pre-hash
    ``clip_<idx>.mp4`` is never touched. ``keep_paths``: every clip_path in the
    current clips and in every saved version. Returns the paths removed."""
    import os as _os
    import re as _re
    from pathlib import Path as _Path
    pattern = _re.compile(rf"^clip_{int(idx)}_[0-9a-f]{{16}}\.mp4$")
    keep = {_os.path.realpath(str(p)) for p in keep_paths if p}
    removed = []
    try:
        entries = list(_Path(clip_dir).iterdir())
    except OSError:
        return removed
    for f in entries:
        if not pattern.match(f.name) or _os.path.realpath(str(f)) in keep:
            continue
        try:
            f.unlink()
            removed.append(str(f))
        except OSError:
            pass
    return removed


# --- Storyboard runs -----------------------------------------------------------
# While storyboard pictures are drawn, settings_json["storyboard_run"] names the
# run: ``{"id", "job", "cut"}``. ``job`` is its progress footer entry, which is
# what a cancel stops (footer_jobs.request_stop); ``cut`` is set when one picture
# is redrawn instead of the batch. A run whose id is no longer there was
# cancelled or replaced: it draws nothing more and keeps nothing it had not saved.

# A run with no sign of life for this long was left behind by a dead worker.
STORYBOARD_FLAG_TTL_S = 1800


def storyboards_rendering(settings: dict | None) -> bool:
    """Whether storyboard pictures of this video are being drawn, or wait to be."""
    s = settings or {}
    if not (s.get("storyboard_generating") or s.get("storyboard_run")):
        return False
    seen = max(float(s.get("storyboard_started_at") or 0),
               float((s.get("storyboard_progress") or {}).get("at") or 0))
    return seen > 0 and (time.time() - seen) < STORYBOARD_FLAG_TTL_S


def start_storyboard_run(settings: dict, cut: int | None = None) -> str:
    """Record a new run in ``settings`` and return its id."""
    run_id = uuid.uuid4().hex
    settings["storyboard_run"] = {"id": run_id, "job": None, "cut": cut}
    settings["storyboard_started_at"] = time.time()
    settings["storyboard_generating"] = cut is None
    settings.pop("storyboard_error", None)
    if cut is None:
        settings.pop("storyboard_progress", None)
    return run_id


def end_storyboard_run(settings: dict, *, error: str | None = None, stopped: bool = False) -> None:
    """Close the run recorded in ``settings``. ``stopped``: a person ended it."""
    run = settings.pop("storyboard_run", None) or {}
    settings["storyboard_generating"] = False
    if error:
        settings["storyboard_error"] = error
    else:
        settings.pop("storyboard_error", None)
    if stopped and run.get("cut") is None and settings.get("storyboard_progress"):
        progress = {k: v for k, v in settings["storyboard_progress"].items() if k != "waiting"}
        settings["storyboard_progress"] = {**progress, "stopped": True}


def storyboard_file_name(idx: int, in_use) -> str:
    """The file a new storyboard picture of cut ``idx`` is kept in: the first of
    storyboard_3.png, storyboard_3_v2.png, ... that nothing in ``in_use`` (what
    the saved versions and the other cuts show) names."""
    import os as _os
    taken = {_os.path.basename(str(p)) for p in in_use if p}
    name, n = f"storyboard_{int(idx)}.png", 1
    while name in taken:
        n += 1
        name = f"storyboard_{int(idx)}_v{n}.png"
    return name


def clean_settings(settings: dict | None) -> dict:
    return {k: v for k, v in (settings or {}).items() if k not in TRANSIENT_SETTING_KEYS}


EXPLICIT_LORA_KEYS = ("loras", "lora_paths")


def explicit_lora_problem(settings: dict | None) -> str | None:
    """Why a video's explicit ``loras`` / ``lora_paths`` cannot be used, in a
    sentence for the person, or None. Each entry must be a bare LoRA name or a
    file inside Guaardvark's model and Cast Library folders (lora_library_paths);
    Cast members chosen by ``subject_ids`` are resolved from the library already."""
    from backend.services.lora_library_paths import lora_path_problem

    for key in EXPLICIT_LORA_KEYS:
        value = (settings or {}).get(key)
        if value in (None, "", [], ()):
            continue
        if not isinstance(value, (list, tuple)):
            return f"Settings '{key}' must be a list of LoRA files."
        for p in value:
            if not isinstance(p, str):
                return f"Settings '{key}' must be a list of LoRA files."
            problem = lora_path_problem(p.strip()) if p.strip() else None
            if problem:
                return problem
    return None


def snapshot_of(mv) -> dict:
    """Everything needed to bring a music video's creative state back."""
    import copy
    return {
        "name": mv.name,
        "style_prompt": mv.style_prompt,
        "project_id": mv.project_id,
        "cut_plan": copy.deepcopy(mv.cut_plan or []),
        "clips": copy.deepcopy(mv.clips or []),
        "settings": clean_settings(mv.settings_json),
        "output_document_id": mv.output_document_id,
        "stage": mv.current_stage,
        "song_document_id": mv.song_document_id,
        "song_path": mv.song_path,
    }


def restored_clips(clips: list | None, exists=None) -> list:
    """Clips from a snapshot, with any whose file is gone set back to pending."""
    import copy
    import os as _os
    exists = exists or _os.path.exists
    out = copy.deepcopy(clips or [])
    for c in out:
        if c.get("status") == "cancelled":
            c["status"] = "pending"
        if c.get("status") == "done" and not (c.get("clip_path") and exists(c["clip_path"])):
            c.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
        if c.get("status") == "failed":
            c["status"] = "pending"
        c.pop("deferred_since", None)
    return out


# --- Changing what a made video is built from ----------------------------------
# The song, the cast, the photos and the LoRAs of a video that already has a
# plan. Each change makes only some pictures and clips out of date; the
# functions here work out which, for the page to show first and for the change
# itself (music_video_api.change_details).

# Clips of the plan a new song replaces, waiting for its analysis to say which
# cuts came out the same (carry_over_clips).
PREVIOUS_CLIPS_KEY = "previous_clips"
# What the song's analysis found; none of it holds for another song.
SONG_READING_KEYS = ("song_analysis", "vocal_stem", "vocal_spans", "sung_words", "director_diagnostics",
                     "continuity")


def picture_inputs(clip: dict, settings: dict | None) -> list:
    """What a cut's storyboard picture is drawn from besides its prompt: the
    video's photos, else its cast and image LoRAs. A cut with its own cast or
    LoRA list does not follow the video's. The keyframe model is not counted:
    it follows the cast, and a cut that shows none keeps a picture that is
    still right."""
    from backend.services.music_video_photos import photo_signature
    s = settings or {}
    photos = photo_signature(s)
    if photos:
        return ["photos", photos, s.get("photo_person") or ""]
    ids = clip["subject_ids"] if isinstance(clip.get("subject_ids"), list) else s.get("subject_ids") or []
    explicit = [p for key in EXPLICIT_LORA_KEYS for p in (s.get(key) or [])]
    cast = [list(ids), explicit] if s.get("use_lora_consistency") and (ids or explicit) else []
    loras = clip["image_loras"] if isinstance(clip.get("image_loras"), list) else s.get("image_loras") or []
    return ["drawn", cast, [[r.get("id"), r.get("strength")] for r in loras if isinstance(r, dict)]]


def changed_clips(clips: list | None, before: dict | None, after: dict | None, style: str | None = None,
                  *, without_own_loras=(), exists=None) -> tuple[list, dict]:
    """The clips once a video's settings go from ``before`` to ``after``, and
    what that makes out of date: ``({"redraw", "keep_pictures", "rerender",
    "keep_clips"}`` as lists of cut indices).

    A cut whose picture is drawn from something that changed loses it, and its
    clip renders again. A finished cut the change does not reach is marked as
    made from the new settings, so it is kept although its digest names them.
    The cuts in ``without_own_loras`` lose their own image LoRAs."""
    import copy
    out, effects = [], {"redraw": [], "keep_pictures": [], "rerender": [], "keep_clips": []}
    for old in clips or []:
        clip = copy.deepcopy(old)
        idx = clip.get("index")
        if idx in without_own_loras:
            clip.pop("image_loras", None)
        redraw = picture_inputs(old, before) != picture_inputs(clip, after)
        rerender = (redraw or clip_video_choice(old, before) != clip_video_choice(old, after)
                    or (old.get("kind") == PERFORMANCE_KIND
                        and (before or {}).get("singer_pronoun") != (after or {}).get("singer_pronoun")))
        finished = old.get("status") == "done" and not clip_needs_render(old, before, style, exists=exists)
        if old.get("storyboard_path"):
            effects["redraw" if redraw else "keep_pictures"].append(idx)
            if redraw:
                clip["storyboard_path"] = None
                clip.pop("storyboard_variation", None)
        if finished:
            effects["rerender" if rerender else "keep_clips"].append(idx)
            if not rerender and old.get("input_hash"):
                clip["input_hash"] = clip_input_hash(clip, after, style)
        if rerender and old.get("status") == "done" and not old.get("input_hash"):
            # From before input hashing: nothing else would call it out of date.
            clip.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
        out.append(clip)
    return out, effects


def carry_over_clips(new: list | None, previous: list | None) -> list:
    """The clips of a plan made for a new song, with the pictures, clips and
    per-cut choices of ``previous`` on every cut that came out the same: same
    start, prompt and kind. Their digests then decide what renders again, so a
    singing cut follows the new voice and a longer last cut its new length."""
    import copy
    before = {c.get("index"): c for c in previous or [] if isinstance(c, dict)}
    out = []
    for clip in new or []:
        old = before.get(clip.get("index"))
        same = (old is not None
                and abs(float(old.get("start") or 0.0) - float(clip.get("start") or 0.0)) <= 0.05
                and (old.get("prompt") or "").strip() == (clip.get("prompt") or "").strip()
                and (old.get("kind") or "visual") == (clip.get("kind") or "visual"))
        if not same:
            out.append(clip)
            continue
        kept = {**copy.deepcopy(old), "start": clip.get("start"), "end": clip.get("end")}
        if "vocal_coverage" in clip:
            kept["vocal_coverage"] = clip["vocal_coverage"]
        if kept.get("kind") == PERFORMANCE_KIND and not kept.get("input_hash"):
            kept.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
        out.append(kept)
    return restored_clips(out)


def cast_director_note(settings: dict | None) -> str | None:
    """What the Director is told when a trained character is cast: its look
    comes from the LoRA and the bible, and a prompt that describes it again
    changes hair and face from cut to cut."""
    s = settings or {}
    if not (s.get("use_lora_consistency") and (s.get("subject_ids") or s.get("loras") or s.get("lora_paths"))):
        return None
    return ("A trained character is locked into every shot by a separate identity "
            "system. Do NOT describe the main character's face, hair, skin, eyes, or "
            "build — only their pose, action, wardrobe, framing, camera, lighting, and "
            "setting. Refer to them only as 'the figure' or 'she/he' if needed.")


def settings_for_new_song(mv, *, keep_shots: bool) -> dict:
    """``mv``'s settings for reading another song. ``keep_shots`` lays the
    video's shots over the new song the way a template's are (template_plan:
    the same cuts when the song is the same length and its beats fall where
    the cuts do); without it the Director writes new ones."""
    import copy
    settings = clean_settings(mv.settings_json)
    if keep_shots and mv.cut_plan:
        fields = template_of(mv)
        settings[PENDING_TEMPLATE_KEY] = {"cuts": fields["cuts"], "continuity": fields.get("continuity"),
                                          "style_prompt": fields["style_prompt"]}
        settings[PREVIOUS_CLIPS_KEY] = copy.deepcopy(mv.clips or [])
    else:
        settings.pop(PENDING_TEMPLATE_KEY, None)
        if not settings.get("user_treatment"):
            # The Director's own story, written for the song that is gone.
            settings.pop("director_treatment", None)
            settings.pop("director_storyline", None)
    for key in SONG_READING_KEYS:
        settings.pop(key, None)
    return settings


# --- Templates (pure) ---------------------------------------------------------

# The settings a template carries: creative and render choices that mean the
# same on any install. Cast members, LoRAs, photos, the song's analysis and
# lyrics, and every file or row reference stay with the machine that made them.
TEMPLATE_SETTING_KEYS = (
    "i2v_model", "i2v_engine", "i2v_steps", "i2v_width", "i2v_height",
    "keyframe_model", "keyframe_steps", "still_width", "still_height",
    "fill_method", "max_stretch", "interpolation_multiplier", "fps", "width", "height",
    "prompt_style", "planning_mode", "director_enabled", "director_guidance",
    "user_treatment", "director_treatment", "render_speed",
    "performance_enabled", "performance_share", "performance_long_takes", "performance_model",
    "performance_steps", "performance_width", "performance_height", "singer_pronoun", "lip_sync_check",
)
# Where a template's cuts, continuity sheet and style line wait on a new video until its
# song has been read: ``{"cuts": [...], "continuity": {...} | None, "style_prompt": str}``.
PENDING_TEMPLATE_KEY = "pending_template"
# The template's own song: this close in length, and every cut of the template
# falling on one of its beats within TEMPLATE_BEAT_TOLERANCE_S.
TEMPLATE_SAME_SONG_S = 0.5
TEMPLATE_BEAT_TOLERANCE_S = 0.12
_TEMPLATE_NUMBER_SETTINGS = (
    "i2v_steps", "i2v_width", "i2v_height", "keyframe_steps", "still_width", "still_height", "max_stretch",
    "interpolation_multiplier", "fps", "width", "height", "performance_steps", "performance_width",
    "performance_height",
)
_TEMPLATE_SWITCH_SETTINGS = ("director_enabled", "performance_enabled", "performance_long_takes", "lip_sync_check")


def template_settings(settings: dict | None) -> dict:
    """The part of a video's settings a template may carry."""
    s = settings or {}
    return {k: s[k] for k in TEMPLATE_SETTING_KEYS if s.get(k) not in (None, "")}


def template_settings_problem(settings: dict | None) -> str | None:
    """Why a template's settings cannot be used, in a sentence, or None: a
    number, a switch or a text setting that holds something else."""
    wrong = []
    for key, value in template_settings(settings).items():
        if key in _TEMPLATE_NUMBER_SETTINGS:
            ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            want = "a number above zero"
        elif key in _TEMPLATE_SWITCH_SETTINGS:
            ok, want = isinstance(value, bool), "true or false"
        else:
            ok, want = isinstance(value, str), "text"
        if not ok:
            wrong.append(f"settings.{key} should be {want}")
    return ("This Music Video template cannot be used: " + "; ".join(wrong[:6]) + ".") if wrong else None


def template_of(mv) -> dict:
    """A music video's reusable content, as the fields of a template file:
    name, look, settings, and each cut's timing, section, prompt and flags.
    The song itself, the cast and every rendered file are left out."""
    from backend.services.music_video_director import clean_continuity_sheet
    settings = mv.settings_json or {}
    clips = {c.get("index"): c for c in (mv.clips or []) if isinstance(c, dict)}
    cuts = []
    for i, cut in enumerate(mv.cut_plan or []):
        clip = clips.get(cut.get("index", i), {})
        row = {
            "start_s": float(cut.get("start_s") or 0.0), "end_s": float(cut.get("end_s") or 0.0),
            "section_label": str(cut.get("section_label") or ""),
            "prompt": str(clip.get("prompt") or ""),
            "sings": clip.get("kind") == PERFORMANCE_KIND,
            "locked": bool(clip.get("locked")),
        }
        if isinstance(cut.get("energy"), (int, float)):
            row["energy"] = float(cut["energy"])
        for key in ("subject", "location", "face"):
            if clip.get(key) or clip.get(key) is False:
                row[key] = clip[key]
        cuts.append(row)
    fields = {"name": mv.name, "style_prompt": mv.style_prompt or "", "settings": template_settings(settings),
              "cuts": cuts}
    analysis = settings.get("song_analysis") or {}
    if cuts:
        fields["song"] = {"duration_s": float(analysis.get("duration_seconds") or cuts[-1]["end_s"]),
                          "tempo_bpm": analysis.get("tempo_bpm")}
    sheet = clean_continuity_sheet(settings.get("continuity"))
    if sheet:
        fields["continuity"] = sheet
    return fields


def template_plan(template_cuts: list | None, duration: float, beat_times: list | None = None) -> list[dict] | None:
    """The template's own cut plan for a song of ``duration`` seconds whose
    beats are at ``beat_times``, or None when the song is another one: a
    different length, cuts that do not run end to end over it, or a cut that
    falls on none of its beats."""
    cuts = [c for c in (template_cuts or []) if isinstance(c, dict)]
    if not cuts or abs(float(cuts[-1].get("end_s") or 0.0) - float(duration)) > TEMPLATE_SAME_SONG_S:
        return None
    beats = sorted(float(b) for b in (beat_times or []))
    plan, at = [], 0.0
    for i, c in enumerate(cuts):
        start, end = float(c.get("start_s") or 0.0), float(c.get("end_s") or 0.0)
        if abs(start - at) > 0.05 or end - start < MIN_CLIP_S:
            return None
        if i and (not beats or min(abs(start - b) for b in beats) > TEMPLATE_BEAT_TOLERANCE_S):
            return None
        plan.append({"index": i, "start_s": at, "end_s": end, "energy": float(c.get("energy") or 0.5),
                     "section_label": str(c.get("section_label") or "")})
        at = end
    plan[-1]["end_s"] = float(duration)
    return plan


def template_prompts_in_style(prompts: list[str], template_style: str | None, style: str | None) -> list[str]:
    """A template's prompts in the look the new video was given: a prompt that
    ends with the template's own style line ends with the video's instead.
    Unchanged when the two looks are the same or the template names none."""
    old, new = (template_style or "").strip(), (style or "").strip()
    if not old or not new or old == new:
        return prompts
    out = []
    for prompt in prompts:
        text = (prompt or "").rstrip()
        if text.endswith(old):
            head = text[: -len(old)].rstrip(", ")
            text = f"{head}, {new}" if head else new
        out.append(text if text != (prompt or "").rstrip() else prompt)
    return out


def template_is_one_to_one(plan: list[dict], template_cuts: list | None) -> bool:
    """Whether ``plan`` has the template's own cuts, cut for cut."""
    whole = [c for c in (template_cuts or []) if isinstance(c, dict)]
    return len(whole) == len(plan) and all(
        abs(float(t.get("start_s") or 0.0) - float(p.get("start_s") or 0.0)) <= 0.05 for t, p in zip(whole, plan))


def map_template_cuts(plan: list[dict], template_cuts: list | None) -> list[dict | None]:
    """The template cut each cut of ``plan`` takes its prompt from.

    A plan with the template's own timing maps one to one. For another song,
    a cut takes a template cut of its section (same label, else the same kind
    of section: "verse" takes from "verse 1" and "verse 2"; and singing for
    singing where the template has one), and the cuts of a section walk the
    template's in order, spread over them when the counts differ. A section
    the template does not have draws from the whole template the same way."""
    cuts = [c for c in (template_cuts or []) if isinstance(c, dict) and str(c.get("prompt") or "").strip()]
    if not cuts:
        return [None] * len(plan)
    if template_is_one_to_one(plan, template_cuts):
        whole = [c for c in (template_cuts or []) if isinstance(c, dict)]
        return [t if str(t.get("prompt") or "").strip() else None for t in whole]

    def sings(cut: dict) -> bool:
        return bool(cut.get("sings")) or cut.get("kind") == PERFORMANCE_KIND

    def kind_of(label: str) -> str:
        # "verse 2" and "verse" are the same kind of section.
        return re.sub(r"\s*\d+$", "", label).strip().lower()

    def pool_for(cut: dict) -> tuple[tuple, list]:
        label = str(cut.get("section_label") or "")
        same = [t for t in cuts if str(t.get("section_label") or "") == label]
        where = label
        if not same and kind_of(label):
            same = [t for t in cuts if kind_of(str(t.get("section_label") or "")) == kind_of(label)]
            where = ("kind", kind_of(label))
        base = same or cuts
        matched = [t for t in base if sings(t) == sings(cut)]
        return (where if same else None, sings(cut) if matched else None), matched or base

    groups: dict[tuple, list[int]] = {}
    pools: dict[tuple, list] = {}
    for i, cut in enumerate(plan):
        key, pool = pool_for(cut)
        groups.setdefault(key, []).append(i)
        pools[key] = pool
    out: list[dict | None] = [None] * len(plan)
    for key, members in groups.items():
        pool = pools[key]
        for rank, i in enumerate(members):
            out[i] = pool[min(len(pool) - 1, rank * len(pool) // len(members))]
    return out


def attach_outputs_to_project(mv, doc_ids) -> list[int]:
    """File a music video's output Documents under its Project.

    Remembers the ids in settings_json["project_document_ids"] so a project delete
    can detach them first: Project.documents is delete-orphan, and a finished
    video must not vanish with the project it was filed under. Returns the ids
    attached. The song is never moved (it may be shared by other videos).
    """
    ids = [int(i) for i in doc_ids if isinstance(i, int) or (isinstance(i, str) and i.isdigit())]
    if not ids:
        return []
    s = dict(mv.settings_json or {})
    known = [i for i in (s.get("project_document_ids") or []) if isinstance(i, int)]
    s["project_document_ids"] = sorted(set(known) | set(ids))
    mv.settings_json = s
    from backend.models import Document
    for doc in Document.query.filter(Document.id.in_(ids)).all():
        doc.project_id = mv.project_id
        mark_video_output(doc, "music_video", mv.id)
    return ids


VIDEO_OUTPUT_MARK = "video_output"


def mark_video_output(doc, kind: str, row_id: int) -> None:
    """Record on the Document itself that it is a rendered video's output, so a
    project delete keeps it even after the video's own row is gone."""
    import json as _json
    try:
        meta = _json.loads(doc.file_metadata) if doc.file_metadata else {}
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    meta[VIDEO_OUTPUT_MARK] = {"kind": kind, "id": int(row_id)}
    doc.file_metadata = _json.dumps(meta)


def is_marked_video_output(doc) -> bool:
    import json as _json
    try:
        meta = _json.loads(doc.file_metadata) if doc.file_metadata else {}
    except (TypeError, ValueError):
        return False
    return isinstance(meta, dict) and isinstance(meta.get(VIDEO_OUTPUT_MARK), dict)


class MusicVideoService(PipelineService):
    """Coordinates state transitions on MusicVideo rows.

    Takes a SQLAlchemy session (Flask-SQLAlchemy's ``db.session`` works).
    Optionally wire a ``gate`` (JobOperationGate) for GPU exclusivity. The
    lifecycle plumbing lives in ``PipelineService``; this class adds the
    music-video ``create()`` and the song-shaped cut/clip helpers above.
    """

    model_cls = MusicVideo
    valid_transitions = VALID_TRANSITIONS
    stage_to_agent = STAGE_TO_AGENT
    task_namespace = "music_video"
    stage_context = "music-video"
    record_stage_timings = True

    # --- Lifecycle ---------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        song_document_id: int | None,
        song_path: str | None,
        style_prompt: str,
        project_id: int | None,
        settings: dict | None = None,
        check_keyframe_model: bool = True,
    ) -> MusicVideo:
        settings = dict(settings or {})
        lora_problem = explicit_lora_problem(settings)
        if lora_problem:
            raise ValueError(lora_problem)
        if not settings.get("keyframe_model"):
            settings["keyframe_model"] = default_keyframe_model()
        # Every way a video is made (the page, chat and MCP tools) comes
        # through here, so none starts on a keyframe model that is not installed.
        keyframe_problem = keyframe_install_problem(settings) if check_keyframe_model else None
        if keyframe_problem:
            raise ValueError(keyframe_problem["error"])
        from backend.services.music_video_performance import NEW_VIDEO_RENDER_SPEED
        settings.setdefault("render_speed", NEW_VIDEO_RENDER_SPEED)
        mv = MusicVideo(
            name=name,
            song_document_id=song_document_id,
            song_path=song_path,
            style_prompt=style_prompt,
            project_id=project_id,
            status="draft",
            current_stage="draft",
            settings_json=settings or {},
        )
        self.s.add(mv)
        self.s.commit()
        return mv

    # State-machine plumbing (advance_if_predecessor / fail_stage /
    # find_non_terminal / dispatch_agent / resume_all / gpu_stage) is inherited
    # from PipelineService, driven by the class attributes set above.
    # dispatch_agent runs the stage prep for stage_context + current_stage when
    # GUAARDVARK_PIPELINE_STAGE_PREP is on (e.g. ollama for analyzing, comfyui
    # for generating).

    # --- Cancel --------------------------------------------------------------

    CANCELLABLE_STAGES = ("analyzing", "awaiting_approval", "generating", "assembling")

    def cancel(self, mv_id: int, only: str | None = None) -> str | None:
        """Stop what this video is doing; the one cancel behind the page, the
        Activity page, chat and the CLI.

        Storyboard pictures being drawn are what is stopped while there are
        any: the one in progress and those waiting end, the finished ones stay
        on their cuts and the video stays at the approval gate. Otherwise the
        video itself is cancelled. Returns "storyboards", "video", or None
        when there is nothing to cancel at its stage. ``only="storyboards"``
        never cancels the video, so a stop that arrives after the last picture
        was drawn is harmless.
        """
        import copy

        mv = self.s.get(self.model_cls, mv_id)
        if mv is None:
            return None
        self.s.refresh(mv, with_for_update=True)
        if mv.current_stage not in self.CANCELLABLE_STAGES:
            self.s.rollback()
            return None

        settings = dict(mv.settings_json or {})
        if mv.current_stage == "awaiting_approval" and (
                settings.get("storyboard_run") or settings.get("storyboard_generating")):
            job = (settings.get("storyboard_run") or {}).get("job")
            end_storyboard_run(settings, stopped=True)
            mv.settings_json = settings
            self.s.commit()
            if job:
                from backend.services import footer_jobs
                footer_jobs.request_stop(job)
            log.info("music_video %s: storyboards stopped", mv_id)
            return "storyboards"
        if only == "storyboards":
            self.s.rollback()
            return None

        stage = mv.current_stage
        # The stage moves with the status: the page and resume_all read the stage.
        mv.status = "cancelled"
        mv.current_stage = "cancelled"
        clips = copy.deepcopy(mv.clips or [])
        for c in clips:
            if c.get("status") == "pending":
                c["status"] = "cancelled"
        mv.clips = clips
        self.s.commit()
        if stage == "generating":
            try:
                from backend.services.comfyui_prompt_owner import job_owner
                from backend.services.video_generation_router import get_video_router
                acked = get_video_router().interrupt(owner=job_owner("music_video", mv_id))
                log.info("music_video %s cancel: ComfyUI interrupt sent (ack=%s)", mv_id, acked)
            except Exception:  # noqa: BLE001 - the row already says cancelled
                log.warning("music_video %s cancel: ComfyUI interrupt failed", mv_id, exc_info=True)
        log.info("music_video %s cancelled at stage %s", mv_id, stage)
        return "video"

    # --- Plan / Director helpers (pre-approval editing & re-planning) --------

    def update_clip_prompts(self, mv_id: int, prompt_updates: dict[int, str]) -> MusicVideo | None:
        """Update per-cut prompts on the clips list (used for operator edits before approval).

        prompt_updates: {index: "new prompt text", ...}
        Only mutates while the video is at 'awaiting_approval' (safe window).
        Returns the refreshed MusicVideo or None if not found / not editable.
        """
        mv = self.s.get(self.model_cls, mv_id)
        if not mv or mv.current_stage != "awaiting_approval":
            return None
        if not prompt_updates:
            return mv

        import copy
        clips = copy.deepcopy(mv.clips or [])
        changed = False
        for c in clips:
            idx = c.get("index")
            if isinstance(idx, int) and idx in prompt_updates:
                new_p = (prompt_updates[idx] or "").strip()
                if new_p and new_p != (c.get("prompt") or "").strip():
                    c["prompt"] = new_p
                    changed = True
                    # A rendered clip from before input hashing can't be detected as
                    # stale by hash; send it back to render explicitly.
                    if c.get("status") == "done" and not c.get("input_hash"):
                        c.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
        if changed:
            mv.clips = clips
            self.s.commit()
        return mv

    def regenerate_director_prompts(
        self,
        mv_id: int,
        *,
        feedback: str | None = None,
        planning_mode: str | None = None,
        director_model: str | None = None,
    ) -> MusicVideo | None:
        """Re-run the Director over the *existing* cut_plan to produce fresh per-cut prompts.

        Safe only before generation has started (primarily 'awaiting_approval').
        Respects the stored director_enabled flag. If disabled, this is a no-op (keeps global style).
        The planning_mode, feedback (extra_guidance), and director_model (dedicated small model for
        the Director agent) are applied for this regeneration and also persisted into settings_json
        so the chosen approach travels with the MV.
        Returns the refreshed MV or None.
        """
        mv = self.s.get(self.model_cls, mv_id)
        if not mv or not mv.cut_plan:
            return None
        if mv.current_stage not in ("awaiting_approval", "analyzing"):
            # Allow during analyzing in theory, but the common case is the approval gate.
            if mv.current_stage != "awaiting_approval":
                return None

        s = dict(mv.settings_json or {})
        if not s.get("director_enabled", True):
            # Director off — nothing to regenerate; leave prompts as global style copies.
            return mv

        from backend.services.plugin_bridge import ensure_plugins_for_stage
        ensure_plugins_for_stage("music-video", "analyzing")  # Director requires Ollama (and video_editor) for per-cut visual prompts from treatment
        from backend.services.music_video_director import DIRECTOR_MODEL, _is_embedding_model

        mode = planning_mode or s.get("planning_mode", "narrative")
        guidance = feedback or s.get("director_guidance")
        # The standing notes a first plan is written with, for this video as it is now.
        from backend.services import music_video_performance as perf
        from backend.services.music_video_photos import director_note as photo_director_note
        from backend.tasks.music_video_tasks import _song_lyrics_guidance
        singing = [c.get("index") for c in (mv.clips or []) if c.get("kind") == PERFORMANCE_KIND]
        notes = "\n".join(note for note in (
            guidance, cast_director_note(s), _song_lyrics_guidance(mv),
            perf.director_note(singing, perf.voiced_visual_indices(mv.clips or [])), photo_director_note(s),
        ) if note) or None
        dmodel = (director_model or s.get("director_model") or DIRECTOR_MODEL).strip() or DIRECTOR_MODEL
        if _is_embedding_model(dmodel):
            logger = __import__("logging").getLogger(__name__)
            logger.warning("overriding bad director_model=%s (embedding model cannot chat) -> %s", dmodel, DIRECTOR_MODEL)
            dmodel = DIRECTOR_MODEL

        try:
            # Unified Director (SONG_CUTPLAN). creativity=None ⇒ engine-default sampling, a
            # BYTE-IDENTICAL migration of this fragile replan path.
            from backend.services.director_service import plan as director_plan, DirectorBrief, DirectorMode
            _res = director_plan(DirectorBrief(
                mode=DirectorMode.SONG_CUTPLAN,
                style=mv.style_prompt,
                cut_plan=mv.cut_plan,
                creativity=None,
                model=dmodel,
                planning_mode=mode,
                extra_guidance=notes,
                user_treatment=s.get("user_treatment") or s.get("director_treatment"),
                max_stretch=float(s.get("max_stretch", 2.0)),
                fill_method=s.get("fill_method"),
            ))
            res = _res.raw if _res.raw is not None else {"prompts": [], "treatment": _res.treatment}
            raw_prompts = res.get("prompts") or []
            # P0 guard (story-arc plan): apply distinctness/energy injection here too so a
            # replan immediately gives usable varied prompts for subsequent storyboard regen.
            try:
                from backend.services.music_video_director import _ensure_distinct_and_energy_aware
                guarded = _ensure_distinct_and_energy_aware(
                    raw_prompts, mv.cut_plan, mv.style_prompt,
                    max_stretch=float(s.get("max_stretch", 2.0)),
                )
                if guarded:
                    res["prompts"] = guarded
            except Exception:  # noqa: BLE001
                pass
            prompts = res["prompts"]
            treatment = res.get("treatment")
            if treatment:
                s = dict(mv.settings_json or {})
                s["director_treatment"] = treatment
                mv.settings_json = s
        except Exception:  # noqa: BLE001
            # On any surprise, leave existing prompts untouched (graceful).
            log = __import__("logging").getLogger(__name__)
            log.warning("regenerate_director_prompts failed for music_video %s; leaving prior prompts", mv_id)
            return mv

        if not prompts:
            return mv

        import copy
        clips = copy.deepcopy(mv.clips or [])
        shot_plans = {sp.get("index"): sp for sp in (res.get("shots") or []) if isinstance(sp, dict)}
        for c in clips:
            idx = c.get("index")
            if c.get("locked"):
                continue  # a locked cut keeps the person's prompt and storyboard
            if isinstance(idx, int) and idx < len(prompts):
                c["prompt"] = prompts[idx]
                # Who and where the cut shows, as ids of the new continuity sheet.
                for key in ("subject", "location", "face"):
                    c.pop(key, None)
                    value = shot_plans.get(idx, {}).get(key)
                    if value or value is False:
                        c[key] = value
                # P0 stale-storyboard fix: when the Director prompt for a cut changes,
                # clear any previously generated storyboard still so the next "Generate
                # Storyboards" or per-cut regen will pick up the new unique prompt.
                # (The "thumbnails first" design intentionally skips existing paths for
                # cost reasons; a prompt change is the signal that they are now stale.)
                if "storyboard_path" in c:
                    c["storyboard_path"] = None
                if "storyboard_variation" in c:
                    c["storyboard_variation"] = None

        # Persist chosen mode/guidance/director_model for future (and for the actual generation later)
        s["planning_mode"] = mode
        if guidance:
            s["director_guidance"] = guidance
        if dmodel:
            s["director_model"] = dmodel
        # Store diagnostics if the (guarded) Director run produced any (fallback etc.).
        if isinstance(res, dict) and res.get("director_diagnostics"):
            s["director_diagnostics"] = res.get("director_diagnostics")
        if isinstance(res, dict) and res.get("continuity"):
            s["continuity"] = res["continuity"]
        else:
            s.pop("continuity", None)
        mv.settings_json = s
        mv.clips = clips
        self.s.commit()

        return mv
