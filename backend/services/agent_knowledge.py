"""The agent's knowledge files: a shipped default plus what this install learned.

``data/agent/recipes.json``, ``self_knowledge.md`` and
``self_knowledge_compact.md`` ship with the product and are replaced by an
update. What one install learns belongs to that install and its user: recipes
induced from their tasks, and edits a person approved to a line of the shipped
files (a belief-update hedge, a ``verify_first`` note on a recipe). All of it
is kept in ``data/agent/local/``, which git ignores, and applied when the
files are read:

    local/edits.json     {"<file>": [{"old": "...", "new": "..."}, ...]}
                         exact replacements, applied in order to the shipped
                         text. One whose ``old`` is no longer there exactly
                         once is skipped: the default changed under it.
    local/recipes.json   {"<name>": {...}} recipes learned here. A name that
                         also ships is merged over the shipped recipe field
                         by field.
    local/learned_strategies.md
                         one "- ..." line per strategy distilled from this
                         install's own runs, newest first. Read into
                         self_knowledge.md right under its strategies marker.

Readers go through ``read_text`` and ``load_recipe_library``; nothing writes
learned content into the shipped files.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

RECIPES_FILE = "recipes.json"
SELF_KNOWLEDGE_FILE = "self_knowledge.md"
SHIPPED_FILES = (RECIPES_FILE, SELF_KNOWLEDGE_FILE, "self_knowledge_compact.md")
# The line the shipped strategies follow. Learned ones go straight after it,
# so every hand-written line above keeps its number.
STRATEGIES_MARKER = "<!-- AUTO-DISTILLED STRATEGIES -->"

_LOCK = threading.Lock()


def knowledge_dir() -> Path:
    from backend.config import GUAARDVARK_ROOT
    return Path(GUAARDVARK_ROOT) / "data" / "agent"


def local_dir() -> Path:
    return knowledge_dir() / "local"


def shipped_path(name: str) -> Path:
    return knowledge_dir() / name


def edits_path() -> Path:
    return local_dir() / "edits.json"


def local_recipes_path() -> Path:
    return local_dir() / RECIPES_FILE


def is_shipped(path) -> bool:
    """Whether ``path`` is one of the shipped knowledge files of this install."""
    try:
        path = Path(path).resolve()
        return path.name in SHIPPED_FILES and path.parent == knowledge_dir().resolve()
    except (OSError, ValueError):
        return False


def _read_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except FileNotFoundError:
        return default
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[KNOWLEDGE] {path.name} in the local layer is unreadable, ignoring it: {e}")
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def local_edits(name: str) -> List[Dict[str, str]]:
    edits = _read_json(edits_path(), {}).get(name) or []
    return [e for e in edits if isinstance(e, dict) and e.get("old") and isinstance(e.get("new"), str)]


def apply_edits(text: str, edits: List[Dict[str, str]]) -> str:
    for edit in edits:
        if text.count(edit["old"]) == 1:
            text = text.replace(edit["old"], edit["new"])
    return text


def read_text(name: str) -> str:
    """The shipped file as this install reads it. Raises OSError when it is missing."""
    text = shipped_path(name).read_text(encoding="utf-8")
    text = apply_edits(text, local_edits(name))
    if name == SELF_KNOWLEDGE_FILE:
        text = with_learned_strategies(text, learned_strategies())
    return text


def learned_strategies_path() -> Path:
    return local_dir() / "learned_strategies.md"


def strategy_lines(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if line.strip().startswith("- ")]


def learned_strategies() -> List[str]:
    """Strategies distilled on this install, newest first."""
    try:
        return strategy_lines(learned_strategies_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[KNOWLEDGE] learned strategies are unreadable, ignoring them: {e}")
        return []


def shipped_strategies(name: str = SELF_KNOWLEDGE_FILE) -> List[str]:
    """The strategy lines that ship under the marker of ``name``."""
    try:
        text = shipped_path(name).read_text(encoding="utf-8")
    except OSError:
        return []
    _, marker, after = text.partition(STRATEGIES_MARKER)
    if not marker:
        return []
    lines = []
    for line in after.splitlines()[1:]:
        if not line.strip().startswith("- "):
            break
        lines.append(line.strip())
    return lines


def with_learned_strategies(text: str, entries: List[str]) -> str:
    """``text`` with the learned strategies placed after the marker line, or
    in a section of their own at the end when the marker is gone."""
    if not entries:
        return text
    block = "\n".join(entries)
    before, marker, after = text.partition(STRATEGIES_MARKER)
    if not marker:
        return f"{text.rstrip()}\n\n{STRATEGIES_MARKER}\n{block}\n"
    if not after.startswith("\n"):
        after = "\n" + after
    return f"{before}{marker}\n{block}{after}"


def learned_strategies_text(entries: List[str]) -> str:
    return "\n".join(entries) + "\n" if entries else ""


def save_learned_strategies(entries: List[str]) -> Path:
    path = learned_strategies_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(learned_strategies_text(entries), encoding="utf-8")
    os.replace(tmp, path)
    return path


def record_edit(name: str, old: str, new: str) -> Path:
    """Keep an approved replacement in the local layer. Returns the file it is in."""
    if name not in SHIPPED_FILES:
        raise ValueError(f"{name} is not a shipped knowledge file")
    with _LOCK:
        data = _read_json(edits_path(), {})
        edits = [e for e in data.get(name) or [] if isinstance(e, dict)]
        if {"old": old, "new": new} not in edits:
            edits.append({"old": old, "new": new})
        data[name] = edits
        _write_json(edits_path(), data)
    return edits_path()


def local_recipes() -> Dict[str, Any]:
    return _read_json(local_recipes_path(), {})


def save_local_recipe(name: str, recipe: Dict[str, Any]) -> Path:
    with _LOCK:
        recipes = local_recipes()
        recipes[name] = recipe
        _write_json(local_recipes_path(), recipes)
    return local_recipes_path()


def shipped_recipes() -> Dict[str, Any]:
    """The shipped library with approved notes applied; the unedited file
    when the notes leave it unparseable."""
    try:
        raw = shipped_path(RECIPES_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(apply_edits(raw, local_edits(RECIPES_FILE)))
    except json.JSONDecodeError as e:
        logger.warning(f"[KNOWLEDGE] local edits to {RECIPES_FILE} do not parse, reading it without them: {e}")
        data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def merge_recipes(shipped: Dict[str, Any], local: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(shipped)
    for name, recipe in local.items():
        if isinstance(recipe, dict) and isinstance(merged.get(name), dict):
            merged[name] = {**merged[name], **recipe}
        else:
            merged[name] = recipe
    return merged


def load_recipe_library() -> Dict[str, Any]:
    """Every recipe this install has: shipped ones, then the ones learned here."""
    return merge_recipes(shipped_recipes(), local_recipes())


def recipes_mtime() -> float:
    """Newest change time among the files a recipe library is built from."""
    newest = 0.0
    for path in (shipped_path(RECIPES_FILE), local_recipes_path(), edits_path()):
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest
