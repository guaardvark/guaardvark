"""The wand between two keyframes: write a stretch's note from its two pictures.

A single-pass take tells the video model one text made from the stretch notes
(long_shot._take_motion). What those notes name, the model draws, and whatever
the two keyframes leave open it fills from the words. Measured on a five-
keyframe claymation take, 2026-12-20: "the distant reindeer figures grow
larger" gave realistic four-legged reindeer walking across a stretch whose
keyframes held none; "the distant figures" gave small claymation people;
stretches whose keyframes were right rendered right. So the wand reads the two
pictures and writes only what they hold, in the form they hold it.

The pictures are read once by the vision model and the description is kept on
the keyframe (``seen``: the path it was read from and the text). While a
render or training job holds the GPU no vision model is loaded beside it: the
wand writes from descriptions it already has, or from the keyframes' own
text, and says so; the writing model is then the render-time model on the CPU
(render_time_chat), as the prompt wand does.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

MAX_INSTRUCTION_CHARS = 300
MAX_NOTE_WORDS = 60

SEE_PROMPT = (
    "Describe this picture for a film editor in two or three plain sentences: the place, every character or "
    "object in it and where each one is in the frame (left, middle, right, near, far), what each character is "
    "and what form it has (for example: a claymation reindeer standing upright on two legs), and which way "
    "they face. Say only what is in the picture. If there are no characters, say so."
)

WAND_SYSTEM = """You write the note for ONE stretch of a long take: the words a video model reads while it
moves from keyframe A (where the stretch starts) to keyframe B (where it ends). It is given both pictures;
your note tells it how to get from A to B.

Rules, measured on real renders; follow every one:
- Camera first: how the camera moves from A to B (direction, pace), in the present tense.
- Name ONLY characters, animals, people and objects that are in picture A or picture B. Anything in neither
  picture must not be named at all, not even as "figures", "silhouettes" or "shapes": the video model draws
  whatever is named, and it invented realistic animals and walking people this way.
- Name a character in the form the pictures show it (for example "the claymation reindeer characters standing
  upright on two legs"), never by a bare species word, which gives the real animal.
- Say what moves and what stays still. Do not describe colours, lighting or the visual style: another line
  carries the look.
- If A and B share little, describe one smooth, continuous camera move through the scenery that connects them.
  Never a fade, a dissolve, a cut or a transition effect.
- One or two sentences, at most 45 words.

Answer with JSON only: {"note": "..."}"""


class WandError(RuntimeError):
    pass


def _gpu_held() -> bool:
    from backend.utils.ollama_resource_manager import gpu_job_running
    return gpu_job_running()


def _see(path: str) -> str:
    """The vision model's description of one keyframe picture, or ""."""
    try:
        from PIL import Image
        from backend.utils.vision_analyzer import VisionAnalyzer
        res = VisionAnalyzer().analyze(Image.open(path).convert("RGB"), SEE_PROMPT, num_predict=220, think=False)
        if getattr(res, "success", False):
            return (getattr(res, "description", "") or "").strip()
    except Exception as e:  # noqa: BLE001 — the wand falls back to the keyframe's own text
        logger.info("long take wand: could not read %s: %s", path, e)
    return ""


def describe_keyframe(k: Dict[str, Any], *, may_read: bool) -> Dict[str, Any]:
    """{"text", "read"} for keyframe ``k``: the kept description when it is of
    this picture, else a fresh reading when allowed, else the keyframe's text."""
    path = k.get("path") or ""
    seen = k.get("seen") or {}
    if path and seen.get("path") == path and seen.get("text"):
        return {"text": seen["text"], "read": True, "fresh": False}
    if path and may_read:
        text = _see(path)
        if text:
            return {"text": text, "read": True, "fresh": True}
    return {"text": (k.get("frame") or "").strip(), "read": False, "fresh": False}


def _writer() -> Dict[str, Any]:
    """The model that writes, and how: the render-time route while a job holds the GPU."""
    from backend.services.prompt_wand import _render_time_route
    route = _render_time_route()
    model = (route["kwargs"].get("models") or [None])[0]
    if not model:
        from backend.services.music_video_director import _director_candidates
        model = _director_candidates(None)[0]
    return {"model": model, "options": route["kwargs"].get("options") or {},
            "keep_alive": route["kwargs"].get("keep_alive"), "status": route["status"]}


def _ask(writer: Dict[str, Any], user: str) -> str:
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
                messages=[{"role": "system", "content": WAND_SYSTEM}, {"role": "user", "content": user}],
                options=request_options(writer["model"], **{"temperature": 0.5, "num_predict": 400, **writer["options"]}),
                **think_payload(writer["model"]), **kwargs,
            )
            note = str(json.loads(resp["message"]["content"]).get("note") or "").strip()
            if note:
                return note
            last = WandError("the model wrote no note")
        except Exception as e:  # noqa: BLE001 — answered below
            last = e
    raise WandError(f"the writing model did not answer: {last}")


