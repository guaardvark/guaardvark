"""The wand of a long take: write every stretch note from the person's words
and the keyframe pictures, read as one sequence.

A single-pass take tells the video model one text made from the stretch notes
(long_shot._take_motion). What those notes name, the model draws, and whatever
the keyframes leave open it fills from the words. Measured on a five-keyframe
claymation take, 2026-12-20: "the distant reindeer figures grow larger" gave
realistic four-legged reindeer walking across a stretch whose keyframes held
none; "the distant figures" gave small claymation people; stretches whose
keyframes were right rendered right.

So the wand writes from three things, in this order of authority:

1. The person's own words: each stretch note they wrote (kept, corrected only
   where the pictures contradict it), the Motion text when they wrote it whole
   (spread over the stretches), the camera move and camera text, the brief.
   Look stays out: style words do not belong in a note.
2. The keyframe pictures as one sequence: when the vision model takes several
   pictures, every keyframe goes to it in order in one message and it writes
   every note; otherwise each picture is described on its own (kept on the
   keyframe as ``seen``) and one text model writes every note from those.
3. Where each keyframe sits relative to the one before, measured on the CPU
   (measure_sequence): which way the view moves and how far, closer or wider,
   and how much picture two keyframes share. Keyframes sliced from one wide
   picture read as "keyframe 2 continues keyframe 1 to the right".

While a render or training job holds the GPU no vision model is loaded beside
it: the wand writes from descriptions it already has and the measurements, on
the render-time model on the CPU (render_time_chat), as the prompt wand does.
A supplied picture never read is said to be unread, not described by the
planner's text for the picture it replaced.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_INSTRUCTION_CHARS = 300
MAX_NOTE_WORDS = 60
WAND_TEMPERATURE = 0.2

# Pictures are matched at this width (grayscale). ORB with RANSAC finds the
# similarity between neighbours; a fit counts only when the second picture,
# moved back onto the first, agrees with it (MIN_AGREEMENT, normalized
# correlation over the shared part), so an unrelated pair is not read as a move.
MATCH_WIDTH = 480
MIN_INLIERS = 25
MIN_AGREEMENT = 0.5
MIN_SHARED = 0.03
# Below these a pair reads as "nearly the same view" in that respect.
SHIFT_SAID = 0.03
ZOOM_SAID = 1.06
ROLL_SAID = 2.0

# Families Ollama runs with one image per message; the wand describes their
# pictures one by one instead. A model that refuses several images anyway
# answers with an error, and the wand falls back the same way.
ONE_IMAGE_MODELS = ("moondream", "llava", "bakllava", "llama3.2-vision")

SEE_PROMPT = (
    "Describe this picture for a film editor in two or three plain sentences: the place, every character or "
    "object in it and where each one is in the frame (left, middle, right, near, far), what each character is "
    "and what form it has (for example: a claymation reindeer standing upright on two legs), and which way "
    "they face. Say only what is in the picture. If there are no characters, say so."
)

SHOWN_PICTURES = "You are shown every keyframe picture, in order: the first picture is keyframe 1."
TOLD_PICTURES = ("You are not shown the pictures. Each keyframe comes as a description read from its picture "
                 "earlier, or a line saying its picture was not looked at. For a keyframe whose picture was not "
                 "looked at, say nothing about what it holds beyond the person's words and the measurements.")

WAND_SYSTEM = """You write the stretch notes of a long take: one continuous camera shot with no cuts, pinned
to a row of keyframe pictures. The keyframes are consecutive moments of that ONE shot, in order. Stretch 1 runs
from keyframe 1 to keyframe 2, stretch 2 from keyframe 2 to keyframe 3, and so on. A video model reads each note
while it carries the picture from one keyframe to the next.

{given}

The person's words come first:
- A note the person wrote for a stretch keeps its meaning, its subjects and its words where they fit the
  pictures. Change only what the pictures contradict.
