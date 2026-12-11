"""
Output Registration Service
Routes generated files into data/uploads/ with Bates-stamp naming
and creates Folder + Document DB records so they appear in DocumentsPage.

Naming convention:
  Files:   ImageGen_04-02-2026_001.png, VideoGen_04-02-2026_001.mp4
  Batches: ImageBatch_04-02-2026_001/, VideoBatch_04-02-2026_001/
  Sequence resets daily, increments per type.
"""

import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend.config import UPLOAD_DIR
from backend.models import Document as DBDocument, Folder, db
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path

logger = logging.getLogger(__name__)

# The OS-style default folders surfaced in DocumentsPage
DEFAULT_FOLDERS = ["Images", "Videos", "Code", "Audio"]

# Bates prefix per content type
BATES_PREFIXES = {
    "image": "ImageGen",
    "image_batch": "ImageBatch",
    "infographic_batch": "InfographicBatch",
    "video": "VideoGen",
    "video_batch": "VideoBatch",
    "code": "CodeGen",
    "data": "DataGen",
    "audio": "AudioGen",
    "audio_batch": "AudioBatch",
}


_BATCH_PREFIXES = frozenset(v for k, v in BATES_PREFIXES.items() if k.endswith("_batch"))

# A generator batch folder (ImageBatch_..., VideoBatch_...) is the one holding
# this file. People move batch folders into folders of their own from the Files
# and Media pages, so a batch is looked for below its top-level folder too.
BATCH_METADATA_FILE = "batch_metadata.json"
_BATCH_SCAN_DEPTH = 4
_batch_dir_cache: dict = {}


def iter_batch_dirs(root, max_depth: int = _BATCH_SCAN_DEPTH):
    """Every batch folder under ``root``, up to ``max_depth`` levels down, the
    top level first. Batches do not nest, so a batch folder is not entered."""
    level = [Path(root)]
    for _ in range(max_depth):
        next_level = []
        for parent in level:
            try:
                entries = sorted(os.scandir(parent), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                path = Path(entry.path)
                if (path / BATCH_METADATA_FILE).is_file():
                    yield path
                else:
                    next_level.append(path)
        if not next_level:
            return
        level = next_level


def find_batch_dir(root, batch_id: str) -> Optional[Path]:
    """The folder of batch ``batch_id`` under ``root``, wherever it was moved
    to, or None. A batch folder carries its batch id as its name."""
    if not batch_id or batch_id in (".", "..") or "/" in batch_id or "\\" in batch_id:
        return None
    root = Path(root)
    direct = root / batch_id
    if (direct / BATCH_METADATA_FILE).is_file():
        return direct
    cached = _batch_dir_cache.get((str(root), batch_id))
    if cached is not None and (cached / BATCH_METADATA_FILE).is_file():
        return cached
    found = None
    for path in iter_batch_dirs(root):
        _batch_dir_cache[(str(root), path.name)] = path
        if path.name == batch_id and found is None:
            found = path
    if found is None:
        _batch_dir_cache.pop((str(root), batch_id), None)
    return found


def _today_stamp() -> str:
    """MM-DD-YYYY_HHMMSS format for the timestamped Bates stamp."""
    return datetime.now().strftime("%m-%d-%Y_%H%M%S")


def _next_sequence(directory: Path, prefix: str, date_stamp: str) -> int:
    """Scan directory to find the next available sequence number. Batch
    prefixes also count the batch folders moved below it."""
    pattern = re.compile(rf"^{re.escape(prefix)}_.*_(\d{{3}})")
    max_seq = 0
    if directory and directory.exists():
        names = [entry.name for entry in directory.iterdir()]
        if prefix in _BATCH_PREFIXES:
            names += [path.name for path in iter_batch_dirs(directory)]
        for name in names:
            match = pattern.match(name)
            if match:
                max_seq = max(max_seq, int(match.group(1)))
    return max_seq + 1


def bates_name(content_type: str, extension: str = "", parent_dir: Optional[Path] = None) -> str:
    """
    Generate a Bates-stamped filename.

    Args:
        content_type: One of the BATES_PREFIXES keys (image, video, code, etc.)
        extension: File extension including dot (e.g. ".png", ".mp4")
        parent_dir: Directory to scan for existing files to determine sequence number.
                    If None, uses the default folder for this content type.

    Returns:
        Something like "ImageGen_04-02-2026_001.png"
    """
    prefix = BATES_PREFIXES.get(content_type, content_type)
    date_stamp = _today_stamp()

    if parent_dir is None:
        # Guess the folder from content type
        folder_map = {"image": "Images", "image_batch": "Images", "infographic_batch": "Images",
                      "video": "Videos", "video_batch": "Videos", "code": "Code", "data": "Code",
                      "audio": "Audio", "audio_batch": "Audio"}
        folder_name = folder_map.get(content_type, "")
        parent_dir = Path(UPLOAD_DIR) / folder_name

    seq = _next_sequence(parent_dir, prefix, date_stamp)
    return f"{prefix}_{date_stamp}_{seq:03d}{extension}"


def ensure_default_folders():
    """
    Create the default OS-style folders on disk and in the database.
    Safe to call multiple times — skips anything that already exists.
    """
    upload_base = Path(UPLOAD_DIR)
    upload_base.mkdir(parents=True, exist_ok=True)

    for folder_name in DEFAULT_FOLDERS:
        folder_path = upload_base / folder_name
        folder_path.mkdir(parents=True, exist_ok=True)

        # Check if DB record exists
        existing = Folder.query.filter_by(path=folder_name).first()
        if not existing:
            new_folder = Folder(name=folder_name, path=folder_name, parent_id=None)
            db.session.add(new_folder)
            logger.info(f"Created default folder: {folder_name}")

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"Could not create default folders in DB (may already exist): {e}")


def registrable_path(physical_path) -> Optional[Path]:
    """``physical_path`` as a Path when it lives under a directory this install
    owns, else None.

    Sidecars and render tasks register outputs by absolute path; the uploads and
    outputs directories and the install root are the only places those live.
    """
    from backend.config import GUAARDVARK_ROOT, OUTPUT_DIR
    for base in (UPLOAD_DIR, OUTPUT_DIR, GUAARDVARK_ROOT):
        try:
            return contained(base, physical_path)
        except PathEscapesRoot:
            continue
    return None


def _plain_relative_problem(db_path: str) -> Optional[str]:
    """Why ``db_path``, built from caller-supplied folder and file names (a
    sidecar over HTTP included), is not a plain relative path, or None."""
    if "\\" in db_path or "\x00" in db_path:
        return "the folder or file name holds a backslash or a null character"
    parts = db_path.split("/")
    if db_path.startswith("/") or any(part in ("", ".", "..") for part in parts):
        return "the folder or file name is not a plain relative path"
    return None


def _virtual_path_problem(db_path: str, physical: Path) -> Optional[str]:
    """Why a Document.path may not be stored for ``physical``, or None.

    The path is later joined onto the uploads folder and the install root to
    find the file, so it must be a plain relative path, and where one of those
    joins already names a file, that file must be the one being registered.
    """
    from backend.config import GUAARDVARK_ROOT
    problem = _plain_relative_problem(db_path)
    if problem:
        return problem
    for base in (UPLOAD_DIR, GUAARDVARK_ROOT):
        other = Path(base) / db_path
        try:
            if other.is_file() and not other.samefile(physical):
                return "that path already names a different file"
        except OSError:
            return "that path could not be checked"
    return None


def _outside_uploads_path(physical: Path) -> str:
    """Document.path for a file outside the uploads folder: its real location,
    relative to the install root when it lies there, else absolute (an outputs
    folder moved elsewhere). The document path resolver serves both forms."""
    from backend.config import GUAARDVARK_ROOT
    try:
        return physical.relative_to(os.path.abspath(GUAARDVARK_ROOT)).as_posix()
    except ValueError:
        return str(physical)


def output_location_problem(physical_path) -> Optional[str]:
    """Why ``physical_path`` may not be registered from where it lies, or None.

    A file outside the uploads folder is registered by its real location, so
    it must be one the download route will serve: symlinks followed, inside the
    uploads or an output folder (``document_path_resolver.servable_file``).
    """
    from backend.services.document_path_resolver import servable_file
    if servable_file(physical_path) is not None:
        return None
    return "files outside the uploads folder are registered only from an output folder"


def _only_resolves_to(doc: DBDocument, physical: Path) -> bool:
    """Whether ``doc`` resolves to ``physical`` and to no other file."""
    from backend.services.document_path_resolver import resolved_files
    found = resolved_files(doc)
    try:
        return len(found) == 1 and found[0].samefile(physical)
    except OSError:
        return False


def ensure_subfolder(parent_folder_name: str, subfolder_name: str) -> Folder:
    """
    Ensure a subfolder exists under a parent folder (e.g. Images/ImageBatch_04-02-2026_001).
    Creates both the physical directory and DB record.
    Returns the Folder object.
    """
    return _ensure_folder_path(f"{parent_folder_name}/{subfolder_name}")


def ensure_folder_for_dir(physical_dir) -> Optional[Folder]:
    """The Folder record for a directory under the uploads folder, wherever it
    sits (a batch folder that was moved keeps its record). None outside it."""
    try:
        rel = contained(UPLOAD_DIR, physical_dir).relative_to(os.path.abspath(UPLOAD_DIR))
    except (PathEscapesRoot, ValueError):
        return None
    if rel == Path("."):
        return None
    return _ensure_folder_path(rel.as_posix())


def _ensure_folder_path(child_path: str) -> Folder:
    """Directory and Folder record for one path relative to the uploads folder."""
    parent_path, _, name = child_path.rpartition("/")

    # Ensure physical dir
    physical = contained(UPLOAD_DIR, child_path)
    physical.mkdir(parents=True, exist_ok=True)

    # Check if DB record exists
    existing = Folder.query.filter_by(path=child_path).first()
    if existing:
        return existing

    # Get parent folder ID
    parent = Folder.query.filter_by(path=parent_path).first() if parent_path else None
    parent_id = parent.id if parent else None

    new_folder = Folder(name=name, path=child_path, parent_id=parent_id)
    db.session.add(new_folder)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"Could not create subfolder record for {child_path}: {e}")
        # Re-query in case of race condition
        return Folder.query.filter_by(path=child_path).first()

    logger.info(f"Created subfolder: {child_path}")
    return new_folder


def _output_scope(scope: Optional[dict], file_metadata: Optional[dict]):
    """(project_id, client_id, file_metadata) for a new output: the chat's project and that project's
    client, and the chat session in the metadata, so the output can be found by the chat and project it
    was made for. Nothing is recorded while the page store (context_page_store) is off."""
    try:
        from backend.services import page_store

        if not page_store.enabled():
            return None, None, file_metadata
        if not scope:
            from backend.services.agent_tools import current_tool_context

            scope = current_tool_context()
        project_id = scope.get("project_id") if scope else None
        session_id = (scope or {}).get("chat_session_id") or (scope or {}).get("session_id")
        try:
            project_id = int(project_id) if project_id not in (None, "") else None
        except (TypeError, ValueError):
            project_id = None
        client_id = None
        if project_id is not None:
            from backend.models import Project

            project = db.session.get(Project, project_id)
            if project is None:
                project_id = None
            else:
                client_id = project.client_id
        if session_id:
            file_metadata = dict(file_metadata or {}, chat_session_id=str(session_id))
        return project_id, client_id, file_metadata
    except Exception as e:  # noqa: BLE001 - a scope that cannot be read is left out, never a failed save
        logger.debug("output scope not recorded: %s", e)
        return None, None, file_metadata


