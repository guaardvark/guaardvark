"""Unified cross-kind interface over every video-project kind.

The unification has three legs:
  1. BEHAVIOR  — `PipelineService` (the shared state machine).            [P0.1]
  2. SCHEMA    — `VideoProjectLifecycleMixin` (the shared spine columns).  [P0.2]
  3. INTERFACE — this registry: one place mapping a `kind` string to its   [P0.2]
     (model, service) so generic engine code — a unified "all video projects"
     list, boot-time crash resume across kinds, and the upcoming cross-kind
     Director — runs without `if kind == ...` branches scattered around.

Adapters stay per-kind: Film Crew and Music Video keep their own ``create()`` and
agents; only the lifecycle interface is shared. New output kinds (commercial,
infographic, …) register by adding one entry to ``VIDEO_KINDS``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from backend.models import MusicVideo, Production
from backend.services.music_video_service import MusicVideoService
from backend.services.pipeline_service import PipelineService
from backend.services.production_service import ProductionService
from backend.utils.clock import iso_db

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class VideoKind:
    key: str
    label: str
    model: type            # a VideoProjectLifecycleMixin subclass
    service: type          # a PipelineService subclass


# The single source of truth for "what video kinds exist." Keyed by the model's
# stable ``KIND`` discriminator so model and registry can never disagree.
VIDEO_KINDS: dict[str, VideoKind] = {
    Production.KIND: VideoKind(Production.KIND, "Film Crew", Production, ProductionService),
    MusicVideo.KIND: VideoKind(MusicVideo.KIND, "Music Video", MusicVideo, MusicVideoService),
}


def kinds() -> list[str]:
    return list(VIDEO_KINDS)


def service_for(kind: str, session, gate=None) -> PipelineService:
    """The PipelineService for a kind, bound to a session (+ optional GPU gate)."""
    return VIDEO_KINDS[kind].service(session, gate=gate)


def model_for(kind: str):
    return VIDEO_KINDS[kind].model


def get(session, kind: str, row_id: int):
    """Fetch one row by (kind, id), or None for an unknown kind / missing row."""
    vk = VIDEO_KINDS.get(kind)
    if vk is None:
        return None
    return session.get(vk.model, row_id)


def _spine_dict(row, kind: str) -> dict:
    return {
        "kind": kind,
        "id": row.id,
        "name": row.name,
        "status": row.status,
        "current_stage": row.current_stage,
        "project_id": getattr(row, "project_id", None),
        "created_at": iso_db(row.created_at),
        "updated_at": iso_db(row.updated_at),
    }


def list_all(session, project_id: int | None = None) -> list[dict]:
    """Every video project across all kinds, newest first — the unified spine view.

    Returns normalized lifecycle dicts (kind/id/name/status/stage/timestamps) only;
    kind-specific payload (script, song, cut_plan, clips) is fetched per-kind when a
    caller actually needs it. This is what a single "all your videos" UI reads.
    ``project_id`` narrows it to the videos filed under one Project.
    """
    rows: list[dict] = []
    for key, vk in VIDEO_KINDS.items():
        q = session.query(vk.model)
        if project_id is not None:
            q = q.filter(vk.model.project_id == project_id)
        for row in q.all():
            rows.append(_spine_dict(row, key))
    rows.sort(key=lambda r: (r["created_at"] or ""), reverse=True)
    return rows


def count_by_project(session) -> dict[int, int]:
    """{project_id: number of video projects} across every kind (one query per kind)."""
    from sqlalchemy import func
    out: dict[int, int] = {}
    for vk in VIDEO_KINDS.values():
        for pid, n in (session.query(vk.model.project_id, func.count(vk.model.id))
                       .filter(vk.model.project_id.isnot(None))
                       .group_by(vk.model.project_id).all()):
            out[pid] = out.get(pid, 0) + int(n)
    return out


def detach_project_media(session, project_id: int) -> int:
    """Before a Project is deleted: un-file the rendered outputs its videos put
    under it, so Project.documents' delete-orphan cascade does not delete them.
    Returns the number of Documents detached. Flushes; does not commit."""
    from backend.models import Document
    ids: set[int] = set()
    for vk in VIDEO_KINDS.values():
        for row in session.query(vk.model).filter(vk.model.project_id == project_id).all():
            s = row.settings_json or {}
            ids.update(i for i in (s.get("project_document_ids") or []) if isinstance(i, int))
            out_id = getattr(row, "output_document_id", None)
            if out_id:
                ids.add(out_id)
    # Outputs whose video row was deleted earlier still carry their own mark.
    from backend.services.music_video_service import VIDEO_OUTPUT_MARK, is_marked_video_output
    marked = (session.query(Document)
              .filter(Document.project_id == project_id,
                      Document.file_metadata.like(f'%"{VIDEO_OUTPUT_MARK}"%'))
              .all())
    ids.update(d.id for d in marked if is_marked_video_output(d))
    if not ids:
        return 0
    docs = session.query(Document).filter(Document.id.in_(ids), Document.project_id == project_id).all()
    for d in docs:
        d.project_id = None
    # Written now: the project's delete cascade selects its documents from the
    # database, and an unflushed change would still list these under it.
    session.flush()
    return len(docs)


def resume_all_kinds(session, gate=None) -> dict[str, int]:
    """Boot-time crash resume across ALL kinds. Per-kind isolated — one kind's
    failure can't strand another. Returns {kind: resumed_count}. Never raises."""
    out: dict[str, int] = {}
    for key, vk in VIDEO_KINDS.items():
        try:
            out[key] = vk.service(session, gate=gate).resume_all()
        except Exception as e:  # noqa: BLE001
            log.warning("resume_all failed for video kind '%s' (non-critical): %s", key, e)
            out[key] = 0
    return out


# --- Project templates -------------------------------------------------------
#
# One file format for every kind: a project's reusable text and settings, saved
# from one install and loaded on another. A template carries no media and
# nothing that names the machine or the person it was saved on.

TEMPLATE_FORMAT = "guaardvark-project-template"
TEMPLATE_FORMAT_VERSION = 1
TEMPLATE_FILE_SUFFIX = ".gvtemplate.json"
LONG_TAKE_KIND = "long_take"

# kind -> (label, {field: accepted types}); every field is required.
TEMPLATE_KINDS: dict[str, tuple[str, dict]] = {
    MusicVideo.KIND: ("Music Video", {
        "name": str, "style_prompt": str, "settings": dict, "cuts": list,
    }),
    LONG_TAKE_KIND: ("Long Take", {
        "name": str, "brief": str, "style": str, "duration_s": (int, float),
        "settings": dict, "plan": dict,
    }),
    Production.KIND: ("Film Crew", {
        "name": str, "frame": str, "video_model": str, "script_text": str,
    }),
}
# Fields a kind may carry besides its required ones.
TEMPLATE_OPTIONAL_FIELDS: dict[str, dict] = {
    MusicVideo.KIND: {"song": dict, "continuity": dict},
}
# Text a template cannot be used without.
_TEMPLATE_NEEDS_TEXT = {MusicVideo.KIND: ("style_prompt",), LONG_TAKE_KIND: ("brief",),
                        Production.KIND: ("script_text",)}
_CUT_FIELDS = {"start_s": (int, float), "end_s": (int, float), "section_label": str,
               "prompt": str, "sings": bool, "locked": bool}
_CUT_OPTIONAL_FIELDS = {"energy": (int, float)}
_PLAN_FIELDS = {"move": str, "camera": str, "look": str, "keyframes": list, "motion_notes": list}

# Keys that name something on one machine: a row, a file, a weight, a credential.
_PRIVATE_KEY = re.compile(
    r"(_ids?|_paths?|_dir|_url|_file|_stem)$|^(loras?|lora_paths|image_loras|video_adapters|"
    r"video_text_encoder|source_photos|path|url|host|hostname|user|username)$|"
    r"(api_?key|token|secret|password|credential)", re.I)
# A model weight named in text: a weight file, or a prompt tag that loads one.
_WEIGHT_FILE = re.compile(r"[^\s\"'<>|,;]*\.(?:safetensors|ckpt|pth?|gguf|onnx)\b|<(?:lora|lyco|hypernet)\b[^>]*>|"
                          r"\b(?:lora|lyco|hypernet):[\w.-]+(?::[\d.]+)?", re.I)
_SECRET_TEXT = re.compile(
    r"\b(?:sk[-_][A-Za-z0-9_-]{16,}|hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|Bearer\s+[A-Za-z0-9._-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|[0-9a-f]{32,}|"
    r"(?:api[_-]?key|token|secret|password|passwd)\s*[=:]\s*\S+)", re.I)
# A path on some machine: a home shorthand, a variable, a drive letter or a
# network share (to the end of the line, since their folders hold spaces), a
# path that climbs with "..", a rooted path of two or more parts (with either
# slash), a path under one of the app's own folders, or an unrooted path that
# ends in a file of a kind the app reads or writes.
_PATH_PART = r"[\w.@+-]+(?: [\w.@+-]+){0,2}"
_FILE_KIND = (r"(?:png|jpe?g|webp|gif|bmp|tiff?|mp4|mov|mkv|webm|avi|wav|mp3|flac|m4a|ogg|json|ya?ml|txt|csv|"
              r"py|sh|log|db|sqlite|zip|env)")
_PATH_TEXT = re.compile(
    r"(?<![\w/.\\])(?:~[\w.-]*[/\\][^\s\"'<>|]*|(?:\$\{?\w+\}?|%\w+%)[/\\][^\s\"'<>|]*|"
    r"[A-Za-z]:\\[^\n\"'<>|]*|[A-Za-z]:/[^\s\"'<>|]*|\\\\[\w.-]+\\[^\n\"'<>|]*|//[\w.-]+/[^\s\"'<>|]*|"
    r"(?:\.\.[/\\])+[^\s\"'<>|]*|/(?:" + _PATH_PART + r"/)+[\w.@+-]*|\\(?:[\w.@+-]+\\)+[\w.@+-]*|"
    r"(?:data|outputs?|uploads?|models|logs|backups?)[/\\](?:[\w.@+-]+[/\\])+[\w.@+-]*|"
    r"(?:[\w.@+-]+[/\\])+[\w.@+-]*\." + _FILE_KIND + r"\b)", re.I)
_URL_TEXT = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+|\bwww\.[\w-]+\.[^\s\"'<>]+", re.I)
_ADDRESS_TEXT = re.compile(
    r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?(?![\w.])|\blocalhost:\d{2,5}\b|"
    r"\[[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\](?::\d{2,5})?", re.I)
_EMAIL_TEXT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A row this app made on one machine, named by its id: a take.
_ROW_ID_TEXT = re.compile(r"\bls_[0-9a-f]{12}\b")


def _machine_names() -> list[str]:
    """This machine's host name and the account the app runs as."""
    import getpass
    import socket
    names = []
    for read in (socket.gethostname, getpass.getuser):
        try:
            name = (read() or "").strip()
        except Exception:  # noqa: BLE001 - an unreadable name cannot be in the text either
            name = ""
        if len(name) >= 2 and name.lower() != "localhost":
            names.append(name)
            names.append(name.split(".")[0])
    return list(dict.fromkeys(names))


def _identity_text() -> re.Pattern | None:
    """The host and account names where they identify a machine (``user@host``,
    ``host.local``, ``host:8080``); as plain words in a prompt they stay."""
    names = "|".join(re.escape(n) for n in _machine_names())
    if not names:
        return None
    return re.compile(rf"(?<![\w.-])(?:[\w.-]+@(?:{names})|(?:{names})@[\w.-]+|"
                      rf"(?:{names})(?:(?:\.[a-z0-9-]+)+(?::\d{{2,5}})?|:\d{{2,5}})|(?:{names}):(?=[/\\~])|"
                      rf"(?:{names})(?:[/\\][\w.@+-]+){{2,}}|(?:[\w.@+-]+[/\\])+(?:{names})(?:[/\\][\w.@+-]+)+)"
                      rf"(?![\w-])", re.I)


def _scrub_text(text: str) -> str:
    out = _URL_TEXT.sub("", text)
    out = _WEIGHT_FILE.sub("", out)
    # Before paths: "host:/folder" loses its host with its path, not after it.
    identity = _identity_text()
    if identity:
        out = identity.sub("", out)
    out = _PATH_TEXT.sub("", out)
    out = _EMAIL_TEXT.sub("", out)
    out = _SECRET_TEXT.sub("", out)
    out = _ADDRESS_TEXT.sub("", out)
    out = _ROW_ID_TEXT.sub("", out)
    if identity:
        out = identity.sub("", out)
    return out if out == text else re.sub(r"[ \t]{2,}", " ", out).strip()


def _scrub(value):
    """``value`` without keys that name machine things and with its text cleaned."""
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items() if isinstance(k, str) and not _PRIVATE_KEY.search(k)}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    if isinstance(value, str):
        return _scrub_text(value)
    return value


def template_private_data(template) -> list[str]:
    """Every place a template still names this machine or its owner: absolute
    paths, links, host and account names, keys, row ids and weight files, as
    ``"where: what"`` lines. Empty for a template that is safe to share."""
    found: list[str] = []
    identity = _identity_text()

    def walk(value, where: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                here = f"{where}.{k}" if where else str(k)
                if _PRIVATE_KEY.search(str(k)):
                    found.append(f"{here}: a key that names something on one machine")
                walk(v, here)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                walk(v, f"{where}[{i}]")
        elif isinstance(value, str):
            for what, pattern in (("a model weight", _WEIGHT_FILE), ("a file path", _PATH_TEXT), ("a link", _URL_TEXT),
                                  ("a key", _SECRET_TEXT), ("a network address", _ADDRESS_TEXT),
                                  ("an email address", _EMAIL_TEXT), ("a project id", _ROW_ID_TEXT),
                                  ("a host or account name", identity)):
                if pattern is not None and pattern.search(value):
                    found.append(f"{where}: {what}")

    walk(template, "")
    return found


def build_template(kind: str, fields: dict) -> dict:
    """The template file for one project: the format's header, then ``fields``
    with everything machine-specific taken out. Raises ValueError rather than
    return a file that still holds any."""
    if kind not in TEMPLATE_KINDS:
        raise ValueError(f"unknown template kind {kind!r}")
    from backend.utils.update_state import read_disk_version
    template = {**_scrub(fields), "format": TEMPLATE_FORMAT, "format_version": TEMPLATE_FORMAT_VERSION,
                "kind": kind, "app_version": read_disk_version() or ""}
    left = template_private_data(template)
    if left:
        raise ValueError("The template could not be saved because it would carry private data: " + "; ".join(left[:5]))
    # A file this install could not read back is not handed out as saved.
    _, problem = check_template(template, expect=kind)
    if problem:
        raise ValueError(problem.replace("cannot be used", "could not be saved", 1))
    return template


def template_file_name(name: str) -> str:
    """A file name for a template of the project called ``name``."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name or "").strip("-").lower()[:60]
    return f"{slug or 'project'}{TEMPLATE_FILE_SUFFIX}"


def _type_words(accepted) -> str:
    names = {str: "text", dict: "a group of fields", list: "a list", bool: "true or false", int: "a number", float: "a number"}
    kinds = accepted if isinstance(accepted, tuple) else (accepted,)
    return " or ".join(dict.fromkeys(names[k] for k in kinds))


def _field_problems(data: dict, wanted: dict, where: str = "") -> tuple[list[str], list[str]]:
    missing, wrong = [], []
    for field, accepted in wanted.items():
        value = data.get(field)
        if field not in data or value is None:
            missing.append(f"{where}{field}")
        elif not isinstance(value, accepted) or (isinstance(value, bool) and accepted is not bool):
            wrong.append(f"{where}{field} should be {_type_words(accepted)}")
    return missing, wrong


def check_template(data, expect: str | None = None) -> tuple[dict | None, str | None]:
    """Read a loaded template file: ``(template, None)`` holding only the
    fields this version knows, or ``(None, sentence)`` saying what is wrong
    with the file. ``expect`` is the kind the asking page makes. Nothing is
    created here; a caller checks before it creates."""
    kinds = ", ".join(label for label, _ in TEMPLATE_KINDS.values())
    if not isinstance(data, dict) or data.get("format") != TEMPLATE_FORMAT:
        return None, "This file is not a Guaardvark project template."
    version = data.get("format_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None, "This template does not say which template format it uses (format_version), so it cannot be read."
    if version > TEMPLATE_FORMAT_VERSION:
        return None, (f"This template was saved by a newer Guaardvark (template format {version}; this install "
                      f"reads up to {TEMPLATE_FORMAT_VERSION}). Update Guaardvark, then load it again.")
    kind = data.get("kind")
    if kind not in TEMPLATE_KINDS:
        return None, f"This template is for '{kind}', which this Guaardvark does not know. It reads templates for: {kinds}."
    label, wanted = TEMPLATE_KINDS[kind]
    if expect and kind != expect:
        return None, (f"This is a {label} template. Load it where a new {label} project is started; "
                      f"this page makes {TEMPLATE_KINDS[expect][0]} projects.")
    missing, wrong = _field_problems(data, wanted)
    optional = {k: v for k, v in TEMPLATE_OPTIONAL_FIELDS.get(kind, {}).items() if data.get(k) is not None}
    wrong += _field_problems(data, optional)[1]
    if not missing and not wrong:
        if kind == MusicVideo.KIND:
            for i, cut in enumerate(data["cuts"]):
                if not isinstance(cut, dict):
                    wrong.append(f"cuts[{i}] should be a group of fields")
                    continue
                m, w = _field_problems(cut, _CUT_FIELDS, f"cuts[{i}].")
                given = {k: v for k, v in _CUT_OPTIONAL_FIELDS.items() if cut.get(k) is not None}
                missing, wrong = missing + m, wrong + w + _field_problems(cut, given, f"cuts[{i}].")[1]
        elif kind == LONG_TAKE_KIND:
            m, w = _field_problems(data["plan"], _PLAN_FIELDS, "plan.")
            missing, wrong = missing + m, wrong + w
            for field in ("keyframes", "motion_notes"):
                rows = data["plan"].get(field)
                if isinstance(rows, list) and not all(isinstance(x, str) for x in rows):
                    wrong.append(f"plan.{field} should be a list of text lines")
        missing += [f for f in _TEMPLATE_NEEDS_TEXT[kind] if isinstance(data.get(f), str) and not data[f].strip()
                    and f not in missing]
    if missing or wrong:
        parts = []
        if missing:
            parts.append("it is missing " + ", ".join(missing[:6]) + (" and more" if len(missing) > 6 else ""))
        if wrong:
            parts.append("; ".join(wrong[:6]))
        return None, f"This {label} template cannot be used: " + "; ".join(parts) + "."
    known = {"format", "format_version", "kind", "app_version", *wanted, *TEMPLATE_OPTIONAL_FIELDS.get(kind, {})}
    template = {k: v for k, v in data.items() if k in known}
    # A file edited by hand is held to what a saved one may carry.
    return {**template, **_scrub({k: v for k, v in template.items() if k in wanted or k in optional})}, None