- A motion text the person wrote for the whole take is spread over the stretches, in order.
- The camera move, the camera text and the brief say how the camera travels. A camera move the person named
  (for example "the camera moves backwards in track with her") is written into every stretch it covers, in their
  words. The measurements between keyframes fill in what the person left unsaid: which way, how far, closer or
  further back. They never replace a camera move the person named.
- The brief says what the take is about. What it says a character does, and how (for example "walks slowly and
  sadly toward the camera"), is written into every stretch whose keyframes show that character, with the same
  pace and mood. It adds no character or object to a stretch whose keyframes do not show it.

Rules, measured on real renders; follow every one:
- Camera first: how the camera moves from one keyframe to the next (direction, pace), in the present tense.
- Name only characters, animals, people and objects that are in the two keyframes of that stretch or in the
  person's words for it. Anything else is not named at all, not even as "figures", "silhouettes" or
  "shapes": the video model draws whatever is named.
- Name a character in the form the pictures show it (for example "the claymation reindeer characters standing
  upright on two legs"), never by a bare species word, which gives the real animal.
- The pictures decide how each character looks. Never give a character a hat, costume, prop or expression the
  pictures do not show, even when the brief mentions one: the video model draws it, and a familiar figure from
  a film can appear in its place. Name a character only in a stretch whose two keyframes show it.
- Say what moves and what stays still: what each character's body does through the stretch (walks, turns,
  lifts an arm), as the person and the pictures give it. A character the pictures show in mid-step is walking.
  Never write that the camera holds or stays steady unless the person said so or the measurements show the
  same view. No colors, lighting or visual style: another line carries the look.
- A stretch marked as the ending opens on the last keyframe and runs on with no keyframe after it. It carries
  on what the stretch before it was doing, at the same pace, and adds nothing new.
- A stretch marked as a singing clip opens on its first keyframe and does not travel to the next one. Write what
  the singer's body does and how the camera travels, from the person's words. Do not mention singing, the song,
  lips or the mouth: the renderer adds that.
- Never a fade, a dissolve, a cut or a transition effect.
- Each note is one or two sentences, at most 45 words.

Answer with JSON only: {{"notes": ["note for stretch 1", "note for stretch 2", ...]}} with exactly {count}
notes, one per stretch, in order."""

MOVE_WORDS = {
    "push_in": "the camera pushes in", "pull_back": "the camera pulls back",
    "pan_left": "the camera pans left", "pan_right": "the camera pans right",
    "crane_up": "the camera cranes up", "crane_down": "the camera cranes down",
    "track_left": "the camera tracks left beside its subject", "track_right": "the camera tracks right beside its subject",
    "follow": "the camera follows its subject", "static": "the camera holds still",
}


class WandError(RuntimeError):
    pass


# ── where each keyframe sits relative to the one before (CPU) ────────────

def _read_gray(path: str):
    import cv2
    from backend.services.long_shot import _gray
    img = cv2.imread(path)
    return None if img is None else _gray(img, MATCH_WIDTH)


def _check_fit(ga, gb, M) -> Optional[Dict[str, Any]]:
    """The move that takes picture a's pixels to picture b's (similarity M),
    when b moved back onto a agrees with a; else None."""
    import cv2
    import numpy as np
    from backend.services.long_shot import _sim_parts
    if M is None or not np.all(np.isfinite(M)):
        return None
    zoom, angle, _ = _sim_parts(M)
    if not 0.25 <= zoom <= 4.0 or abs(math.degrees(angle)) > 30:
        return None
    h, w = ga.shape[:2]
    back = cv2.invertAffineTransform(M)
    seen = cv2.warpAffine(np.full(gb.shape[:2], 255, np.uint8), back, (w, h), flags=cv2.INTER_NEAREST)
    shared = float((seen > 0).mean())
    if shared < MIN_SHARED:
        return None
    inner = cv2.erode(seen, np.ones((3, 3), np.uint8), iterations=3) > 0
    if inner.sum() < 200:
        return None
    moved = cv2.warpAffine(gb, back, (w, h), flags=cv2.INTER_LINEAR)
    x = cv2.GaussianBlur(ga, (0, 0), 1.5).astype(np.float32)[inner]
    y = cv2.GaussianBlur(moved, (0, 0), 1.5).astype(np.float32)[inner]
    x, y = x - x.mean(), y - y.mean()
    agreement = float((x * y).sum() / (math.sqrt(float((x * x).sum() * (y * y).sum())) or 1.0))
    if agreement < MIN_AGREEMENT:
        return None
    hb, wb = gb.shape[:2]
    cx, cy = back @ np.array([wb / 2, hb / 2, 1.0])
    return {"found": True, "dx": round(float(cx - w / 2) / w, 3), "dy": round(float(cy - h / 2) / h, 3),
            "zoom": round(float(zoom), 3), "roll": round(math.degrees(angle), 1), "shared": round(shared, 3),
            "agreement": round(agreement, 3)}


def measure_pair(path_a: str, path_b: str) -> Dict[str, Any]:
    """How keyframe b's view sits relative to keyframe a's, measured on
    downscaled grayscale: ``dx``/``dy`` are where b's center falls in a, as a
    share of a's width and height (positive: right, down); ``zoom`` above 1
    means b is closer; ``shared`` is the share of a's picture b also shows.
    ``found`` is False when no shared picture could be matched."""
    import cv2
    import numpy as np
    from backend.services.long_shot import _orb_fit
    ga, gb = _read_gray(path_a), _read_gray(path_b)
    if ga is None or gb is None:
        return {"found": False, "why": "a picture could not be read"}
    M, inliers = _orb_fit(ga, gb)
    fit = _check_fit(ga, gb, M) if M is not None and inliers >= MIN_INLIERS else None
    if fit:
        return {**fit, "method": "features", "inliers": inliers}
    # Too little detail for features (fog, flat color): a pure shift is still
    # found by phase correlation, and checked the same way.
    if ga.shape == gb.shape:
        window = cv2.createHanningWindow(ga.shape[::-1], cv2.CV_32F)
        (sx, sy), _ = cv2.phaseCorrelate(ga.astype(np.float32), gb.astype(np.float32), window)
        fit = _check_fit(ga, gb, np.float64([[1, 0, sx], [0, 1, sy]]))
        if fit:
            return {**fit, "method": "phase"}
    return {"found": False}


def _share_words(shared: float) -> str:
    if shared >= 0.9:
        return "nearly all of the picture"
    if 0.45 <= shared <= 0.55:
        return "about half the picture"
    return f"about {max(5, int(round(shared * 20)) * 5)}% of the picture"


def pair_sentence(a: int, b: int, m: Dict[str, Any]) -> str:
    """One plain fact sentence for keyframes ``a`` and ``b`` (numbered from 1)."""
    if not m.get("found"):
        return (f"Keyframe {b} shares no picture with keyframe {a} that could be matched; the measurement "
                "cannot say where the camera goes between them.")
    dx, dy, zoom = m["dx"], m["dy"], m["zoom"]
    across = abs(dx) >= SHIFT_SAID and abs(dx) >= abs(dy)
    # The main way the view goes is said once, after "continues keyframe a".
    toward = (" to the right" if dx > 0 else " to the left") if across else \
        (" downward" if dy > 0 else " upward") if abs(dy) >= SHIFT_SAID else \
        " closer in" if zoom >= ZOOM_SAID else " further out" if zoom <= 1 / ZOOM_SAID else ""
    parts = []
    if abs(dx) >= SHIFT_SAID:
        parts.append(f"moves about {round(abs(dx) * 100)}% of the frame width"
                     + ("" if across else f" to the {'right' if dx > 0 else 'left'}"))
    if abs(dy) >= SHIFT_SAID:
        parts.append(f"moves about {round(abs(dy) * 100)}% of the frame height"
                     + ("" if not across else f" {'down' if dy > 0 else 'up'}"))
    if zoom >= ZOOM_SAID:
        parts.append(f"comes about {zoom:.1f} times closer")
    elif zoom <= 1 / ZOOM_SAID:
        parts.append(f"pulls back to about {1 / zoom:.1f} times wider")
    if abs(m.get("roll") or 0) >= ROLL_SAID:
        parts.append(f"rolls about {round(abs(m['roll']))} degrees")
    if not parts:
        return f"Keyframe {b} shows nearly the same view as keyframe {a}; they share {_share_words(m['shared'])}."
    said = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]
    return f"Keyframe {b} continues keyframe {a}{toward}: the view {said}; they share {_share_words(m['shared'])}."


def measure_sequence(paths: List[Optional[str]], skip: Optional[set] = None) -> Dict[str, Any]:
    """Each consecutive pair of keyframe pictures measured (measure_pair):
    ``{"pairs": [...], "facts": [sentences]}``. A keyframe given no path
    (no current picture) leaves its pairs unmeasured, and so does a pair whose
    index is in ``skip`` (a stretch that does not travel to its next keyframe).
    Empty when OpenCV is missing."""
    try:
        import cv2  # noqa: F401
    except ImportError:
        logger.info("long take wand: OpenCV is not installed; keyframes not measured")
        return {"pairs": [], "facts": []}
    pairs, facts = [], []
    for i in range(len(paths) - 1):
        if skip and i in skip:
            pairs.append({"from": i, "to": i + 1, "found": False, "why": "does not travel there"})
            continue
        if not paths[i] or not paths[i + 1]:
            m = {"found": False, "why": "not drawn yet"}
            pairs.append({"from": i, "to": i + 1, **m})
            undrawn = [f"keyframe {j + 1}" for j in (i, i + 1) if not paths[j]]
            facts.append(f"Keyframes {i + 1} and {i + 2} were not measured: {' and '.join(undrawn)} "
                         f"{'are' if len(undrawn) > 1 else 'is'} not drawn yet.")
            continue
        try:
            m = measure_pair(paths[i], paths[i + 1])
        except Exception as e:  # noqa: BLE001 — a pair that cannot be measured says so
            logger.info("long take wand: keyframes %d and %d not measured: %s", i + 1, i + 2, e)
            m = {"found": False}
        pairs.append({"from": i, "to": i + 1, **m})
        facts.append(pair_sentence(i + 1, i + 2, m))
    ways = {("right" if p["dx"] > 0 else "left") for p in pairs if p.get("found") and abs(p["dx"]) >= SHIFT_SAID}
    if len(pairs) > 1 and all(p.get("found") and abs(p.get("dx") or 0) >= SHIFT_SAID for p in pairs) and len(ways) == 1:
        facts.append(f"Measured across the take: every keyframe continues the one before it to the {ways.pop()}, "
                     "as one sideways move through one place.")
    return {"pairs": pairs, "facts": facts}


# ── the pictures and the models ──────────────────────────────────────────

def _gpu_held() -> bool:
    from backend.utils.ollama_resource_manager import gpu_job_running
    return gpu_job_running()


def _see(path: str) -> str:
    """The vision model's description of one keyframe picture, or ""."""
    try:
        from PIL import Image
        res = _eye().analyze(Image.open(path).convert("RGB"), SEE_PROMPT, num_predict=220, think=False)
        if getattr(res, "success", False):
            return (getattr(res, "description", "") or "").strip()
    except Exception as e:  # noqa: BLE001 — the wand falls back to what it already knows
        logger.info("long take wand: could not read %s: %s", path, e)
    return ""


def describe_keyframe(k: Dict[str, Any], *, may_read: bool) -> Dict[str, Any]:
    """{"text", "read", "fresh"} for keyframe ``k``: the kept description when
    it is of this picture, else a fresh reading when allowed. Otherwise a drawn
    keyframe gives the text it was drawn from, and a supplied picture (source
    "file") says it was not looked at: its text is the planner's, written for
    the picture it replaced, unless it was written for this picture
    (``frame_of``, set by long_shot when the person types it or a plan reads it)."""
    path = k.get("path") or ""
    seen = k.get("seen") or {}
    if path and seen.get("path") == path and seen.get("text"):
        return {"text": seen["text"], "read": True, "fresh": False}
    if path and may_read:
        text = _see(path)
        if text:
            return {"text": text, "read": True, "fresh": True}
    if k.get("source") == "file":
        if path and k.get("frame_of") == path and (k.get("frame") or "").strip():
            # Text the person typed for this picture, or read from it at plan time.
            return {"text": k["frame"].strip(), "read": False, "fresh": False, "fits": True}
        return {"text": "", "read": False, "fresh": False}
    return {"text": (k.get("frame") or "").strip(), "read": False, "fresh": False}


def _eye():
    """The vision model the wand shows the pictures to (VisionAnalyzer's pick)."""
    from backend.utils.vision_analyzer import VisionAnalyzer
    return VisionAnalyzer(max_width=768)


def takes_several_images(model: str) -> bool:
    lower = (model or "").lower()
    return bool(lower) and not any(name in lower for name in ONE_IMAGE_MODELS)


def _writer() -> Dict[str, Any]:
    """The model that writes from text, and how: the render-time route while a job holds the GPU."""
    from backend.services.prompt_wand import _render_time_route
    route = _render_time_route()
    model = (route["kwargs"].get("models") or [None])[0]
    if not model:
        from backend.services.music_video_director import _director_candidates
        model = _director_candidates(None)[0]
    return {"model": model, "options": route["kwargs"].get("options") or {},
            "keep_alive": route["kwargs"].get("keep_alive"), "status": route["status"]}


def _notes_from(text: str, count: int) -> List[str]:
    """``count`` notes from a model's JSON answer, each cut to MAX_NOTE_WORDS."""
    try:
        data = json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text or "", re.S)
        if not match:
            raise WandError("the model did not answer with JSON") from None
        data = json.loads(match.group(0))
    notes = data.get("notes") if isinstance(data, dict) else None
    if not isinstance(notes, list) or len(notes) != count:
        raise WandError(f"the model wrote {len(notes) if isinstance(notes, list) else 'no'} notes for {count} stretches")
    out = []
    for note in notes:
        # Small models in JSON mode often answer [{"stretch": 1, "note": "..."}];
        # anything that is not words is refused so the retry or fallback runs.
        if isinstance(note, dict):
            note = next((note[key] for key in ("note", "text") if isinstance(note.get(key), str)), None)
        if not isinstance(note, str):
            raise WandError("the model answered a stretch with something other than a note")
        words = note.split()
        if not words:
            raise WandError("the model left a stretch without a note")
        if len(words) > MAX_NOTE_WORDS:
            words = words[:MAX_NOTE_WORDS]
            words[-1] = words[-1].rstrip(",;") + "."
        out.append(" ".join(words))
    return out


def _ask_eye(eye, system: str, user: str, paths: List[str], count: int) -> List[str]:
    """Every note from one vision call holding every keyframe picture in order."""
    from PIL import Image
    images = [Image.open(p).convert("RGB") for p in paths]
    last = None
    for _ in range(2):
        res = eye.analyze_images(images, user, system=system, json_format=True, temperature=WAND_TEMPERATURE,
                                 num_predict=160 * count + 200, timeout=240)
        if not res.success:
            raise WandError(res.error or "the vision model did not answer")
        try:
            return _notes_from(res.description, count)
        except (WandError, ValueError) as e:
            last = e
            user += f"\n\nYour last answer was unusable ({e}). Answer again with exactly {count} notes."
    raise WandError(f"the vision model did not write the notes: {last}")


def _ask(writer: Dict[str, Any], system: str, user: str, count: int) -> List[str]:
    """Every note from one text-model call."""
    import ollama
    from backend.utils.ollama_resource_manager import request_options, think_payload
    kwargs = {}
    if writer.get("keep_alive") is not None:
        kwargs["keep_alive"] = writer["keep_alive"]
    last: Optional[Exception] = None
    for _ in range(2):
        try:
            resp = ollama.chat(
                model=writer["model"], format="json",
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                options=request_options(writer["model"], **{
                    "temperature": WAND_TEMPERATURE, "num_predict": 160 * count + 200, **writer["options"]}),
                **think_payload(writer["model"]), **kwargs,
            )
            return _notes_from(resp["message"]["content"], count)
        except Exception as e:  # noqa: BLE001 — answered below
            last = e
    raise WandError(f"the writing model did not answer: {last}")


