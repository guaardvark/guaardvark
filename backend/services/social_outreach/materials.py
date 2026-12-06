"""The materials bin: the links and videos outreach may share, and the picker
that chooses one for a discussion, or none.

The bin is one list. The profile's site, repo and videos are in it without
being entered again (``profile:site``, ``profile:repo``, ``profile:video:N``);
what a person adds beside them, and what they note about any item (what it
shows, the topics it fits, where it may be used, whether it is switched on),
is kept in ``materials.json`` next to the profile.

``pick`` reads a discussion and asks the drafter's model which item, if any,
would help the people in it. "None" is a normal answer: the draft then
carries no link from the bin. An item is not offered twice to the same
community, nor more than ``DAILY_ITEM_CAP`` times in a day. ``record_use``
writes the choice and the reason into the draft's ``source_json``, which is
where the use counts are read back from and what the pages show.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from backend.services.social_outreach import profile

logger = logging.getLogger(__name__)

MATERIALS_FILENAME = "materials.json"
KINDS = ("link", "video")
USES = ("comment", "share")
MATERIAL_KEY = "material"

MAX_ITEMS = 200
MAX_TITLE = 120
MAX_DESCRIPTION = 400
MAX_TOPICS = 12
MAX_TOPIC = 60

# One item goes into at most this many drafts in 24 hours, so a day's drafts
# do not all carry the same clip.
DAILY_ITEM_CAP = 3
# Items shown to the model for one discussion; with more in the bin, the ones
# whose topics appear in the discussion go first.
MAX_OFFERED = 8
# The discussion text the model reads.
MAX_DISCUSSION_CHARS = 3000
# Drafts in these states count as a use of their item.
_USED_STATUSES = ("drafted", "approved", "processing", "submitting", "posted")

_lock = threading.Lock()


class MaterialsError(ValueError):
    """A bin a person sent that cannot be stored; the message says why."""


# --- storage -------------------------------------------------------------

def materials_path() -> Path:
    return profile.profile_path().with_name(MATERIALS_FILENAME)


def _read() -> dict:
    try:
        data = json.loads(materials_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"items": [], "notes": {}}
    except (OSError, ValueError) as e:
        logger.warning("outreach materials unreadable (%s): %s", materials_path(), e)
        return {"items": [], "notes": {}}
    if not isinstance(data, dict):
        return {"items": [], "notes": {}}
    return {
        "items": [i for i in data.get("items") or [] if isinstance(i, dict)],
        "notes": {k: v for k, v in (data.get("notes") or {}).items() if isinstance(v, dict)},
    }


def _write(data: dict) -> None:
    path = materials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".materials-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# --- the list ------------------------------------------------------------

def _text(value: Any, cap: int) -> str:
    return " ".join(str(value or "").split())[:cap]


def _topics(value: Any) -> List[str]:
    if isinstance(value, str):
        value = re.split(r"[,;\n]+", value)
    out: List[str] = []
    for topic in value or []:
        topic = _text(topic, MAX_TOPIC)
        if topic and topic.casefold() not in {t.casefold() for t in out}:
            out.append(topic)
    return out[:MAX_TOPICS]


def _uses(value: Any) -> List[str]:
    chosen = [u for u in USES if u in (value or [])]
    return chosen if value is not None else list(USES)


def _is_video_url(url: str) -> bool:
    return bool(re.search(r"(?i)(youtube\.com/watch|youtu\.be/|vimeo\.com/)", url or ""))


def _notes_of(raw: dict) -> dict:
    """The part of an item a person may change on any item, derived or added."""
    return {
        "description": _text(raw.get("description"), MAX_DESCRIPTION),
        "topics": _topics(raw.get("topics")),
        "use": _uses(raw.get("use")),
        "enabled": raw.get("enabled") is not False,
    }


def _derived(current) -> List[dict]:
    """The profile's own links as bin items."""
    out = []
    if current.site_url:
        out.append({"id": "profile:site", "kind": "link", "url": current.site_url,
                    "title": f"{current.name or 'Site'} website", "from_profile": True})
    if current.repo_url:
        out.append({"id": "profile:repo", "kind": "link", "url": current.repo_url,
                    "title": f"{current.name or 'Project'} source code", "from_profile": True})
    for index, video in enumerate(current.videos):
        url = (video.get("url") or "").strip()
        if url:
            out.append({"id": f"profile:video:{index}", "kind": "video", "url": url,
                        "title": video.get("label") or f"Video {index + 1}", "from_profile": True})
    return out


