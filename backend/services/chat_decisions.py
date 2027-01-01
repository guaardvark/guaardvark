"""The chat turn's questions to the loaded chat model (decision_data entries).

Each question here replaces or checks one of the chat engine's own rules, and
each is asked through nl_control_plane.decide(): off (the default) is today's
rule with nothing asked; shadow keeps today's rule and asks after the reply;
on uses the model's answer once that model's measured accuracy clears the
question's floor (decision_evidence).

Retrieval, per turn:

* ``skip_rag``: could the user's indexed documents help with this message?
  Asked beside the search, never before it, so a yes costs no wait and a no
  ends the wait for the search. A no on a turn the rule would not search
  stays a skip; a yes there searches.
* ``context_answers``: does this passage hold what the message asks for? A
  no leaves the passage out of the prompt, which keeps a document that only
  shares words with the message out of the answer. A passage the reranker is
  confident about is kept without asking (CONFIDENT_RERANK_SCORE). An
  unrelated passage costs more than prompt space: with one in the prompt
  gemma4:12b wrote 186 tokens of hidden reasoning for "What is the capital of
  Australia?" (3.9 s) against 39 without (1.1 s).

A shared picture, per turn that has one in view:

* ``picture_question``: what should come out of this message: an answer, an
  edit, an infographic, a new picture, a video, a 3D model? It is not one of
  the measured text questions above: the model is shown the picture, it also
  writes the request the tool gets, and there is no rule to fall back to, so
  no mode switches it. Without a usable answer the turn stays with the chat
  model, which has the picture and the tools.
* ``infographic_question``: the page an infographic request becomes, with the
  facts read from the picture.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

# The longest the turn waits for one answer; past it the rule's answer stands.
# A question on gemma4:12b at a 32K window answered in 0.3-0.5 s (2026-11-05).
ANSWER_TIMEOUT_S = 2.0
# The longest the turn waits for the search once the model said documents
# could help (the search alone took 0.7-2.0 s warm, 18.6 s once cold).
SEARCH_WAIT_S = 60.0
# Passages checked per turn; any after these are kept unchecked.
MAX_PASSAGE_CHECKS = 5
# A passage the reranker scores at least this high is kept without asking.
# Measured on this box's index with BAAI/bge-reranker-v2-m3 (2026-11-05,
# probe_rerank_scores in the decision-wiring notes): passages that answered
# scored 0.91-0.99 (Apollo 15 rover distance, Apollo 13 cause); an unrelated
# one that only named Australia scored 0.82 for "What is the capital of
# Australia?", and README passages listing Guaardvark's features 0.59-0.86.
CONFIDENT_RERANK_SCORE = 0.90
# The file-name list the skip_rag question reads (its state field: 900 chars),
# kept for this long before the index is read again.
LISTING_MAX_CHARS = 900
LISTING_TTL_S = 300.0

_search_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="chat-search")
_listing: Dict[str, Any] = {"at": 0.0, "text": ""}
_listing_lock = threading.Lock()


def mode(decision: str) -> str:
    """off, shadow or on; off whenever the mode cannot be read."""
    try:
        from backend.services.decision_settings import get_decision_mode
        return get_decision_mode(decision)
    except Exception:  # noqa: BLE001 - an unreadable mode is today's rule
        return "off"


def any_active(decisions: Iterable[str]) -> bool:
    return any(mode(d) != "off" for d in decisions)


_turns = {"running": 0}
_turns_lock = threading.Lock()


def turn_started() -> None:
    with _turns_lock:
        _turns["running"] += 1


def turn_ended() -> None:
    with _turns_lock:
        _turns["running"] = max(0, _turns["running"] - 1)


def turns_running() -> bool:
    """True while a chat turn is running in this process."""
    return _turns["running"] > 0


def _install_busy_check() -> None:
    try:
        from backend.services import nl_control_plane
        nl_control_plane.busy_check = turns_running
    except Exception:  # noqa: BLE001
        pass


_install_busy_check()


def turn_context(request_id: Optional[str], model: Optional[str]) -> dict:
    """The ctx dict decide() takes for one chat turn. Shadow questions wait in
    it until the turn ends (finish_turn)."""
    from backend.services.nl_control_plane import SHADOW_KEY
    return {"request_id": request_id, "model": model, SHADOW_KEY: []}


def finish_turn(ctx: Optional[dict]) -> None:
    """Ask the turn's shadow questions now that the reply is out."""
    if not ctx:
        return
    try:
        from backend.services.nl_control_plane import run_shadow
        run_shadow(ctx)
    except Exception:  # noqa: BLE001
        logger.debug("shadow questions not started", exc_info=True)