# ── the request ──────────────────────────────────────────────────────────

def _clean_instruction(instruction: Optional[str]) -> str:
    text = " ".join(str(instruction or "").split())
    if len(text) > MAX_INSTRUCTION_CHARS:
        raise WandError(f"Keep the instruction under {MAX_INSTRUCTION_CHARS} characters.")
    return text


def _person_lines(plan: Dict[str, Any], brief: str, motion_whole: bool) -> List[str]:
    lines = []
    if brief:
        lines.append(f"The brief, in the person's words: {brief}")
    if motion_whole and (plan.get("motion") or "").strip():
        lines.append("The motion of the whole take, in the person's words (spread its meaning over the "
                     f"stretches, in order): {plan['motion'].strip()}")
    move = MOVE_WORDS.get(plan.get("move") or "")
    if move:
        subject = f" ({plan['subject']})" if plan.get("move") == "follow" and plan.get("subject") else ""
        lines.append(f"The camera move: {move}{subject}.")
    if (plan.get("camera") or "").strip():
        lines.append(f"The camera, in the person's words: {plan['camera'].strip()}")
    return lines


def _stretch_lines(plan: Dict[str, Any], drafts: Dict[int, str],
                   ending: Optional[Dict[str, Any]] = None) -> List[str]:
    keyframes, lines = plan["keyframes"], []
    for i, seg in enumerate([*plan["segments"], *([ending] if ending else [])]):
        if i == len(plan["segments"]):
            seconds = round(float(seg.get("seconds") or 0), 2)
            head = (f"Stretch {i + 1} (the ending{', a singing clip' if seg.get('sings') else ''}, {seconds:g} s: "
                    f"it opens on keyframe {i + 1} and runs on; no keyframe comes after it):")
        elif seg.get("own"):
            seconds = round(float(keyframes[i + 1].get("t") or 0) - float(keyframes[i].get("t") or 0), 2)
            head = (f"Stretch {i + 1} (a finished video the person brought in, {seconds:g} s: it plays as it is "
                    f"and is not rendered, so its note is not used; write one short line saying it plays as it is):")
        elif seg.get("sings"):
            seconds = round(float(keyframes[i + 1].get("t") or 0) - float(keyframes[i].get("t") or 0), 2)
            if seg.get("travels"):
                head = (f"Stretch {i + 1} (a singing clip, {seconds:g} s: it opens on keyframe {i + 1}, stays with it "
                        f"while the song is sung, and in its last seconds travels to keyframe {i + 2}):")
            else:
                head = (f"Stretch {i + 1} (a singing clip, {seconds:g} s: it opens on keyframe {i + 1} and does not "
                        f"travel to keyframe {i + 2}):")
        else:
            seconds = round(float(keyframes[i + 1].get("t") or 0) - float(keyframes[i].get("t") or 0), 2)
            head = f"Stretch {i + 1} (keyframe {i + 1} to keyframe {i + 2}, {seconds:g} s):"
            if keyframes[i + 1].get("source") == "carry":
                head = (f"Stretch {i + 1} ({seconds:g} s: it opens on keyframe {i + 1} and runs on freely; "
                        f"keyframe {i + 2} is its last frame):")
        note = drafts.get(i) if i in drafts else (seg.get("motion") or "").strip()
        if note and (i in drafts or seg.get("by_hand")):
            lines.append(f"{head} the person's note: {note}")
        elif note and seg.get("by_hand") is False:
            lines.append(f"{head} the note it has now, written by the planner or an earlier wand, not by the "
                         f"person (a draft: keep only what the pictures support, and where it differs from "
                         f"the brief or the person's words, theirs win): {note}")
        elif note:
            # Notes saved before the mark existed: they may be the person's.
            lines.append(f"{head} the note it has now; whether the person wrote it is not known (keep its "
                         f"meaning where the pictures support it): {note}")
        else:
            lines.append(f"{head} no note yet.")
        if seg.get("after") == "moving":
            lines[-1] += (" The clip before this stretch is already made and is still moving as it ends, so this "
                          "stretch opens in the same motion, without a pause or a fresh start.")
        elif seg.get("after") == "still":
            lines[-1] += (" The clip before this stretch is already made and comes to rest as it ends, so this "
                          "stretch opens from stillness and eases into its motion.")
    return lines