def items(current=None) -> List[dict]:
    """Every item in the bin: the profile's links, then what was added."""
    current = current or profile.load()
    stored = _read()
    out = []
    for item in _derived(current):
        out.append({**item, **_notes_of(stored["notes"].get(item["id"]) or {})})
    seen = {i["url"] for i in out}
    for raw in stored["items"]:
        url = (raw.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({
            "id": str(raw.get("id") or ""),
            "kind": raw.get("kind") if raw.get("kind") in KINDS else ("video" if _is_video_url(url) else "link"),
            "url": url,
            "title": _text(raw.get("title"), MAX_TITLE) or url,
            "from_profile": False,
            **_notes_of(raw),
        })
    return out


def urls() -> List[str]:
    """Every link in the bin, for the check that a draft's links are ours."""
    return [item["url"] for item in items()]


def save(body: Any) -> List[dict]:
    """Replace the bin with ``body["items"]``. An item from the profile keeps
    its link and title (edit those in the profile); its notes are stored. An
    added item needs an http(s) link."""
    rows = body.get("items") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise MaterialsError("Send the bin as {\"items\": [...]}.")
    if len(rows) > MAX_ITEMS:
        raise MaterialsError(f"The bin holds at most {MAX_ITEMS} items.")
    derived_ids = {item["id"] for item in _derived(profile.load())}
    notes: Dict[str, dict] = {}
    added: List[dict] = []
    seen: set = set()
    for raw in rows:
        if not isinstance(raw, dict):
            raise MaterialsError("Each item is an object.")
        item_id = str(raw.get("id") or "")
        if item_id in derived_ids:
            notes[item_id] = _notes_of(raw)
            continue
        url = str(raw.get("url") or "").strip()
        if not re.match(r"(?i)^https?://\S+$", url):
            raise MaterialsError(f"'{url[:80] or '(empty)'}' is not an http(s) link.")
        if url in seen:
            raise MaterialsError(f"{url[:80]} is in the bin twice.")
        seen.add(url)
        if not item_id or item_id.startswith("profile:"):
            item_id = f"m{int(time.time() * 1000):x}{len(added):02x}"
        added.append({
            "id": item_id,
            "kind": raw.get("kind") if raw.get("kind") in KINDS else ("video" if _is_video_url(url) else "link"),
            "url": url,
            "title": _text(raw.get("title"), MAX_TITLE),
            **_notes_of(raw),
        })
    with _lock:
        _write({"items": added, "notes": notes})
    return items()


# --- what has been used ----------------------------------------------------

def _material_of(row) -> Optional[dict]:
    raw = getattr(row, "source_json", None)
    if not raw or MATERIAL_KEY not in raw:
        return None
    try:
        source = json.loads(raw)
    except ValueError:
        return None
    material = source.get(MATERIAL_KEY) if isinstance(source, dict) else None
    return material if isinstance(material, dict) else None


def _community_of(platform: Optional[str], target_url: Optional[str]) -> str:
    from backend.services.social_outreach import post_guard

    if (platform or "").strip().lower() == "reddit":
        return post_guard.reddit_community(target_url).casefold()
    return post_guard.canonical_url(target_url)


def usage() -> Dict[str, dict]:
    """Per item id: {"total", "last_24h", "last_used", "communities"} over the
    drafts that carry it and were not rejected or aborted."""
    from backend.models import SocialOutreachLog

    rows = (
        SocialOutreachLog.query
        .filter(SocialOutreachLog.status.in_(_USED_STATUSES))
        .filter(SocialOutreachLog.source_json.like(f'%"{MATERIAL_KEY}"%'))
        .order_by(SocialOutreachLog.id.desc())
        .limit(2000)
        .all()
    )
    since = datetime.now() - timedelta(hours=24)
    out: Dict[str, dict] = {}
    for row in rows:
        material = _material_of(row)
        if not material or not material.get("id"):
            continue
        entry = out.setdefault(str(material["id"]), {"total": 0, "last_24h": 0, "last_used": None, "communities": []})
        entry["total"] += 1
        if row.created_at and row.created_at >= since:
            entry["last_24h"] += 1
        if entry["last_used"] is None and row.created_at:
            entry["last_used"] = row.created_at.isoformat()
        community = _community_of(row.platform, row.target_url)
        if community and community not in entry["communities"]:
            entry["communities"].append(community)
    return out


def record_use(audit_id: int, choice: Optional[dict]) -> bool:
    """Keep ``choice`` ({"item", "why"}, as ``pick`` returns it) on the draft."""
    if not choice or not choice.get("item"):
        return False
    from backend.models import SocialOutreachLog, db

    row = db.session.get(SocialOutreachLog, audit_id)
    if row is None:
        return False
    try:
        source = json.loads(row.source_json) if row.source_json else {}
    except ValueError:
        source = {}
    if not isinstance(source, dict):
        source = {}
    item = choice["item"]
    source[MATERIAL_KEY] = {
        "id": item["id"], "kind": item["kind"], "title": item["title"], "url": item["url"],
        "why": _text(choice.get("why"), 300),
    }
    row.source_json = json.dumps(source, ensure_ascii=False)
    db.session.commit()
    return True


def set_choice(audit_id: int, item_id: str) -> bool:
    """Record the item a person chose for a draft in place of the picker's;
    "" removes the record. False when the draft or the item does not exist."""
    from backend.models import SocialOutreachLog, db

    if item_id:
        item = next((i for i in items() if i["id"] == item_id), None)
        return record_use(audit_id, {"item": item, "why": "Chosen by a person."}) if item else False
    row = db.session.get(SocialOutreachLog, audit_id)
    if row is None:
        return False
    try:
        source = json.loads(row.source_json) if row.source_json else {}
    except ValueError:
        source = {}
    if isinstance(source, dict) and source.pop(MATERIAL_KEY, None) is not None:
        row.source_json = json.dumps(source, ensure_ascii=False) if source else None
        db.session.commit()
    return True


# --- the picker ------------------------------------------------------------

_PICK_SYSTEM = """\
You decide whether one of a project's own links would genuinely help the people in an online discussion.
You are given the discussion and a numbered list of the project's materials (what each one shows).
Choose the one item that directly answers what these people are asking about or struggling with.
Choose 0 when none of them clearly does: an unrelated link is spam, and no link is the better answer.
Reply with JSON only: {"choice": <number, 0 for none>, "why": "<one short sentence: what in the discussion it answers, or why nothing fits>"}"""


def _offer(candidates: List[dict], discussion: str) -> List[dict]:
    """At most MAX_OFFERED candidates, those whose topics the discussion names first."""
    if len(candidates) <= MAX_OFFERED:
        return candidates
    low = discussion.casefold()
    scored = sorted(
        candidates,
        key=lambda item: -sum(1 for topic in item["topics"] if topic.casefold() in low),
    )
    return scored[:MAX_OFFERED]


def candidates_for(action: str, platform: Optional[str], target_url: Optional[str]) -> List[dict]:
    """The items that may be offered for this draft: switched on, allowed for
    ``action``, not yet used in this community and under the daily cap."""
    used = usage()
    community = _community_of(platform, target_url)
    out = []
    for item in items():
        if not item["enabled"] or action not in item["use"]:
            continue
        seen = used.get(item["id"]) or {}
        if seen.get("last_24h", 0) >= DAILY_ITEM_CAP:
            continue
        if community and community in (seen.get("communities") or []):
            continue
        out.append(item)
    return out


def pick(
    discussion: str,
    *,
    action: str,
    platform: Optional[str] = None,
    target_url: Optional[str] = None,
    llm: Optional[Callable[[str, str], dict]] = None,
) -> dict:
    """Choose the bin item that fits ``discussion``.

    Returns {"item": item or None, "why": str}. ``item`` is None when the bin
    has nothing to offer here, the model chose none, or it could not be asked.
    """
    discussion = (discussion or "").strip()
    offered = _offer(candidates_for(action, platform, target_url), discussion)
    if not offered:
        return {"item": None, "why": "nothing in the bin is free to use here"}
    if not discussion:
        return {"item": None, "why": "there was no discussion to read"}
    listing = "\n".join(
        f"{number}. [{item['kind']}] {item['title']}"
        + (f": {item['description']}" if item["description"] else "")
        + (f" (topics: {', '.join(item['topics'])})" if item["topics"] else "")
        for number, item in enumerate(offered, start=1)
    )
    prompt = f"MATERIALS:\n{listing}\n\nDISCUSSION:\n\"\"\"\n{discussion[:MAX_DISCUSSION_CHARS]}\n\"\"\"\n"
    if llm is None:
        from backend.services.social_outreach.persona import _ollama_json_chat as llm
    try:
        answer = llm(_PICK_SYSTEM, prompt) or {}
    except Exception as e:  # noqa: BLE001 - no pick is the safe answer
        logger.warning("materials pick: model call failed: %s", e)
        return {"item": None, "why": f"the model could not be asked ({e})"}
    why = _text(answer.get("why") or answer.get("reason"), 300)
    try:
        choice = int(answer.get("choice") or 0)
    except (TypeError, ValueError):
        choice = 0
    if choice < 1 or choice > len(offered):
        return {"item": None, "why": why or "nothing in the bin fits this discussion"}
    return {"item": offered[choice - 1], "why": why}


def feature_note(choice: dict) -> Optional[str]:
    """What the drafter is told about a picked item, so the words match the link."""
    item = (choice or {}).get("item")
    if not item:
        return None
    return _text(f"{item['title']}: {item['description']}" if item["description"] else item["title"], 200)