def ask(decision: str, state: Dict[str, Any], *, fallback: Any, ctx: Optional[dict]):
    from backend.services.nl_control_plane import decide
    return decide(decision, state, fallback=fallback, ctx=ctx, timeout_s=ANSWER_TIMEOUT_S)


def _note(result) -> Dict[str, Any]:
    return {"answer": result.answer, "source": result.source, "reason": result.reason,
            "ms": result.latency_ms}


# --- what the index holds ----------------------------------------------------

def knowledge_listing() -> str:
    """The indexed file names, largest first, as the skip_rag question reads
    them: "a.pdf, b.md and 12 more". Empty when nothing is indexed or the
    index cannot be read."""
    now = time.monotonic()
    with _listing_lock:
        if _listing["at"] and now - _listing["at"] < LISTING_TTL_S:
            return _listing["text"]
    text = _read_listing()
    with _listing_lock:
        _listing.update(at=now, text=text)
    return text


def _read_listing() -> str:
    try:
        from backend.tools import knowledge_tools as kt
        table, err = kt._table()
        if err or not table:
            return ""
        rows, qerr = kt._query(
            f"SELECT metadata_->>'source_filename' AS name, count(*) FROM \"{table}\" "
            "WHERE metadata_->>'source_filename' IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1", ())
        if qerr or not rows:
            return ""
    except Exception:  # noqa: BLE001 - no listing means the question is not asked
        logger.debug("knowledge listing unavailable", exc_info=True)
        return ""
    return format_listing([str(r[0]) for r in rows if r and r[0]])


def format_listing(names: list) -> str:
    """Names joined by ", ", cut to LISTING_MAX_CHARS with " and N more"."""
    shown: list = []
    for i, name in enumerate(names):
        rest = len(names) - i - 1
        tail = f" and {rest} more" if rest else ""
        candidate = ", ".join(shown + [name])
        if len(candidate) + len(tail) > LISTING_MAX_CHARS:
            more = len(names) - len(shown)
            return ", ".join(shown) + f" and {more} more" if shown else ""
        shown.append(name)
    return ", ".join(shown)


# --- retrieval ---------------------------------------------------------------

def _in_app(app, fn: Callable, *args):
    if app is None:
        return fn(*args)
    with app.app_context():
        return fn(*args)


def search(find: Callable[[str], dict], message: str, *, previous_message: str, by_rule: bool,
           ctx: Optional[dict], app=None) -> Tuple[Optional[dict], Optional[Dict[str, Any]]]:
    """(what ``find`` found, or None when the turn does not search; a note on
    the skip_rag answer, or None when it was not asked).

    ``find`` is the search itself, with no effect on the turn, since it may
    finish after the turn has moved on. ``by_rule`` is today's answer.
    """
    listing = knowledge_listing() if mode("skip_rag") != "off" else ""
    if not listing:
        return (find(message) if by_rule else None), None
    from backend.utils.text_cut import cut_on_whitespace
    state = {"message": message, "previous_message": cut_on_whitespace(previous_message or "", 300),
             "documents": listing}
    if not by_rule:
        result = ask("skip_rag", state, fallback=False, ctx=ctx)
        return (find(message) if result.answer is True else None), _note(result)
    pending = _search_pool.submit(_in_app, app, find, message)
    result = ask("skip_rag", state, fallback=True, ctx=ctx)
    if result.answer is False:
        return None, _note(result)
    return pending.result(timeout=SEARCH_WAIT_S), _note(result)


def check_passages(found: dict, message: str, *, ctx: Optional[dict]) -> Tuple[dict, list]:
    """``found`` without the passages the model judged not to answer the
    message, and the sources left out."""
    passages = list(found.get("passages") or [])
    if not passages or mode("context_answers") == "off":
        return found, []
    kept, left_out, asked = [], [], 0
    for passage in passages:
        score = passage.get("score")
        if asked >= MAX_PASSAGE_CHECKS or (isinstance(score, (int, float)) and score >= CONFIDENT_RERANK_SCORE):
            kept.append(passage)
            continue
        asked += 1
        result = ask("context_answers", {"question": message, "passage": passage["text"]},
                     fallback=True, ctx=ctx)
        if result.answer is False:
            left_out.append({"source": passage.get("source"), "score": round(score, 3)
                             if isinstance(score, (int, float)) else None})
        else:
            kept.append(passage)
    return {**found, "passages": kept}, left_out