def has_current_picture(k: Dict[str, Any]) -> bool:
    """Whether keyframe ``k`` shows the picture the take will use. A keyframe
    whose text, source or neighbour changed keeps its old path until it is
    drawn again (status pending, stale or failed); that picture is not read."""
    return bool(k.get("path")) and k.get("status") == "done"


def write_notes(plan: Dict[str, Any], *, brief: str = "", motion_whole: bool = False,
                drafts: Optional[Dict[int, str]] = None, instruction: Optional[str] = None,
                instruction_for: Optional[int] = None, need_pictures: bool = True,
                ending: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Every stretch note of ``plan`` in one pass. ``ending`` is the row of a
    clip that opens on the last keyframe and runs on (its ``motion``,
    ``by_hand``, ``seconds`` and ``sings``); its note is written last, after
    the stretch notes. ``drafts`` maps a stretch
    to text the person typed but has not saved; it counts as their note.
    With ``need_pictures`` every keyframe must show its current picture;
    without it, a keyframe not drawn yet (or waiting to be drawn again) is
    given by its text and its stretches are not measured.
    Returns ``{"notes", "pictures_read", "seen", "status", "method",
    "measured"}``; ``seen`` maps keyframe index to a fresh description worth
    keeping on the keyframe. Writes nothing."""
    segments, keyframes = plan.get("segments") or [], plan.get("keyframes") or []
    if not segments or len(keyframes) != len(segments) + 1:
        raise WandError("the take has no stretches to write")
    if need_pictures:
        for i, k in enumerate(keyframes):
            if k.get("source") == "carry":
                continue  # the last frame of the stretch before it: there is none until that is rendered
            if not k.get("path"):
                raise WandError(f"Keyframe {i + 1} has no picture yet. Make the keyframe pictures first.")
            if not has_current_picture(k):
                raise WandError(f"Keyframe {i + 1} is waiting to be drawn again. Make the keyframe pictures first.")
    instruction = _clean_instruction(instruction)
    drafts = {int(i): " ".join(str(t).split()) for i, t in (drafts or {}).items() if str(t or "").strip()}
    current = [has_current_picture(k) for k in keyframes]
    paths = [k["path"] if ok else None for k, ok in zip(keyframes, current)]
    measured = measure_sequence(paths, skip={i for i, seg in enumerate(segments) if seg.get("sings") or seg.get("own")})
    count = len(segments) + (1 if ending else 0)
    lines = _person_lines(plan, brief, motion_whole)
    lines += [f"The keyframes: {len(keyframes)}, at "
              + ", ".join(f"{float(k.get('t') or 0):g} s" for k in keyframes) + "."]
    if measured["facts"]:
        lines.append("Measured between consecutive keyframe pictures:")
        lines += [f"- {fact}" for fact in measured["facts"]]
    stretch = _stretch_lines(plan, drafts, ending)
    ask = [f"The person asks, for stretch {instruction_for + 1}: {instruction}"] if instruction else []
    may_read = not _gpu_held()

    if may_read and all(current):
        eye = _eye()
        if takes_several_images(eye.default_model):
            user = "\n".join([*lines, "", *stretch, *ask, "", f"Write the {count} notes."])
            try:
                notes = _ask_eye(eye, WAND_SYSTEM.format(given=SHOWN_PICTURES, count=count), user, paths, count)
                logger.info("long take wand: %d notes written from %d pictures (%s)", count, len(paths),
                            eye.default_model)
                return {"notes": notes, "pictures_read": True, "seen": {}, "status": None,
                        "method": "pictures", "model": eye.default_model, "measured": measured["pairs"]}
            except WandError as e:
                logger.info("long take wand: %s could not write from the pictures (%s); describing them one "
                            "by one", eye.default_model, e)

    undrawn = {"text": "", "read": False, "fresh": False, "undrawn": True}
    described = [describe_keyframe(k, may_read=may_read) if ok else
                 {**undrawn, "text": "" if k.get("source") == "carry" else (k.get("frame") or "").strip()}
                 for k, ok in zip(keyframes, current)]
    pictures = []
    for i, d in enumerate(described):
        if d.get("undrawn") and keyframes[i].get("source") == "carry":
            pictures.append(f"Keyframe {i + 1}: the last frame of stretch {i}, which is not rendered yet.")
        elif d.get("undrawn"):
            pictures.append(f"Keyframe {i + 1}: its picture is not drawn yet"
                            + (f"; it will be drawn from this text: {d['text']}" if d["text"] else "."))
        elif d["read"]:
            pictures.append(f"Keyframe {i + 1}, read from its picture: {d['text']}")
        elif d.get("fits"):
            pictures.append(f"Keyframe {i + 1}: its picture was not looked at now; it is described as: {d['text']}")
        elif d["text"]:
            pictures.append(f"Keyframe {i + 1}: its picture was not looked at; it was drawn from this text: {d['text']}")
        else:
            pictures.append(f"Keyframe {i + 1}: its picture was not looked at.")
    user = "\n".join([*lines, "", *pictures, "", *stretch, *ask, "", f"Write the {count} notes."])
    writer = _writer()
    notes = _ask(writer, WAND_SYSTEM.format(given=TOLD_PICTURES, count=count), user, count)
    read_all = all(d["read"] for d in described)
    status = writer["status"]
    if not all(current):
        status = " ".join(x for x in [status, "Some keyframes are not drawn yet; their stretches come from the "
                                      "keyframe text and your words."] if x)
    if not all(d["read"] for d, ok in zip(described, current) if ok):
        # Only a held card is known to be the cause; otherwise the model that reads pictures did not answer.
        why = ("a job holds the GPU" if not may_read
               else "no installed chat model that reads pictures answered")
        status = " ".join(x for x in [status, f"Some pictures were not looked at ({why}); "
                                      "those notes come from the measurements and your words."] if x)
    logger.info("long take wand: %d notes written (%s, every picture read: %s)", count, writer["model"], read_all)
    return {"notes": notes, "pictures_read": read_all, "status": status, "method": "descriptions",
            "model": writer["model"], "measured": measured["pairs"],
            "seen": {i: d["text"] for i, d in enumerate(described) if d["fresh"]}}


def write_note(plan: Dict[str, Any], index: int, *, instruction: Optional[str] = None, note: Optional[str] = None,
               brief: str = "", motion_whole: bool = False,
               ending: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The note for stretch ``index`` alone, from the same whole-take pass;
    ``note`` is the person's unsaved draft for it. With an ``ending``, the
    index after the last stretch is its note."""
    segments = plan.get("segments") or []
    if not 0 <= index < len(segments) + (1 if ending else 0):
        raise WandError(f"no stretch {index}")
    drafts = {index: note} if (note or "").strip() else {}
    out = write_notes(plan, brief=brief, motion_whole=motion_whole, drafts=drafts, instruction=instruction,
                      instruction_for=index, need_pictures=False, ending=ending)
    return {**out, "note": out["notes"][index]}
