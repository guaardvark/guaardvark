"""Index profiles: one corpus, several derived projections.

The `Document` registry is the single source of truth for what is in the corpus.
An index is a *projection* of it under a named profile — a chunking strategy, an
embedding model, and retrieval defaults. Profiles are not peers that mirror each
other: deletion happens once, at the registry, and projections are rebuilt from
it. Mirroring two indexes would mean a delete that has to succeed in both or
neither, across two stores with no shared transaction, and a partial failure
leaves them silently disagreeing about what exists.

Two consumers want different things from the same corpus. A small local model
does better with fewer, larger, self-contained passages, because it often will
not make a follow-up call. An MCP client does better with more, finer-grained
passages and will happily chain. Most of that difference is query-time and free;
only the chunking strategy and the embedding model are baked in at index time,
and only those justify a second physical projection.

`default` is the base index: always on, written on every ingest, read by
everything that names no profile. Any other profile, once switched on, is built
from the registry by a background job (backend/tasks/index_profile_tasks.py),
kept current on every ingest and purge while it is on, and read by its consumer
(CONSUMERS) once its build has finished. Until then the consumer reads `default`.
"""

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SETTING_KEY = "index_profiles"
# Build progress per profile, kept apart from the profiles themselves so saving a
# profile's settings can never overwrite a running build's counters.
BUILDS_KEY = "index_profile_builds"

BASE_PROFILE = "default"
# Who reads which profile once it is built. Everything else reads the base.
CONSUMERS = {"chat": "local", "mcp": "mcp"}
# The base index is cut by the standard chunker (hierarchical leaves of a
# 1000-token top tier); measured on a 538,950-row index on 2026-12-08 its
# passages average 819 characters. Shown, not configurable.
BASE_CHUNK_CHARS = 820

# Retrieval defaults live here rather than in the profile's index, because they
# cost nothing to change and can be tuned without a rebuild.
@dataclass
class IndexProfile:
    name: str
    description: str = ""
    active: bool = True
    # Baked in at index time -- changing either requires a rebuild.
    embedding_model: Optional[str] = None      # None = whatever is globally active
    chunk_strategy: str = "auto"
    # Free at query time.
    top_k: int = 5
    context_window_chunks: int = 3
    rerank: bool = True
    chunk_chars: int = 600
    # Recorded at build time, never set by hand: pgvector bakes the width into
    # the column, so a profile that does not know its dimension cannot be
    # validated against its own table.
    embed_dim: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "IndexProfile":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (d or {}).items() if k in known})


# Shipped defaults. `default` reproduces current behavior exactly, so an
# installation that never opens Settings is unaffected by this feature existing.
BUILTIN_PROFILES: List[IndexProfile] = [
    IndexProfile(
        name="default",
        description="The base index: every document, standard chunking. Everything that names no other profile reads it.",
        active=True,
        chunk_chars=BASE_CHUNK_CHARS,
    ),
    IndexProfile(
        name="local",
        description="Fewer, larger passages (about 1,600 characters) for chat on local models. Chat reads it once it is built.",
        active=False,
        top_k=4,
        context_window_chunks=3,
        chunk_chars=1600,
        rerank=True,
    ),
    IndexProfile(
        name="mcp",
        description="More, smaller passages (about 400 characters) for MCP clients to chain over. MCP clients read it once it is built.",
        active=False,
        top_k=12,
        context_window_chunks=8,
        chunk_chars=400,
        rerank=True,
    ),
]

# Shipped values the first release of profiles stored and nothing ever built
# with; a stored profile still carrying one gets today's shipped value.
_SUPERSEDED = {
    "default": {"description": {"Balanced retrieval. Matches behaviour before profiles existed.",
                                "Balanced retrieval. Matches behavior before profiles existed."}},
    "local": {"description": {"Tuned for local Ollama models: fewer, larger, self-contained passages."},
              "chunk_chars": {900}},
    "mcp": {"description": {"Tuned for MCP clients: more, finer-grained passages to chain over."}},
}


def _refresh_superseded(p: "IndexProfile") -> "IndexProfile":
    builtin = next((b for b in BUILTIN_PROFILES if b.name == p.name), None)
    for field_name, old_values in _SUPERSEDED.get(p.name, {}).items():
        if builtin is not None and getattr(p, field_name) in old_values:
            setattr(p, field_name, getattr(builtin, field_name))
    if p.name == BASE_PROFILE:
        p.active = True
        p.chunk_chars = BASE_CHUNK_CHARS
    return p


def _default_payload() -> Dict[str, Any]:
    return {"profiles": [p.to_dict() for p in BUILTIN_PROFILES]}


def load_profiles() -> List[IndexProfile]:
    """Read profiles from Settings, falling back to the built-ins.

    Never raises: retrieval must keep working when the DB is unreachable, which
    is the normal state inside the MCP subprocess.
    """
    try:
        from backend.models import Setting, db
        row = db.session.get(Setting, SETTING_KEY)
        if row and row.value:
            payload = json.loads(row.value)
            profiles = [_refresh_superseded(IndexProfile.from_dict(p))
                        for p in payload.get("profiles", [])]
            if profiles:
                return profiles
    except Exception as e:
        logger.debug("index_profiles: falling back to built-ins (%s)", e)
    return list(BUILTIN_PROFILES)


def save_profiles(profiles: List[IndexProfile]) -> None:
    from backend.models import Setting, db
    payload = json.dumps({"profiles": [p.to_dict() for p in profiles]})
    row = db.session.get(Setting, SETTING_KEY)
    if row:
        row.value = payload
    else:
        db.session.add(Setting(key=SETTING_KEY, value=payload))
    db.session.commit()


def get_profile(name: str) -> Optional[IndexProfile]:
    for p in load_profiles():
        if p.name == name:
            return p
    return None


def active_profiles() -> List[IndexProfile]:
    """Active profiles, never empty — an empty set would silently disable retrieval."""
    active = [p for p in load_profiles() if p.active]
    if active:
        return active
    logger.warning("index_profiles: no profile is active; using 'default'")
    fallback = get_profile("default") or BUILTIN_PROFILES[0]
    return [fallback]


def primary_profile() -> IndexProfile:
    """The profile a caller gets when it does not name one: the base index."""
    return get_profile(BASE_PROFILE) or BUILTIN_PROFILES[0]


def resolve_retrieval_params(profile_name: Optional[str] = None) -> Dict[str, Any]:
    """Query-time knobs for a profile. These need no rebuild to change."""
    p = (get_profile(profile_name) if profile_name else None) or primary_profile()
    return {
        "profile": p.name,
        "top_k": p.top_k,
        "context_window_chunks": p.context_window_chunks,
        "rerank": p.rerank,
        "chunk_chars": p.chunk_chars,
    }


def projection_key(profile_name: Optional[str], project_id=None) -> str:
    """Scope key identifying one projection: profile + project.

    The embedding dimension is appended by the storage layer, so a model change
    lands in a new table rather than contaminating an existing one.
    """
    prof = profile_name or primary_profile().name
    scope = str(project_id) if project_id else "global"
    return f"{prof}_{scope}" if prof != "default" else scope


def set_active(names: List[str]) -> List[IndexProfile]:
    """Activate exactly the named profiles; the base is always on. Unknown names are ignored."""
    profiles = load_profiles()
    wanted = set(names or []) | {BASE_PROFILE}
    for p in profiles:
        p.active = p.name in wanted
    save_profiles(profiles)
    return profiles


# --- Builds -----------------------------------------------------------------
#
# status: "off" (never built, or switched off: not kept current, not read),
# "building", "built", "failed". A switched-off table stays on disk until a
# rebuild replaces it; it is never read while off.

def _read_builds(for_update: bool = False) -> Dict[str, Dict[str, Any]]:
    from backend.models import Setting, db
    q = db.session.query(Setting).filter(Setting.key == BUILDS_KEY)
    row = q.with_for_update().first() if for_update else q.first()
    try:
        return json.loads(row.value) if row and row.value else {}
    except (TypeError, ValueError):
        return {}


def builds() -> Dict[str, Dict[str, Any]]:
    """Every profile's build record. Never raises."""
    try:
        return _read_builds()
    except Exception as e:
        logger.debug("index_profiles: build records unavailable (%s)", e)
        return {}


def build_state(name: str) -> Dict[str, Any]:
    if name == BASE_PROFILE:
        return {"status": "built"}
    return builds().get(name) or {"status": "off"}


def update_build(name: str, **changes: Any) -> Dict[str, Any]:
    """Merge ``changes`` into one profile's build record, atomically.

    ``done_add``/``failed_add``/``skipped_add`` add to the counters instead of
    setting them, so the API and the worker can both write without losing counts.
    """
    from backend.models import Setting, db
    try:
        records = _read_builds(for_update=True)
        rec = dict(records.get(name) or {"status": "off"})
        for key in ("done", "failed", "skipped"):
            add = changes.pop(f"{key}_add", None)
            if add:
                rec[key] = int(rec.get(key) or 0) + int(add)
        rec.update(changes)
        rec["updated_at"] = time.time()
        records[name] = rec
        row = db.session.get(Setting, BUILDS_KEY)
        payload = json.dumps(records)
        if row:
            row.value = payload
        else:
            db.session.add(Setting(key=BUILDS_KEY, value=payload))
        db.session.commit()
        return rec
    except Exception:
        db.session.rollback()
        raise


def retire_unbuilt() -> List[str]:
    """Switch off profiles that are on with no build behind them.

    Profiles switched on before builds existed were never built; showing them
    as on would claim work nothing does. Off, their chip offers to build them.
    """
    records = builds()
    stale = [p.name for p in load_profiles()
             if p.name != BASE_PROFILE and p.active
             and (records.get(p.name) or {}).get("status") in (None, "off")]
    if stale:
        set_active([p.name for p in load_profiles() if p.active and p.name not in stale])
        logger.info("index_profiles: switched off %s (on, but never built)", ", ".join(stale))
    return stale


def write_targets() -> List[IndexProfile]:
    """Profiles besides the base that an ingest or a purge must also update."""
    records = builds()
    return [p for p in load_profiles()
            if p.name != BASE_PROFILE and p.active
            and (records.get(p.name) or {}).get("status") in ("building", "built")]


def profile_for(consumer: str) -> Optional[str]:
    """The profile ``consumer`` reads, or None for the base index.

    A profile is read only while it is on and its build has finished; a
    half-built table would answer from part of the corpus.
    """
    name = CONSUMERS.get(consumer)
    if not name:
        return None
    p = get_profile(name)
    if p is None or not p.active or build_state(name).get("status") != "built":
        return None
    return name