# --- a shared picture ---------------------------------------------------------

# Each action and the tool it needs (None: words only). An action whose tool is
# not registered is not offered. The wording is chat_prompt_blocks.PICTURE_ACTION_TEXT.
PICTURE_ACTION_TOOLS: Dict[str, Optional[str]] = {
    "answer": None,
    "edit": "edit_image",
    "infographic": "generate_infographic",
    "new_picture": "generate_image",
    "same_person": "generate_identity",
    "cut_out": "remove_background",
    "extend": "outpaint_image",
    "video": "generate_video",
    "model_3d": "generate_3d_model",
    "other": None,
}
# Actions that change the shared picture itself. The setting that keeps new
# media behind a slash command (chat_media_requires_command) leaves these.
PICTURE_CHANGES = frozenset({"edit", "cut_out", "extend"})
# Actions whose tool cannot run without a written request.
PICTURE_NEEDS_REQUEST = frozenset({"edit", "infographic", "new_picture", "same_person", "video"})
PICTURE_ANSWER_TOKENS = 400
INFOGRAPHIC_ANSWER_TOKENS = 1200


def picture_actions(registered: Callable[[str], Any], *, commands_only: bool = False) -> List[str]:
    """The actions this turn may be decided as. ``registered`` says whether a
    tool is there; ``commands_only`` leaves out making something new."""
    return [action for action, tool in PICTURE_ACTION_TOOLS.items()
            if tool is None or (registered(tool) and not (commands_only and action not in PICTURE_CHANGES))]


def _picture_message(text: str, images: Optional[List[str]], description: Optional[str]) -> Dict[str, Any]:
    from backend.services.chat_prompt_blocks import PICTURE_DESCRIBED, PICTURE_UNSEEN
    if images:
        return {"role": "user", "content": text, "images": list(images)}
    seen = PICTURE_DESCRIBED.format(description=description) if description else PICTURE_UNSEEN
    return {"role": "user", "content": f"{seen}\n\n{text}"}


def picture_question(message: str, actions: List[str], *, images: Optional[List[str]] = None,
                     description: Optional[str] = None, earlier: str = "") -> Tuple[List[dict], dict]:
    """(messages, reply schema) asking what ``message`` wants done with the
    picture in view: ``images`` for a model that sees, else ``description``."""
    from backend.services.chat_prompt_blocks import PICTURE_ACTION_TEXT, PICTURE_TURN_SYSTEM

    listed = "\n".join(f"- {a}: {PICTURE_ACTION_TEXT[a]}" for a in actions)
    text = f"Earlier in this chat:\n{earlier}\n\n" if earlier else ""
    text += f"The message:\n{message}"
    schema = {
        "type": "object",
        "properties": {"why": {"type": "string"}, "action": {"type": "string", "enum": list(actions)},
                       "request": {"type": "string"}},
        "required": ["why", "action", "request"],
    }
    return [{"role": "system", "content": PICTURE_TURN_SYSTEM.format(actions=listed)},
            _picture_message(text, images, description)], schema


def _reply_object(reply: str) -> Optional[Mapping[str, Any]]:
    from backend.services.nl_control_plane import parse_json_reply
    ok, data = parse_json_reply(reply)
    return data if ok and isinstance(data, Mapping) else None


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _texts(value: Any) -> List[str]:
    return [t for t in (_text(v) for v in value) if t] if isinstance(value, list) else []


def read_picture_answer(reply: str, actions: List[str]) -> Optional[Dict[str, str]]:
    """{"action", "request", "why"} from the model's reply; None when it names
    no offered action, or leaves out a request the action's tool needs."""
    data = _reply_object(reply)
    if data is None or data.get("action") not in actions:
        return None
    action, request = data["action"], _text(data.get("request"))
    if action in PICTURE_NEEDS_REQUEST and not request:
        return None
    return {"action": action, "request": request, "why": _text(data.get("why"))}


def infographic_question(message: str, request: str, *, max_labels: int, images: Optional[List[str]] = None,
                         description: Optional[str] = None, aspect: str = "") -> Tuple[List[dict], dict]:
    """(messages, reply schema) asking for the page to draw. ``aspect``: the
    offered shape nearest to the shared picture's."""
    from backend.services.chat_prompt_blocks import PICTURE_INFOGRAPHIC_SYSTEM
    from backend.services.infographic_generator import ASPECT_DIMS, STYLE_PRESETS

    strings = {"type": "array", "items": {"type": "string"}}
    properties = {
        "facts": strings, "skip": strings, "improve": strings, "title": {"type": "string"},
        "labels": {**strings, "maxItems": max_labels}, "footer": {"type": "string"}, "scene": {"type": "string"},
        "style": {"type": "string", "enum": list(STYLE_PRESETS)},
        "aspect": {"type": "string", "enum": list(ASPECT_DIMS)},
    }
    system = PICTURE_INFOGRAPHIC_SYSTEM.format(
        max_labels=max_labels, styles=", ".join(STYLE_PRESETS), aspects=", ".join(ASPECT_DIMS))
    text = f"The message:\n{message}\n\nWhat they want: {request}"
    if aspect:
        text += f"\n\nThe shared picture's shape: {aspect}"
    return ([{"role": "system", "content": system}, _picture_message(text, images, description)],
            {"type": "object", "properties": properties, "required": list(properties)})


def _joined(entries: List[str]) -> List[str]:
    """``entries`` with the split ones put together: a small model gives "Launch:" and
    its date as two, or breaks a list at its commas, so an entry that ends open goes
    on in the next one."""
    whole: List[str] = []
    for entry in entries:
        if whole and whole[-1].endswith((":", ",")):
            whole[-1] = f"{whole[-1]} {entry}"
        else:
            whole.append(entry)
    return list(dict.fromkeys(whole))


def _on_page(fact: str, texts: List[str]) -> bool:
    """True when the page tells ``fact``: one of its texts holds all of the fact's
    numbers, or half its words when it has none. The wording may differ ("Crew:
    Armstrong, Aldrin"); a number may not."""
    number, word = r"\d+(?:[.,:]\d+)*", r"\w+"
    needed = set(re.findall(number, fact))
    pattern, enough = (number, len(needed)) if needed else (word, 0)
    if not needed:
        needed = set(re.findall(word, fact.casefold()))
        enough = (len(needed) + 1) // 2
    return any(len(needed & set(re.findall(pattern, text.casefold()))) >= enough for text in texts)


def read_infographic_answer(reply: str, *, max_labels: int, message: str = "") -> Optional[Dict[str, Any]]:
    """The generate_infographic parameters in the model's reply, or None when it
    plans no page. ``left_out`` holds the facts that reached none of the page's
    texts, so the person is told instead of finding out from the picture; one
    the plan forgot goes on the page while there is room for a label. A footer
    names a source or a contact, so one that neither the picture nor
    ``message`` gave is dropped. ``own_words``: the picture had no writing, so
    the model wrote the page's."""
    from backend.services.infographic_generator import ASPECT_DIMS, STYLE_PRESETS

    data = _reply_object(reply)
    if data is None:
        return None
    title, scene, footer = _text(data.get("title")), _text(data.get("scene")), _text(data.get("footer"))
    labels = _joined(_texts(data.get("labels")))[:max_labels]
    if not scene or not (title or labels):
        return None
    # A lone word is no fact; a small model has listed the reply's field names here.
    facts = [f for f in _joined(_texts(data.get("facts"))) if len(re.findall(r"\w+", f)) > 1]
    if not facts and footer and not _on_page(footer, [message]):
        footer = ""
    skipped = _texts(data.get("skip"))
    missing = [f for f in facts if not _on_page(f, [title, *labels, footer, *skipped])]
    if missing:
        # A label that tells no fact ("Launch Date") gives its place to one that is not on the page yet.
        open_facts = [f for f in facts if not _on_page(f, [title, footer])]
        labels = [label for label in labels if any(_on_page(f, [label]) for f in open_facts)]
    room = max(max_labels - len(labels), 0)
    if missing[:room]:
        labels = sorted(labels + missing[:room], key=lambda label: next(
            i for i, f in enumerate(facts) if f == label or f in open_facts and _on_page(f, [label])))
    plan: Dict[str, Any] = {
        "title": title, "labels": labels, "footer": footer, "scene": scene,
        "improve": _texts(data.get("improve")),
        "left_out": missing[room:], "own_words": not facts,
    }
    if data.get("style") in STYLE_PRESETS:
        plan["style"] = data["style"]
    if data.get("aspect") in ASPECT_DIMS:
        plan["aspect"] = data["aspect"]
    return plan