def register_file(
    physical_path: str,
    folder_name: str,
    filename: Optional[str] = None,
    subfolder_name: Optional[str] = None,
    file_type: Optional[str] = None,
    file_metadata: Optional[dict] = None,
    scope: Optional[dict] = None,
    dated_on_collision: bool = False,
) -> Optional[DBDocument]:
    """
    Register a generated file in the database so DocumentsPage can see it.

    Args:
        physical_path: Absolute path to the file on disk (must already exist)
        folder_name: Top-level folder name (e.g. "Images", "Videos", "Code")
        filename: Display name for the file. If None, uses the file's actual name.
        subfolder_name: Optional subfolder (e.g. "ImageBatch_04-02-2026_001")
        file_type: File extension (e.g. ".png"). Auto-detected if None.
        file_metadata: Optional JSON metadata dict.
        scope: The chat the file was made for: ``chat_session_id`` and ``project_id``. Defaults to the
            running tool call's context. Recorded only while the page store is on (_output_scope).
        dated_on_collision: When a sibling already holds ``filename``, add today's date
            ("Name (2026-12-11).wav") before the usual " (2)" rule. Songs use this.

    Returns:
        The created Document record, or None on failure.
    """
    p = registrable_path(physical_path)
    if p is None:
        logger.warning(f"Refusing to register a file outside the data directories: {physical_path}")
        return None
    if not p.exists():
        logger.warning(f"Cannot register non-existent file: {physical_path}")
        return None

    if filename is None:
        filename = p.name

    if file_type is None:
        file_type = p.suffix.lower()

    # Derive the DB path from the actual physical location relative to UPLOAD_DIR
    # so the download endpoint can find the file where it really lives
    upload_base = Path(UPLOAD_DIR)
    try:
        db_path = str(p.relative_to(upload_base))
        library_path = db_path
    except ValueError:
        # Outside UPLOAD_DIR the row is filed under the folder names given,
        # but its path is the file's real location: a display name shared
        # with another file must not make the two one row.
        if subfolder_name:
            library_path = f"{folder_name}/{subfolder_name}/{filename}"
        else:
            library_path = f"{folder_name}/{filename}"
        db_path = _outside_uploads_path(p)
        problem = output_location_problem(p) or _plain_relative_problem(library_path)
        if not problem and not os.path.isabs(db_path):
            problem = _virtual_path_problem(db_path, p)
        if problem:
            logger.warning(f"Refusing to register {physical_path} as {library_path!r}: {problem}")
            return None

    # Ensure folder record exists. The subfolder is the one the file really
    # sits in: a batch folder moved below its top-level folder keeps its record.
    if subfolder_name:
        folder = None
        parts = Path(library_path).parts[:-1]
        for i in range(len(parts), 0, -1):
            if parts[i - 1] == subfolder_name:
                folder = _ensure_folder_path("/".join(parts[:i]))
                break
        if folder is None:
            folder = ensure_subfolder(folder_name, subfolder_name)
        folder_id = folder.id if folder else None
    else:
        parent = Folder.query.filter_by(path=folder_name).first()
        folder_id = parent.id if parent else None

    # Check for duplicate path (same physical file already registered).
    existing = DBDocument.query.filter_by(path=db_path).first()
    if existing:
        logger.debug(f"Document already registered: {db_path}")
        return existing
    if library_path != db_path:
        # The same file may hold a row filed under its folder-name path.
        legacy = DBDocument.query.filter_by(path=library_path).first()
        if legacy and _only_resolves_to(legacy, p):
            logger.debug(f"Document already registered: {library_path}")
            return legacy

    # File size
    try:
        file_size = p.stat().st_size
    except OSError:
        file_size = None

    import json
    project_id, client_id, file_metadata = _output_scope(scope, file_metadata)
    metadata_str = json.dumps(file_metadata) if file_metadata else None

    # The filename collision resolver picks a name no sibling Document in the
    # folder holds (Files-app convention: `name (2).ext`), backed by the
    # UNIQUE (folder_id, filename) constraint from migration 005. A parallel
    # registration can take the name between the check and the insert, so a
    # refused insert is tried once more.
    from sqlalchemy.exc import IntegrityError
    from backend.utils.filename_resolver import resolve_filename
    if dated_on_collision and DBDocument.query.filter_by(folder_id=folder_id, filename=filename).first():
        stem, suffix = os.path.splitext(filename)
        filename = f"{stem} ({datetime.now():%Y-%m-%d}){suffix}"
    for attempt in (1, 2):
        doc = DBDocument(
            filename=resolve_filename(folder_id, filename, db.session, DBDocument),
            path=db_path,
            type=file_type,
            folder_id=folder_id,
            size=file_size,
            index_status="STORED",
            file_metadata=metadata_str,
            project_id=project_id,
            client_id=client_id,
            uploaded_at=datetime.now(),
        )
        db.session.add(doc)
        try:
            db.session.commit()
            logger.info(f"Registered output: {db_path} (doc id={doc.id})")
            return doc
        except IntegrityError as e:
            db.session.rollback()
            existing = DBDocument.query.filter_by(path=db_path).first()
            if existing:
                return existing
            if attempt == 2:
                logger.error(f"Failed to register file {db_path}: {e}")
                return None
        except Exception as e:
            db.session.rollback()
            logger.error(f"Failed to register file {db_path}: {e}")
            return None


def get_output_dir(folder_name: str, subfolder_name: Optional[str] = None) -> Path:
    """
    Get the physical output directory path under data/uploads/.
    Creates the directory if it doesn't exist.
    """
    if subfolder_name:
        path = Path(UPLOAD_DIR) / folder_name / subfolder_name
    else:
        path = Path(UPLOAD_DIR) / folder_name
    path.mkdir(parents=True, exist_ok=True)
    return path
