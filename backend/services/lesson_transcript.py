#!/usr/bin/env python3
"""
What happened during a lesson, in the order it happened.

A lesson used to be distilled from the text stored on each thumbs-up, which
for a chat reply is the agent's own report of what it did. The record built
here is what the distiller reads instead: what the person asked for, what the
agent actually did about it, the verdict they gave, everything they typed in
between (corrections included), and what they did on the screen themselves.

Entries, oldest first:
    {"kind": "turn", "said": str, "actions": [str], "reply": str,
     "verdict": "up" | "down" | None, "why": str}
    {"kind": "said", "text": str}     a message with no reply yet
    {"kind": "hand", "text": str}     done by the person on the Agent Screen
    {"kind": "shown", "text": str}    a signed-off step of a demonstration
"""

import re
from typing import Any, Dict, List, Optional

from backend.services.lesson_hand_actions import is_hand_pearl

# Where a step landed is true only for the layout it ran on.
_COORDS_RE = re.compile(r"\s*(?:\b(?:at|near|to|from)\s+)?\(\s*-?\d+\s*,\s*-?\d+\s*\)")
MAX_ACTIONS_PER_TURN = 10
MAX_ENTRIES = 60


def _clean(text: Optional[str], limit: int) -> str:
    return " ".join(_COORDS_RE.sub("", text or "").split())[:limit]


def actions_of(row) -> List[str]:
    """What the agent did for one reply, from the step trail saved with it."""
    extra = row.extra_data if isinstance(getattr(row, "extra_data", None), dict) else {}
    out: List[str] = []
    for step in extra.get("agentThinkingSteps") or []:
        if not isinstance(step, dict):
            continue
        label = _clean(step.get("label"), 90)
        if not label:
            continue
        if step.get("kind") == "note":
            out.append(f"(read {label})")
            continue
        outcome = _clean(step.get("outcome"), 80)
        out.append(f"{label} -> {outcome}" if outcome else label)
    if len(out) > MAX_ACTIONS_PER_TURN:
        skipped = len(out) - MAX_ACTIONS_PER_TURN
        out = out[:MAX_ACTIONS_PER_TURN - 1] + [f"... {skipped + 1} more steps"]
    return out


def build_entries(lesson_id: str, session_id: Optional[str], started_at=None) -> List[Dict[str, Any]]:
    """The lesson's record. Needs an app context."""
    from backend.models import LLMMessage, ToolFeedback

    pearls = (
        ToolFeedback.query
        .filter_by(lesson_id=lesson_id)
        .filter(ToolFeedback.retracted_at.is_(None))
        .order_by(ToolFeedback.created_at.asc(), ToolFeedback.id.asc())
        .all()
    )
    by_message = {p.message_id: p for p in pearls if p.message_id is not None}
    timed: List[tuple] = []

    for p in pearls:
        if p.message_id is not None:
            continue
        text = (p.task or "").strip()
        if not text:
            continue
        if is_hand_pearl(p):
            timed.append((p.created_at, p.id, {"kind": "hand", "text": text[:240]}))
        elif p.positive:
            timed.append((p.created_at, p.id, {"kind": "shown", "text": text[:240]}))
        else:
            timed.append((p.created_at, p.id, {
                "kind": "turn", "said": "", "actions": [], "reply": text[:240],
                "verdict": "down", "why": (p.why_text or "").strip()[:240]}))

    if session_id:
        rows = _session_rows(LLMMessage, session_id, started_at, by_message)
        pending_said: List[Any] = []
        for row in rows:
            if row.role == "user":
                pending_said.append(row)
                continue
            if row.role != "assistant":
                continue
            pearl = by_message.get(row.id)
            verdict = None
            if pearl is not None:
                verdict = pearl.verdict if pearl.verdict in ("up", "down") else ("up" if pearl.positive else "down")
            said = " / ".join(_clean(u.content, 400) for u in pending_said if (u.content or "").strip())
            first = pending_said[0] if pending_said else row
            pending_said = []
            timed.append((first.timestamp, first.id, {
                "kind": "turn",
                "said": said,
                "actions": actions_of(row),
                "reply": _clean(row.content, 240),
                "verdict": verdict,
                "why": ((pearl.why_text or "").strip()[:240] if pearl is not None else ""),
            }))
        for u in pending_said:
            if (u.content or "").strip():
                timed.append((u.timestamp, u.id, {"kind": "said", "text": _clean(u.content, 400)}))

    timed.sort(key=lambda t: (t[0] is None, t[0], t[1]))
    return [entry for _, _, entry in timed][-MAX_ENTRIES:]


def _session_rows(LLMMessage, session_id: str, started_at, by_message: Dict[int, Any]) -> List[Any]:
    """The session's messages from the lesson's start, plus any earlier reply
    that was thumbed inside the lesson together with the message it answered."""
    from backend.services.feedback_teacher import preceding_user_message

    thumbed = []
    if by_message:
        thumbed = LLMMessage.query.filter(LLMMessage.id.in_(list(by_message))).all()
    start = started_at
    if start is None:
        # The bracket's start time does not survive a backend restart; the
        # first thumbed reply's own request is the earliest thing known.
        firsts = [preceding_user_message(r) or r for r in thumbed]
        stamps = [r.timestamp for r in firsts if r.timestamp is not None]
        start = min(stamps) if stamps else None
    rows: Dict[int, Any] = {}
    if start is not None:
        query = (LLMMessage.query
                 .filter(LLMMessage.session_id == session_id, LLMMessage.timestamp >= start)
                 .order_by(LLMMessage.timestamp.asc(), LLMMessage.id.asc())
                 .limit(200))
        rows = {r.id: r for r in query.all()}
    for r in thumbed:
        if r.id not in rows:
            rows[r.id] = r
            asked = preceding_user_message(r)
            if asked is not None:
                rows.setdefault(asked.id, asked)
    return sorted(rows.values(), key=lambda r: (r.timestamp is None, r.timestamp, r.id))


def teachable(entries: List[Dict[str, Any]]) -> bool:
    """Whether the record holds anything a lesson can be made from."""
    return any(
        e["kind"] in ("hand", "shown") or (e["kind"] == "turn" and e.get("verdict") == "up")
        for e in entries
    )


def render(entries: List[Dict[str, Any]]) -> str:
    """The record as the numbered text the distiller reads.

    Each line opens with what the thumbs already settled, so the model is
    left to word the steps and to read the person's messages for corrections,
    not to decide which turns count.
    """
    lines: List[str] = []
    for i, e in enumerate(entries, 1):
        if e["kind"] == "hand":
            lines.append(f"{i}. [STEP, DONE BY THE USER THEMSELVES on the screen] {e['text']}")
        elif e["kind"] == "shown":
            lines.append(f"{i}. [STEP, DEMONSTRATED AND SIGNED OFF] {e['text']}")
        elif e["kind"] == "said":
            lines.append(f"{i}. [NO VERDICT, NOT A STEP] USER SAID: \"{e['text']}\"")
        else:
            tag = {
                "up": "[APPROVED WITH A THUMBS-UP]",
                "down": "[REJECTED WITH A THUMBS-DOWN]",
            }.get(e.get("verdict"), "[NO VERDICT, NOT A STEP]")
            lines.append(f"{i}. {tag} USER SAID: \"{e['said']}\"" if e["said"]
                         else f"{i}. {tag} (no request recorded)")
            if e.get("why"):
                lines.append(f"   USER'S REASON: \"{e['why']}\"")
            if e["actions"]:
                lines.append("   AGENT DID: " + "; ".join(e["actions"]))
            if e["reply"]:
                lines.append(f"   AGENT REPORTED: \"{e['reply']}\"")
            answer = _next_message(entries, i)
            if e.get("verdict") == "up" and answer:
                # Beside the turn it answers: an objection two lines further
                # down was missed more often than not.
                lines.append(f"   USER'S NEXT MESSAGE: \"{answer[:220]}\"")
    return "\n".join(lines)


def _next_message(entries: List[Dict[str, Any]], after: int) -> str:
    """What the person typed next after entry number `after` (1-based)."""
    for e in entries[after:]:
        if e["kind"] == "said":
            return e["text"]
        if e["kind"] == "turn":
            return e["said"]
    return ""


def drop_unconfirmed(steps: List[Dict[str, Any]], entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove steps the model built from a turn nobody approved.

    Each step names the record line it came from. A plain step from a line
    with no verdict is dropped; an Avoid or Remember may come from any line,
    and a step that names no line is kept.
    """
    kept = []
    for step in steps:
        try:
            source = entries[int(step.get("from")) - 1]
        except (TypeError, ValueError, IndexError):
            kept.append(step)
            continue
        unconfirmed = source["kind"] == "said" or (
            source["kind"] == "turn" and source.get("verdict") is None)
        if unconfirmed and step.get("kind") not in ("avoid", "remember"):
            continue
        kept.append(step)
    return kept


def fallback_steps(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Steps straight from the record, for when the model returns no JSON:
    what was asked on each thumbs-up turn, what the person did or showed, and
    an Avoid for each thumbs-down."""
    texts: List[str] = []
    for e in entries:
        if e["kind"] in ("hand", "shown"):
            texts.append(e["text"][:200])
        elif e["kind"] == "turn" and e.get("verdict") == "up":
            texts.append((e["said"] or e["reply"])[:200])
        elif e["kind"] == "turn" and e.get("verdict") == "down":
            texts.append(f"Avoid: {(e.get('why') or e['reply'] or e['said'])[:190]}")
    return [{"order": i + 1, "text": t} for i, t in enumerate(texts) if t]