def _clean_instruction(instruction: Optional[str]) -> str:
    text = " ".join(str(instruction or "").split())
    if len(text) > MAX_INSTRUCTION_CHARS:
        raise WandError(f"Keep the instruction under {MAX_INSTRUCTION_CHARS} characters.")
    return text


def write_note(plan: Dict[str, Any], index: int, *, instruction: Optional[str] = None,
               brief: str = "") -> Dict[str, Any]:
    """Suggest the note for stretch ``index`` of ``plan``. Returns ``{"note",
    "pictures_read", "seen", "status"}``; ``seen`` maps keyframe index to a
    fresh description worth keeping on the keyframe. Writes nothing."""
    segments, keyframes = plan.get("segments") or [], plan.get("keyframes") or []
    if not 0 <= index < len(segments) or index + 1 >= len(keyframes):
        raise WandError(f"no stretch {index}")
    instruction = _clean_instruction(instruction)
    may_read = not _gpu_held()
    a = describe_keyframe(keyframes[index], may_read=may_read)
    b = describe_keyframe(keyframes[index + 1], may_read=may_read)
    seconds = round(float(keyframes[index + 1].get("t") or 0) - float(keyframes[index].get("t") or 0), 2)
    lines = [
        f"The take: {brief}" if brief else "",
        f"The camera across the whole take: {plan.get('camera') or 'not given'}.",
        f"This stretch lasts {seconds:g} seconds, stretch {index + 1} of {len(segments)}.",
        f"Picture A (start of the stretch): {a['text'] or 'no description'}",
        f"Picture B (end of the stretch): {b['text'] or 'no description'}",
    ]
    if index > 0 and segments[index - 1].get("motion"):
        lines.append(f"The note of the stretch before (for continuity, do not repeat it): {segments[index - 1]['motion']}")
    if index + 1 < len(segments) and segments[index + 1].get("motion"):
        lines.append(f"The note of the stretch after: {segments[index + 1]['motion']}")
    if segments[index].get("motion"):
        lines.append(f"The note this stretch has now (improve it; keep what is right): {segments[index]['motion']}")
    if instruction:
        lines.append(f"The person asks: {instruction}")
    writer = _writer()
    note = _ask(writer, "\n".join(x for x in lines if x))
    words = note.split()
    if len(words) > MAX_NOTE_WORDS:
        note = " ".join(words[:MAX_NOTE_WORDS]).rstrip(",;") + "."
    seen = {i: d["text"] for i, d in ((index, a), (index + 1, b)) if d["fresh"]}
    status = writer["status"]
    if not (a["read"] and b["read"]):
        status = " ".join(x for x in [status, "The pictures were not read (a job holds the GPU); "
                                      "the note was written from the keyframes' descriptions."] if x)
    logger.info("long take wand: stretch %d written (%s, pictures read: %s)", index, writer["model"],
                a["read"] and b["read"])
    return {"note": note, "pictures_read": a["read"] and b["read"], "seen": seen, "status": status}
