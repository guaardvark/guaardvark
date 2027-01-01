# backend/api/files_api.py
# Version 1.0: True file manager API with folder and file operations
# Handles physical file system operations AND database records

import datetime
import json
import logging
import os
import re
import shutil
import uuid
from typing import Optional
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy import false as sa_false, func as sa_func, literal as sa_literal, or_ as sa_or
from sqlalchemy.orm import selectinload

from backend.celery_dispatch import TaskNotStarted
from backend.config import GUAARDVARK_PROJECT_NAME
from backend.models import Folder, Document as DBDocument, Client, Project, Website, db
from backend.services.guarded_code_service import (
    GuardedCodeError,
    browse_repo_path,
    default_repo_root,
    live_repo_analysis_summary,
)
from backend.utils.clock import now_iso
from backend.utils.db_utils import ensure_db_session_cleanup
from backend.utils.response_utils import success_response, error_response
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path

files_bp = Blueprint("files", __name__, url_prefix="/api/files")
logger = logging.getLogger(__name__)


def get_upload_base_path() -> Path:
    """Get the base upload directory path"""
    upload_folder = current_app.config.get("UPLOAD_FOLDER")
    if not upload_folder:
        raise ValueError("UPLOAD_FOLDER not configured")
    return Path(upload_folder)


def ensure_path_is_safe(path: str) -> bool:
    """Ensure path doesn't contain directory traversal attacks
    
    Note: This function validates database folder paths (virtual paths like '/002')
    which may start with '/' but are not filesystem absolute paths.
    """
    if not path or path == "/":
        return True

    # BUG FIX #2: Comprehensive path traversal prevention
    import urllib.parse

    # Decode URL encoding to catch %2e%2e and similar attacks
    decoded_path = urllib.parse.unquote(path)

    # Reject any form of parent directory reference
    if ".." in decoded_path or ".." in path:
        logger.warning(f"Rejected path with parent reference: {path}")
        return False

    # For database paths (virtual folder paths), paths starting with '/' are valid
    # They represent root-level folders in the database, not filesystem absolute paths
    # Examples: '/002', '/My Projects', '/folder/subfolder'
    
    # If path starts with '/', it's a database path - validate differently
    if path.startswith('/') and path != '/':
        # Database path validation: check for dangerous characters
        # Allow alphanumeric, spaces, hyphens, underscores, forward slashes, and dots
        # Reject control characters and filesystem-unsafe characters
        if re.search(r'[<>:"|?*\x00-\x1f]', decoded_path):
            logger.warning(f"Rejected path with invalid characters: {path}")
            return False
        
        # Additional check: ensure it doesn't look like an absolute filesystem path
        # Real filesystem paths on Unix start with /home, /usr, /var, /tmp, /opt, etc.
        # Or on Windows: C:\, D:\, etc.
        path_after_slash = decoded_path.lstrip('/')
        if path_after_slash:
            # Check for Windows drive letters
            if ':' in path_after_slash and len(path_after_slash) > 1 and path_after_slash[1] == ':':
                logger.warning(f"Rejected Windows absolute path: {path}")
                return False
            
            # Check for common Unix filesystem roots (but allow short names like '002')
            # Only reject if it's clearly a filesystem path
            unix_roots = ['home', 'usr', 'var', 'tmp', 'opt', 'etc', 'bin', 'sbin', 'root', 'sys', 'proc', 'dev']
            first_segment = path_after_slash.split('/')[0].lower()
            if first_segment in unix_roots and len(path_after_slash) > len(first_segment) + 1:
                logger.warning(f"Rejected Unix absolute path: {path}")
                return False
        
        # Database path is valid
        return True
    
    # For paths that don't start with '/', validate as filesystem relative paths
    # Remove leading '/' for filesystem validation if present
    path_for_validation = path.lstrip('/')
    decoded_for_validation = decoded_path.lstrip('/')
    
    # Reject actual absolute filesystem paths
    if decoded_for_validation and (os.path.isabs(decoded_for_validation) or os.path.isabs(path_for_validation)):
        logger.warning(f"Rejected absolute filesystem path: {path}")
        return False

    # Validate the final resolved path stays within base
    try:
        contained_path(get_upload_base_path(), path_for_validation)
        return True
    except PathEscapesRoot:
        logger.warning(f"Rejected path outside base: {path}")
        return False
    except Exception as e:
        logger.error(f"Path validation error for {path}: {e}")
        return False


# Characters no file or folder name may carry: the ones Windows refuses plus
# the path separators and control characters. Checked per character; the old
# string form '<>:"/\\|?*\x00-\x1f' made "-" and "x" invalid too, since a
# string is a set of characters, not a range.
_INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')


def has_invalid_name_chars(name: str) -> bool:
    return any(ch in _INVALID_NAME_CHARS or ord(ch) < 32 for ch in name)


# Device names Windows reserves whatever the extension (CON.txt is CON).
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def document_name_problem(name: str):
    """Why a document may not take this name, or None when it may.

    The name is stored and shown, and may be used as a filename by an export
    or a sync to another machine, so it must be a valid filename on every
    platform the product runs on.
    """
    if not name:
        return "Invalid filename"
    if name in (".", ".."):
        return 'A filename cannot be "." or ".."'
    if name.startswith("."):
        return "A filename cannot start with a dot"
    if any(ch in _INVALID_NAME_CHARS for ch in name):
        return 'A filename cannot contain any of < > : " / \\ | ? *'
    if any(ord(ch) < 32 or ord(ch) == 0x7F for ch in name):
        return "A filename cannot contain control characters"
    if name[-1] in ". ":
        return "A filename cannot end with a dot or a space"
    if name.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        return f'"{name.split(".", 1)[0]}" is a reserved device name on Windows'
    if len(name) > 255:
        return "Filename too long (255 characters at most)"
    return None


def get_physical_path(relative_path: str) -> Path:
    """Convert relative path to absolute physical path"""
    base = get_upload_base_path()
    if not relative_path or relative_path == "/":
        return base
    return contained(base, relative_path.lstrip("/"))


# ============================================================================
# FOLDER OPERATIONS
# ============================================================================

def _batch_subfolder_counts(parent_ids):
    """Get subfolder counts for multiple parent folders in a single query"""
    if not parent_ids:
        return {}
    rows = db.session.query(
        Folder.parent_id, sa_func.count(Folder.id)
    ).filter(Folder.parent_id.in_(parent_ids)).group_by(Folder.parent_id).all()
    return {pid: cnt for pid, cnt in rows}


def _batch_document_counts(folder_ids):
    """Get document counts for multiple folders in a single query"""
    if not folder_ids:
        return {}
    rows = db.session.query(
        DBDocument.folder_id, sa_func.count(DBDocument.id)
    ).filter(DBDocument.folder_id.in_(folder_ids)).group_by(DBDocument.folder_id).all()
    return {fid: cnt for fid, cnt in rows}


def _batch_indexed_document_counts(folder_ids):
    """Get count of INDEXED documents per folder in a single query"""
    if not folder_ids:
        return {}
    rows = db.session.query(
        DBDocument.folder_id, sa_func.count(DBDocument.id)
    ).filter(
        DBDocument.folder_id.in_(folder_ids),
        DBDocument.index_status == 'INDEXED'
    ).group_by(DBDocument.folder_id).all()
    return {fid: cnt for fid, cnt in rows}


# Sort column mapping for server-side sorting
_FOLDER_SORT_COLS = {
    "name": Folder.name,
    "date": Folder.updated_at,
}
_DOC_SORT_COLS = {
    "name": DBDocument.filename,
    "date": DBDocument.uploaded_at,
    "size": DBDocument.size,
    "type": DBDocument.type,
}

# File extensions per kind for browse's kinds= filter. "other" is every file
# that is none of the three.
_MEDIA_KIND_EXTS = {
    "image": ("png", "jpg", "jpeg", "webp", "gif", "bmp"),
    "video": ("mp4", "webm", "mov", "mkv"),
    "audio": ("wav", "mp3", "flac", "ogg", "m4a"),
}


def _kind_filter(kinds):
    """A SQL condition matching documents of any of ``kinds``, or None for all."""
    from sqlalchemy import and_, or_
    name = sa_func.lower(DBDocument.filename)
    def of(exts):
        return or_(*[name.like(f"%.{ext}") for ext in exts])
    parts = [of(_MEDIA_KIND_EXTS[k]) for k in kinds if k in _MEDIA_KIND_EXTS]
    if "other" in kinds:
        parts.append(and_(*[~of(exts) for exts in _MEDIA_KIND_EXTS.values()]))
    return or_(*parts) if parts else None


def _media_folder_ids() -> set:
    """Ids of the folders that hold a picture, video or sound somewhere below."""
    media = _kind_filter(_MEDIA_KIND_EXTS)
    holding = {fid for (fid,) in db.session.query(DBDocument.folder_id).filter(media).distinct() if fid}
    if not holding:
        return set()
    paths = {p for (p,) in db.session.query(Folder.path).filter(Folder.id.in_(holding))}
    ancestors = set()
    for path in paths:
        parts = path.split("/")
        ancestors.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return {fid for (fid,) in db.session.query(Folder.id).filter(Folder.path.in_(ancestors))}

LIVE_REPO_PREFIX = "/__repo__"

# File-browser label for the live repo mount; follows the product name so
# white-label distributions read naturally (e.g. "Acme Studio Code").
_REPO_MOUNT_NAME = f"{GUAARDVARK_PROJECT_NAME} Code"


def _live_repo_mount_folder() -> dict:
    root = default_repo_root()
    return {
        "id": "repo:.",
        "name": _REPO_MOUNT_NAME,
        "path": LIVE_REPO_PREFIX,
        "parent_id": None,
        "source_type": "live_repo",
        "relative_path": "",
        "is_repository": True,
        "description": f"Live read-only mount of the configured {GUAARDVARK_PROJECT_NAME} repository.",
        "repo_metadata": {
            "source_type": "live_repo",
            "repo_root": str(root),
            "mount_mode": "read_first_review_apply",
            **live_repo_analysis_summary(root),
        },
        "subfolder_count": 0,
        "document_count": 0,
        "indexed_document_count": 0,
        "created_at": None,
        "updated_at": None,
    }


def _browse_live_repo_folder(folder_path: str) -> dict:
    relative = folder_path[len(LIVE_REPO_PREFIX):].lstrip("/")
    listing = browse_repo_path(relative)
    breadcrumbs = [{"name": "Root", "path": "/"}, {"name": _REPO_MOUNT_NAME, "path": LIVE_REPO_PREFIX}]
    parts = [p for p in relative.split("/") if p]
    accum = LIVE_REPO_PREFIX
    for part in parts:
        accum = f"{accum}/{part}"
        breadcrumbs.append({"name": part, "path": accum})

    listing.update({
        "parent_id": None,
        "breadcrumbs": breadcrumbs,
        "offset": 0,
        "limit": 0,
        "current_folder": {
            **_live_repo_mount_folder(),
            "name": parts[-1] if parts else _REPO_MOUNT_NAME,
            "path": folder_path,
            "relative_path": relative,
        },
    })
    return listing


@files_bp.route("/live-repo/code-map", methods=["GET"])
def live_repo_code_map():
    """
    GET /api/files/live-repo/code-map
    The repository map and import graph of the live repo mount. Built from
    disk on the first request and reused until a source file changes, so it is
    kept out of the browse listing and fetched only when someone asks for it.
    """
    from backend.services.repository_analysis_service import project_code_map

    try:
        data = project_code_map("self", str(default_repo_root()))
    except Exception as e:  # noqa: BLE001 - reported to the caller
        logger.error("Mapping the live repo failed: %s", e, exc_info=True)
        return error_response(f"Could not map the repository: {e}", 500, "CODE_MAP_FAILED")
    return success_response({
        "repository_map": data.get("repository_map") or "",
        "dependency_graph": data.get("dependency_graph") or {},
        "analyzed_at": data.get("analyzed_at"),
        "file_count": data.get("file_count", 0),
    })


@files_bp.route("/browse", methods=["GET"])
@ensure_db_session_cleanup
def browse_folder():
    """
    GET /api/files/browse?path=/My Projects&fields=light&offset=0&limit=200&sort_by=name&sort_dir=asc
    List contents of a folder (both subfolders and files)

    Also: recursive=1 lists every file below the folder and no folders;
    kinds=image,video,audio,other keeps those files; media_only=1 keeps the
    folders holding media and, without kinds, only media files; q= matches
    names and what a file was made from; sort_by=type; fields=media adds the
    media fields (title, prompt, model, duration) to the light fields.
    """
    logger.info("API: Browse folder request")

    try:
        folder_path = request.args.get("path", "").strip()
        fields = request.args.get("fields", "full")
        offset = max(0, int(request.args.get("offset", 0)))
        limit = max(0, int(request.args.get("limit", 0)))  # 0 = unlimited (backward compat)
        sort_by = request.args.get("sort_by", "name")
        sort_dir = request.args.get("sort_dir", "asc")
        use_media = fields == "media"
        use_light = fields == "light" or use_media
        recursive = request.args.get("recursive") in ("1", "true")
        media_only = request.args.get("media_only") in ("1", "true")
        kinds = {k.strip() for k in request.args.get("kinds", "").split(",") if k.strip()}
        if media_only and not kinds:
            kinds = set(_MEDIA_KIND_EXTS)
        search = request.args.get("q", "").strip()[:200]

        # Safety check
        if not ensure_path_is_safe(folder_path):
            return error_response("Invalid path", 400, "INVALID_PATH")

        if folder_path == LIVE_REPO_PREFIX or folder_path.startswith(f"{LIVE_REPO_PREFIX}/"):
            try:
                return success_response(_browse_live_repo_folder(folder_path))
            except GuardedCodeError as e:
                return error_response(str(e), e.status_code, e.code)

        # Resolve folder queries
        if not folder_path or folder_path == "/":
            folder_q = Folder.query.filter_by(parent_id=None)
            doc_q = DBDocument.query.filter_by(folder_id=None)
            parent_id = None
            folder_id_val = None
            breadcrumbs = [{"name": "Root", "path": "/"}]
            resp_path = "/"
        else:
            # Try exact path first, then without leading slash (folder paths are stored without it)
            folder = Folder.query.filter_by(path=folder_path).first()
            if not folder and folder_path.startswith("/"):
                folder = Folder.query.filter_by(path=folder_path.lstrip("/")).first()
            if not folder:
                return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")
            folder_q = folder.subfolders
            doc_q = folder.documents
            parent_id = folder.parent_id
            folder_id_val = folder.id
            # Build breadcrumbs
            breadcrumbs = []
            current = folder
            while current:
                breadcrumbs.insert(0, {"name": current.name, "path": current.path})
                current = current.parent
            breadcrumbs.insert(0, {"name": "Root", "path": "/"})
            resp_path = folder.path

        if recursive:
            if folder_id_val is None:
                doc_q = DBDocument.query
            else:
                below = [fid for (fid,) in db.session.query(Folder.id).filter(
                    Folder.path.startswith(f"{folder.path}/", autoescape=True))]
                doc_q = DBDocument.query.filter(DBDocument.folder_id.in_([folder.id, *below]))
            folder_q = Folder.query.filter(sa_false())
        kind_cond = _kind_filter(kinds) if kinds else None
        if kind_cond is not None:
            doc_q = doc_q.filter(kind_cond)
        if media_only and not recursive:
            folder_q = folder_q.filter(Folder.id.in_(_media_folder_ids()))
        if search:
            pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            folder_q = folder_q.filter(Folder.name.ilike(pattern, escape="\\"))
            doc_q = doc_q.filter(DBDocument.filename.ilike(pattern, escape="\\")
                                 | DBDocument.file_metadata.ilike(pattern, escape="\\"))

        # Get total counts before pagination
        total_folders = folder_q.count()
        total_documents = doc_q.count()

        # Apply server-side sorting
        folder_sort_col = _FOLDER_SORT_COLS.get(sort_by, Folder.name)
        doc_sort_col = _DOC_SORT_COLS.get(sort_by, DBDocument.filename)

        if sort_dir == "desc":
            folder_q = folder_q.order_by(folder_sort_col.desc())
            doc_q = doc_q.order_by(doc_sort_col.desc())
        else:
            folder_q = folder_q.order_by(folder_sort_col.asc())
            doc_q = doc_q.order_by(doc_sort_col.asc())
        if use_light:
            # Light rows carry folder_path; one query for the page's folders,
            # not one per document (a recursive search spans many folders).
            doc_q = doc_q.options(selectinload(DBDocument.folder))

        # Combined pagination: folders come first, then documents
        if limit > 0:
            if offset < total_folders:
                # Start within folders
                folders = folder_q.offset(offset).limit(limit).all()
                remaining = limit - len(folders)
                documents = doc_q.limit(remaining).all() if remaining > 0 else []
            else:
                # Start within documents
                folders = []
                doc_offset = offset - total_folders
                documents = doc_q.offset(doc_offset).limit(limit).all()
            has_more = (offset + limit) < (total_folders + total_documents)
        else:
            # No limit - return all (backward compat)
            folders = folder_q.all()
            documents = doc_q.all()
            has_more = False

        # Serialize
        if use_light:
            folder_dicts = [f.to_dict_light() for f in folders]
            if use_media:
                from backend.services.media_recipe import media_row
                doc_dicts = [media_row(d) for d in documents]
            else:
                doc_dicts = [d.to_dict_light() for d in documents]
            # Inject batch counts
            folder_ids = [f.id for f in folders]
            sub_counts = _batch_subfolder_counts(folder_ids)
            doc_counts = _batch_document_counts(folder_ids)
            indexed_doc_counts = _batch_indexed_document_counts(folder_ids)
            for fd, f in zip(folder_dicts, folders):
                fd["subfolder_count"] = sub_counts.get(f.id, 0)
                fd["document_count"] = doc_counts.get(f.id, 0)
                fd["indexed_document_count"] = indexed_doc_counts.get(f.id, 0)
        else:
            folder_dicts = [f.to_dict() for f in folders]
            doc_dicts = [d.to_dict() for d in documents]

        if (not folder_path or folder_path == "/") and not (recursive or media_only or search):
            folder_dicts = [_live_repo_mount_folder(), *folder_dicts]
            total_folders += 1

        result = {
            "path": resp_path,
            "folders": folder_dicts,
            "documents": doc_dicts,
            "parent_id": parent_id,
            "breadcrumbs": breadcrumbs,
            "total_folders": total_folders,
            "total_documents": total_documents,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
        }
        if folder_id_val is not None:
            result["folder_id"] = folder_id_val
            # Include current folder's full properties for inheritance checks
            result["current_folder"] = folder.to_dict_light() if use_light else folder.to_dict()

        return success_response(result)

    except Exception as e:
        logger.error(f"Error browsing folder: {e}", exc_info=True)
        return error_response("Failed to browse folder", 500, "BROWSE_ERROR")


@files_bp.route("/folder", methods=["POST"])
@ensure_db_session_cleanup
def create_folder():
    """POST /api/files/folder - Create new folder"""
    logger.info("API: Create folder request")
    try:
        data = request.get_json()
        if not data or "name" not in data:
            return error_response("Folder name required", 400, "MISSING_NAME")
        # The name is kept as typed (spaces, accents, any script); only what no
        # filename may hold is refused, with the reason.
        folder_name = data["name"].strip()
        problem = document_name_problem(folder_name)
        if problem:
            return error_response(problem.replace("filename", "folder name").replace("Filename", "Folder name"),
                                  400, "INVALID_NAME")
        parent_path = data.get("parent_path", "").strip()
        if not ensure_path_is_safe(parent_path):
            return error_response("Invalid parent path", 400, "INVALID_PATH")
        parent_folder = None
        parent_id = None
        if parent_path and parent_path != "/":
            parent_folder = Folder.query.filter_by(path=parent_path).first()
            if not parent_folder:
                return error_response("Parent folder not found", 404, "PARENT_NOT_FOUND")
            parent_id = parent_folder.id
            new_path = f"{parent_path}/{folder_name}".lstrip("/")
        else:
            new_path = folder_name
        existing = Folder.query.filter_by(path=new_path).first()
        if existing:
            return error_response("Folder already exists", 409, "FOLDER_EXISTS")
        physical_path = get_physical_path(new_path)
        os.makedirs(physical_path, exist_ok=True)
        logger.info(f"Created physical folder: {physical_path}")
        new_folder = Folder(name=folder_name, path=new_path, parent_id=parent_id)
        db.session.add(new_folder)
        db.session.commit()
        logger.info(f"Created folder: {new_folder.name} at {new_folder.path}")
        return success_response(new_folder.to_dict(), "Folder created successfully", status_code=201)
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error creating folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error creating folder: {e}", exc_info=True)
        return error_response("Failed to create folder", 500, "CREATE_ERROR")


def _update_child_paths(folder: Folder, old_base: str, new_base: str):
    """Batch update paths for all descendants when parent is renamed/moved.
    Uses bulk SQL UPDATE instead of recursive Python iteration. Only the
    leading old_base is swapped: a descendant whose path repeats that name
    further down (A/A/f) keeps the rest of its path."""
    # SQL substr is 1-based, so this starts at the '/' after old_base.
    tail_from = len(old_base) + 1
    for model in (Folder, DBDocument):
        model.query.filter(model.path.startswith(f"{old_base}/", autoescape=True)).update(
            {model.path: sa_literal(new_base) + sa_func.substr(model.path, tail_from)},
            synchronize_session='fetch'
        )


def _busy_batch_under(physical: Path) -> Optional[str]:
    """The id of an image or video batch queued or rendering in ``physical`` or
    below it. Its worker writes to the folder it started with, so that folder
    must not be moved or renamed until it finishes."""
    try:
        from backend.services.generation_history_service import live_batch_dirs
        top = os.path.abspath(physical)
        for batch_id, batch_dir in live_batch_dirs():
            d = os.path.abspath(batch_dir)
            if d == top or d.startswith(top + os.sep):
                return batch_id
    except Exception as e:
        logger.warning(f"Could not check for running batches under {physical}: {e}")
    return None


def _folder_target_taken(old_physical: Path, new_physical: Path) -> bool:
    """True when a directory or file other than ``old_physical`` already sits
    at ``new_physical``. shutil.move would put the folder inside it instead of
    at that path, leaving every row under the folder pointing at nothing.
    A rename that only changes case on a case-insensitive disk is the same
    directory and is not taken."""
    if not old_physical.exists() or not os.path.lexists(new_physical):
        return False
    try:
        return not old_physical.samefile(new_physical)
    except OSError:
        return True


@files_bp.route("/folder/<int:folder_id>", methods=["PUT"])
@ensure_db_session_cleanup
def rename_folder(folder_id):
    """PUT /api/files/folder/:id - Rename folder"""
    logger.info(f"API: Rename folder {folder_id}")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")
        data = request.get_json()
        if not data or "name" not in data:
            return error_response("New name required", 400, "MISSING_NAME")
        new_name = data["name"].strip()
        if not new_name or new_name == folder.name:
            return success_response(folder.to_dict())
        
        if has_invalid_name_chars(new_name):
            return error_response("Folder name contains invalid characters", 400, "INVALID_FILENAME")
        
        if len(new_name) > 255:
            return error_response("Folder name too long", 400, "INVALID_FILENAME")
        old_path = folder.path
        old_physical_path = get_physical_path(old_path)
        busy = _busy_batch_under(old_physical_path)
        if busy:
            return error_response(
                f"{busy} is still queued or rendering in this folder. Rename it when it finishes.",
                409, "BATCH_RUNNING")
        if folder.parent_id:
            parent = db.session.get(Folder, folder.parent_id)
            new_path = f"{parent.path}/{new_name}"
        else:
            new_path = new_name
        new_physical_path = get_physical_path(new_path)
        existing = Folder.query.filter_by(path=new_path).first()
        if existing or _folder_target_taken(old_physical_path, new_physical_path):
            return error_response("Folder with this name already exists", 409, "FOLDER_EXISTS")
        if old_physical_path.exists():
            shutil.move(str(old_physical_path), str(new_physical_path))
            logger.info(f"Renamed physical folder: {old_physical_path} -> {new_physical_path}")
        folder.name = new_name
        folder.path = new_path
        _update_child_paths(folder, old_path, new_path)
        db.session.commit()
        logger.info(f"Renamed folder {folder_id}: {old_path} -> {new_path}")
        return success_response(folder.to_dict())
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error renaming folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error renaming folder: {e}", exc_info=True)
        return error_response("Failed to rename folder", 500, "RENAME_ERROR")


@files_bp.route("/folder/<int:folder_id>/move", methods=["POST"])
@ensure_db_session_cleanup
def move_folder(folder_id):
    """POST /api/files/folder/:id/move - Move folder to a different parent"""
    logger.info(f"API: Move folder {folder_id}")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")

        data = request.get_json()
        if not data or "destination_path" not in data:
            return error_response("Destination path required", 400, "MISSING_DESTINATION")

        dest_path = data["destination_path"].strip()
        if not ensure_path_is_safe(dest_path):
            return error_response("Invalid destination path", 400, "INVALID_PATH")

        # Prevent moving folder into itself
        if dest_path == folder.path:
            return error_response("Cannot move folder into itself", 400, "INVALID_MOVE")

        # Prevent moving folder into its own descendant
        if dest_path.startswith(folder.path + "/"):
            return error_response("Cannot move folder into its own subfolder", 400, "INVALID_MOVE")

        # Resolve destination parent
        dest_folder_id = None
        if dest_path and dest_path != "/":
            dest_folder = Folder.query.filter_by(path=dest_path).first()
            if not dest_folder:
                return error_response("Destination folder not found", 404, "DEST_NOT_FOUND")
            dest_folder_id = dest_folder.id

        # Build new path
        old_path = folder.path
        if dest_path and dest_path != "/":
            new_path = f"{dest_path}/{folder.name}"
        else:
            new_path = folder.name

        # Check for name collision at destination
        existing = Folder.query.filter_by(path=new_path).first()
        if existing and existing.id != folder.id:
            return error_response("A folder with this name already exists at the destination", 409, "FOLDER_EXISTS")

        # Move physical directory
        old_physical_path = get_physical_path(old_path)
        new_physical_path = get_physical_path(new_path)
        busy = _busy_batch_under(old_physical_path)
        if busy:
            return error_response(
                f"{busy} is still queued or rendering in this folder. Move it when it finishes.",
                409, "BATCH_RUNNING")
        if _folder_target_taken(old_physical_path, new_physical_path):
            return error_response("A folder with this name already exists at the destination", 409, "FOLDER_EXISTS")
        if old_physical_path.exists():
            new_physical_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_physical_path), str(new_physical_path))
            logger.info(f"Moved folder: {old_physical_path} -> {new_physical_path}")

        # Update database records
        folder.parent_id = dest_folder_id
        folder.path = new_path
        _update_child_paths(folder, old_path, new_path)
        db.session.commit()

        logger.info(f"Moved folder {folder_id}: {old_path} -> {new_path}")
        return success_response(folder.to_dict())
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error moving folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error moving folder: {e}", exc_info=True)
        return error_response("Failed to move folder", 500, "MOVE_ERROR")


# Folder attributes a duplicate inherits — everything that describes the folder
# rather than identifying it. name/path/parent_id are set by the copy itself.
_COPIED_FOLDER_FIELDS = (
    "is_repository", "description", "repo_metadata",
    "client_id", "project_id", "website_id", "tags", "notes",
)


def _available_folder_name(dest_path: str, name: str) -> str:
    """A folder name free at ``dest_path``, suffixed the way a copy is named."""
    def taken(candidate: str) -> bool:
        path = f"{dest_path}/{candidate}" if dest_path else candidate
        return (
            Folder.query.filter_by(path=path).first() is not None
            or get_physical_path(path).exists()
        )

    if not taken(name):
        return name
    candidate = f"{name} (Copy)"
    n = 2
    while taken(candidate):
        candidate = f"{name} (Copy {n})"
        n += 1
    return candidate


def _copy_folder_tree(folder: Folder, dest_path: str, dest_folder_id, new_name: str) -> Folder:
    """Recreate ``folder`` and everything under it at ``dest_path``.

    Rows are added but not committed: one tree is one transaction, so a failure
    halfway down does not leave half a folder in the database.
    """
    new_path = f"{dest_path}/{new_name}" if dest_path else new_name
    os.makedirs(get_physical_path(new_path), exist_ok=True)

    new_folder = Folder(name=new_name, path=new_path, parent_id=dest_folder_id)
    for field in _COPIED_FOLDER_FIELDS:
        if hasattr(folder, field):
            setattr(new_folder, field, getattr(folder, field))
    db.session.add(new_folder)
    db.session.flush()  # the children need the new id

    for document in folder.documents.all():
        _copy_document_into(document, new_path, new_folder.id)
    for subfolder in folder.subfolders.all():
        _copy_folder_tree(subfolder, new_path, new_folder.id, subfolder.name)
    return new_folder


@files_bp.route("/folder/<int:folder_id>/copy", methods=["POST"])
@ensure_db_session_cleanup
def copy_folder(folder_id):
    """POST /api/files/folder/:id/copy - Deep-copy a folder into another folder

    Body: {"target_folder_id": <int|null>} — null copies into the root.
    """
    logger.info(f"API: Copy folder {folder_id}")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")

        data = request.get_json(silent=True) or {}
        target_folder_id = data.get("target_folder_id")

        dest_path = ""
        if target_folder_id is not None:
            try:
                target_folder_id = int(target_folder_id)
            except (TypeError, ValueError):
                return error_response("Invalid target folder id", 400, "INVALID_TARGET")
            if target_folder_id == folder.id:
                return error_response("Cannot copy folder into itself", 400, "INVALID_COPY")
            target = db.session.get(Folder, target_folder_id)
            if not target:
                return error_response("Destination folder not found", 404, "DEST_NOT_FOUND")
            dest_path = target.path
            # A copy into a descendant would walk into the tree it is writing.
            if dest_path == folder.path or dest_path.startswith(folder.path + "/"):
                return error_response(
                    "Cannot copy folder into its own subfolder", 400, "INVALID_COPY"
                )

        new_folder = _copy_folder_tree(
            folder, dest_path, target_folder_id,
            _available_folder_name(dest_path, folder.name),
        )
        db.session.commit()
        logger.info(f"Copied folder {folder_id} to {new_folder.path} (new id={new_folder.id})")
        # The folder dict the folder POST returns, under a real 201: the
        # sibling routes pass 201 as the *message* argument and answer 200.
        return success_response(new_folder.to_dict(), "Folder copied", 201)
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error copying folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error copying folder: {e}", exc_info=True)
        return error_response("Failed to copy folder", 500, "COPY_ERROR")


def _cascade_properties_to_folder(folder: Folder, properties: dict, stats: dict):
    """Recursively apply properties to all files and subfolders within a folder"""
    # Update all documents in this folder
    documents = folder.documents.all()
    for doc in documents:
        updated = False
        if 'client_id' in properties:
            doc.client_id = properties['client_id']
            updated = True
        if 'project_id' in properties:
            doc.project_id = properties['project_id']
            stats.setdefault('document_ids', []).append(doc.id)
            updated = True
        if 'website_id' in properties:
            doc.website_id = properties['website_id']
            updated = True
        if 'tags' in properties:
            doc.tags = properties['tags']
            updated = True
        if 'notes' in properties:
            doc.notes = properties['notes']
            updated = True
        if updated:
            doc.updated_at = datetime.datetime.now()
            db.session.add(doc)
            stats['files_updated'] += 1

    # Recursively process subfolders — update subfolder properties too
    subfolders = folder.subfolders.all()
    for subfolder in subfolders:
        stats['folders_processed'] += 1
        for key in ('client_id', 'project_id', 'website_id', 'tags', 'notes', 'is_repository'):
            if key in properties and hasattr(subfolder, key):
                setattr(subfolder, key, properties[key])
        subfolder.updated_at = datetime.datetime.now()
        db.session.add(subfolder)
        _cascade_properties_to_folder(subfolder, properties, stats)


@files_bp.route("/folder/<int:folder_id>/link", methods=["PUT"])
@ensure_db_session_cleanup
def link_folder_to_entities(folder_id):
    """PUT /api/files/folder/:id/link - Link folder and cascade properties to all children"""
    logger.info(f"API: Link folder {folder_id} to entities with cascading")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")
        
        data = request.get_json()
        if not data:
            return error_response("No data provided", 400, "NO_DATA")
        
        # Build properties dict from request
        properties = {}
        if "client_id" in data:
            client_id = data["client_id"]
            if client_id and not db.session.get(Client, client_id):
                return error_response("Client not found", 404, "CLIENT_NOT_FOUND")
            properties['client_id'] = client_id
        
        if "project_id" in data:
            project_id = data["project_id"]
            if project_id and not db.session.get(Project, project_id):
                return error_response("Project not found", 404, "PROJECT_NOT_FOUND")
            properties['project_id'] = project_id
        
        if "website_id" in data:
            website_id = data["website_id"]
            if website_id and not db.session.get(Website, website_id):
                return error_response("Website not found", 404, "WEBSITE_NOT_FOUND")
            properties['website_id'] = website_id
        
        if "tags" in data:
            # Convert list to JSON string for storage
            tags = data["tags"]
            if isinstance(tags, list):
                properties['tags'] = json.dumps(tags) if tags else None
            elif isinstance(tags, str):
                properties['tags'] = tags if tags else None
            else:
                properties['tags'] = None
        
        if "notes" in data:
            properties['notes'] = data["notes"] if data["notes"] else None

        if "is_repository" in data:
            properties['is_repository'] = bool(data["is_repository"])

        # Cascade properties to all children
        stats = {
            'files_updated': 0,
            'folders_processed': 0,
        }
        
        # Save properties on the folder itself
        for key, value in properties.items():
            if hasattr(folder, key):
                setattr(folder, key, value)

        cascade = data.get("cascade", True)  # Default to True for folder properties
        if cascade:
            _cascade_properties_to_folder(folder, properties, stats)

        # Update folder's updated_at timestamp
        folder.updated_at = datetime.datetime.now()
        
        db.session.commit()

        # Indexed documents keep the project they were indexed under in their
        # vectors; stamp the new one so the project's chats retrieve them.
        document_ids = stats.pop('document_ids', [])
        if document_ids:
            from backend.services.indexing_service import retag_document_vectors
            stats['vectors_retagged'] = retag_document_vectors(document_ids, properties['project_id'])

        logger.info(f"Updated entity links for folder {folder_id} and cascaded to {stats['files_updated']} files in {stats['folders_processed']} subfolders")
        
        return success_response({
            **folder.to_dict(),
            "cascade_stats": stats
        })
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error linking folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error linking folder: {e}", exc_info=True)
        return error_response("Failed to link folder", 500, "LINK_ERROR")


def _delete_folder_recursive(folder: Folder, deleted_folders: list, deleted_documents: list):
    """Recursively delete a folder and all its subfolders and documents"""
    # First, recursively delete all subfolders
    subfolders = folder.subfolders.all()
    for subfolder in subfolders:
        _delete_folder_recursive(subfolder, deleted_folders, deleted_documents)
    
    # Delete all documents in this folder
    documents = folder.documents.all()
    doc_ids_to_deindex = []
    for document in documents:
        doc_ids_to_deindex.append((document.id, getattr(document, "project_id", None)))
        try:
            _delete_document_file(document)
        except Exception as e:
            logger.warning(f"Failed to delete the file of document {document.id}: {e}")
        db.session.delete(document)
        deleted_documents.append(document.filename)

    # Batch deindex from vector store
    index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
    storage_dir = current_app.config.get("STORAGE_DIR")
    if doc_ids_to_deindex:
        from backend.services.indexing_service import purge_document_vectors
        # Node ids are `doc_<id>_<hash>` per source fragment, so `delete_ref_doc`
        # matched on a bare document id never found anything -- it removed nothing
        # and logged success, leaving deleted documents answering questions.
        # purge_document_vectors does the prefix match the ids actually need. It
        # needs no loaded index, and the project picks the table in per-project mode.
        for ref_doc_id, ref_project_id in doc_ids_to_deindex:
            try:
                _removed = purge_document_vectors(ref_doc_id, ref_project_id)
                logger.info(f"Removed document {ref_doc_id} from vector index ({_removed} chunk(s))")
            except Exception:
                logger.warning(f"Failed to remove doc {ref_doc_id} from index (continuing)")
    if doc_ids_to_deindex and index_instance and storage_dir and hasattr(index_instance, "delete_ref_doc"):
        try:
            index_instance.storage_context.persist(persist_dir=storage_dir)
        except Exception as e:
            logger.warning(f"Failed to persist index after folder deletion: {e}")

    # Delete the physical folder structure
    folder_path = folder.path
    physical_path = get_physical_path(folder_path)
    if physical_path.exists():
        try:
            shutil.rmtree(physical_path)
            logger.info(f"Deleted physical folder: {physical_path}")
        except Exception as e:
            logger.warning(f"Failed to delete physical folder {physical_path}: {e}")
    
    # Delete the folder from database
    folder_name = folder.name
    db.session.delete(folder)
    deleted_folders.append(folder_name)
    logger.info(f"Deleted folder {folder.id}: {folder_name}")


@files_bp.route("/folder/<int:folder_id>", methods=["DELETE"])
@ensure_db_session_cleanup
def delete_folder(folder_id):
    """DELETE /api/files/folder/:id - Delete folder and contents recursively"""
    logger.info(f"API: Delete folder {folder_id} (recursive)")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")
        
        folder_name = folder.name
        deleted_folders = []
        deleted_documents = []
        
        # Recursively delete folder and all its contents
        _delete_folder_recursive(folder, deleted_folders, deleted_documents)
        
        # Commit all deletions
        db.session.commit()
        
        logger.info(f"Successfully deleted folder {folder_id}: {folder_name} with {len(deleted_folders)} subfolders and {len(deleted_documents)} documents")
        return success_response({
            "message": "Folder deleted successfully",
            "folder_id": folder_id,
            "name": folder_name,
            "deleted_subfolders": len(deleted_folders),
            "deleted_documents": len(deleted_documents)
        })
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error deleting folder: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting folder: {e}", exc_info=True)
        return error_response("Failed to delete folder", 500, "DELETE_ERROR")
@files_bp.route("/folder/<int:folder_id>/toggle-repo", methods=["PUT", "POST"])
@ensure_db_session_cleanup
def toggle_repo_status(folder_id):
    """PUT /api/files/folder/:id/toggle-repo - Toggle folder repository status with cascading"""
    logger.info(f"API: Toggle repository status for folder {folder_id}")
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")

        data = request.get_json(silent=True)
        if data and "is_repository" in data:
            folder.is_repository = bool(data["is_repository"])
        else:
            # Toggle if not specified
            folder.is_repository = not folder.is_repository

        # Cascade is_repository to all child folders
        stats = {'files_updated': 0, 'folders_processed': 0}
        _cascade_properties_to_folder(folder, {'is_repository': folder.is_repository}, stats)

        db.session.commit()

        status_msg = "marked as repository" if folder.is_repository else "unmarked as repository"
        logger.info(f"Folder {folder_id} {status_msg} (cascaded to {stats['folders_processed']} subfolders)")

        # Trigger analysis if marked as repository (non-blocking)
        if folder.is_repository:
            try:
                from backend.tasks.repo_analysis_tasks import analyze_repository_task
                analyze_repository_task.delay(folder_id)
            except Exception as task_err:
                logger.warning(f"Could not dispatch repo analysis task: {task_err}")

        return success_response({
            **folder.to_dict(),
            "cascade_stats": stats
        })
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error toggling repo status: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error toggling repo status: {e}", exc_info=True)
        return error_response(f"Failed to toggle repository status: {e}", 500, "TOGGLE_ERROR")


@files_bp.route("/repositories", methods=["GET"])
@ensure_db_session_cleanup
def list_repositories():
    """GET /api/files/repositories - Folders marked as Code Repositories"""
    try:
        repos = Folder.query.filter_by(is_repository=True).all()
        return success_response({
            "repositories": [
                {
                    "id": f.id,
                    "name": f.name,
                    "path": f.path,
                    "has_metadata": bool(f.repo_metadata),
                    "description": (f.description or "")[:200],
                }
                for f in repos
            ]
        })
    except SQLAlchemyError as e:
        logger.error(f"Database error listing repositories: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")


@files_bp.route("/folder/<int:folder_id>/repository", methods=["GET"])
@ensure_db_session_cleanup
def get_repository(folder_id):
    """GET /api/files/folder/:id/repository - Repository metadata and on-disk root"""
    try:
        folder = db.session.get(Folder, folder_id)
        if not folder:
            return error_response("Folder not found", 404, "FOLDER_NOT_FOUND")
        metadata = folder.repo_metadata
        if isinstance(metadata, str) and metadata:
            try:
                metadata = json.loads(metadata)
            except ValueError:
                return error_response("Repository metadata is not valid JSON", 500, "BAD_REPO_METADATA")
        try:
            physical_path = str(get_physical_path(folder.path).resolve())
        except (ValueError, PathEscapesRoot) as e:
            logger.warning(f"Folder {folder_id} has no resolvable location: {e}")
            physical_path = None
        return success_response({
            "id": folder.id,
            "name": folder.name,
            "path": folder.path,
            "is_repository": bool(folder.is_repository),
            "metadata": metadata or None,
            "physical_path": physical_path,
        })
    except SQLAlchemyError as e:
        logger.error(f"Database error reading repository {folder_id}: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")

# ============================================================================
# FILE OPERATIONS
# ============================================================================

@files_bp.route("/upload", methods=["POST"])
@ensure_db_session_cleanup
def upload_file():
    """POST /api/files/upload - Unified upload endpoint supporting folders and projects"""
    logger.info("API: Upload file request")
    try:
        if "file" not in request.files:
            return error_response("No file provided", 400, "NO_FILE")
        file = request.files["file"]
        if file.filename == "":
            return error_response("No file selected", 400, "NO_FILE")
        
        # Get parameters (support both folder-based and project-based uploads)
        folder_path = request.form.get("folder_path", "").strip()
        project_id = request.form.get("project_id", type=int)
        client_id = request.form.get("client_id", type=int)
        website_id = request.form.get("website_id", type=int)
        tags = request.form.get("tags", "")
        metadata_str = request.form.get("metadata", "{}")
        auto_index = request.form.get("auto_index", "true").lower() not in ("false", "0", "no")
        
        # Validate folder_path if provided
        if folder_path and not ensure_path_is_safe(folder_path):
            return error_response("Invalid folder path", 400, "INVALID_PATH")

        # Bulk Import's browser uploads ask for the rules a server-folder
        # import applies (no hidden folders or files, no credential files),
        # checked on the names as sent. Other callers are unaffected.
        if request.form.get("import_rules") == "bulk":
            from backend.utils.path_safety import import_refusal

            relative_path = request.form.get("relative_path", "")
            refusal = import_refusal(file.filename) or (
                import_refusal(relative_path) if relative_path else None)
            if refusal:
                return error_response(refusal, 400, "IMPORT_RULES_REFUSED")

        # Parse metadata
        try:
            metadata = json.loads(metadata_str) if metadata_str else {}
        except json.JSONDecodeError:
            return error_response("Invalid metadata JSON format", 400, "INVALID_METADATA")
        
        # Use unified upload service
        from backend.services.unified_upload_service import UnifiedUploadService
        
        document, job_id = UnifiedUploadService.upload_file(
            file=file,
            folder_path=folder_path if folder_path else None,
            project_id=project_id,
            client_id=client_id,
            website_id=website_id,
            tags=tags if tags else None,
            metadata=metadata,  # Pass metadata dict (can be empty)
            store_content=True,  # Store content for text/code files
            auto_index=auto_index,
        )
        
        response_data = document.to_dict()
        if job_id:
            response_data['job_id'] = job_id
        if getattr(document, "reused_existing", False):
            response_data['reused_existing'] = True
            logger.info(f"Upload matched existing file {document.filename} (ID: {document.id})")
            return success_response(
                response_data, "This file is already here; the existing copy was kept", status_code=200)

        if auto_index:
            # The image is stored and indexed by its name; the page offers the
            # model that reads it and indexes it again once that is installed.
            try:
                from backend.services.image_content_service import image_reading_need
                need = image_reading_need([document.filename])
            except Exception as e:  # noqa: BLE001 - the upload stands either way
                logger.debug(f"Vision model check skipped: {e}")
                need = None
            if need:
                response_data['vision_model_missing'] = {
                    "model": need["model"], "message": need["message"], "document_ids": [document.id],
                }

        logger.info(f"Successfully uploaded file {document.filename} (ID: {document.id})")
        return success_response(response_data, "File uploaded successfully", status_code=201)
        
    except ValueError as e:
        logger.warning(f"Validation error during upload: {e}")
        return error_response(str(e), 400, "VALIDATION_ERROR")
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error uploading file: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error uploading file: {e}", exc_info=True)
        return error_response("Failed to upload file", 500, "UPLOAD_ERROR")


@files_bp.route("/document/<int:doc_id>", methods=["PUT"])
@ensure_db_session_cleanup
def rename_document(doc_id):
    """PUT /api/files/document/:id - Rename document"""
    logger.info(f"API: Rename document {doc_id}")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        data = request.get_json()
        if not data or "filename" not in data:
            return error_response("New filename required", 400, "MISSING_FILENAME")
        new_filename = data["filename"].strip()
        problem = document_name_problem(new_filename)
        if problem:
            return error_response(problem, 400, "INVALID_FILENAME")
        if new_filename == document.filename:
            return success_response(document.to_dict())
        sibling = DBDocument.query.filter(
            DBDocument.id != doc_id,
            DBDocument.folder_id == document.folder_id,
            DBDocument.filename == new_filename,
        ).first()
        if sibling:
            return error_response("A file with this name already exists here", 409, "DOCUMENT_EXISTS")

        # The shown name only. The file on disk and document.path keep their
        # name: chunk metadata (citations), batch thumbnails and
        # batch_metadata.json, and files registered from outside the uploads
        # folder are all keyed by that path.
        document.filename = new_filename
        document.updated_at = datetime.datetime.now()
        db.session.commit()
        logger.info(f"Renamed document {doc_id} to: {new_filename}")
        return success_response(document.to_dict())
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error renaming document: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error renaming document: {e}", exc_info=True)
        return error_response("Failed to rename document", 500, "RENAME_ERROR")


@files_bp.route("/document/<int:doc_id>/move", methods=["POST"])
@ensure_db_session_cleanup
def move_document(doc_id):
    """POST /api/files/document/:id/move - Move document to different folder"""
    logger.info(f"API: Move document {doc_id}")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        data = request.get_json()
        if not data or "destination_path" not in data:
            return error_response("Destination path required", 400, "MISSING_DESTINATION")
        dest_path = data["destination_path"].strip()
        if not ensure_path_is_safe(dest_path):
            return error_response("Invalid destination path", 400, "INVALID_PATH")
        dest_folder_id = None
        if dest_path and dest_path != "/":
            dest_folder = Folder.query.filter_by(path=dest_path).first()
            if not dest_folder:
                return error_response("Destination folder not found", 404, "DEST_NOT_FOUND")
            dest_folder_id = dest_folder.id
        old_path = document.path
        from backend.services.document_path_resolver import file_outside_uploads
        if file_outside_uploads(document) is not None:
            # A generated file kept outside uploads (a text overlay, an editor
            # render) is filed, not relocated: the record keeps naming the
            # file where it is and only changes folder. Rewriting the path to
            # the folder's would leave the record pointing at nothing.
            from backend.utils.filename_resolver import resolve_filename
            document.filename = resolve_filename(
                dest_folder_id, document.filename, db.session, DBDocument, exclude_id=document.id,
            )
            document.folder_id = dest_folder_id
            document.updated_at = datetime.datetime.now()
            db.session.commit()
            logger.info(f"Filed document {doc_id} under {dest_path or '/'}; its file stays at {old_path}")
            return success_response(document.to_dict())
        old_physical_path = get_physical_path(old_path)
        # Apply the resolver against the destination folder — was a silent
        # overwrite before, which is the fastest way to lose a file.
        # Files-app convention: 'name (2).ext' if a sibling already holds
        # the name. exclude_id=document.id so we don't see ourselves as
        # a collision (no-op move into the same folder is fine).
        from backend.utils.filename_resolver import resolve_filename
        resolved_filename = resolve_filename(
            dest_folder_id,
            document.filename,
            db.session,
            DBDocument,
            exclude_id=document.id,
        )
        if dest_path and dest_path != "/":
            new_path = f"{dest_path}/{resolved_filename}"
        else:
            new_path = resolved_filename
        new_physical_path = get_physical_path(new_path)
        # A file can sit on disk under another name than the one shown (a
        # rename changes the shown name only), so a name free among the
        # siblings' shown names may still be another document's file.
        if new_physical_path != old_physical_path and os.path.lexists(new_physical_path):
            from backend.utils.filename_resolver import resolve_storage_filename
            in_folder = dest_path if dest_path and dest_path != "/" else ""
            resolved_filename = resolve_storage_filename(
                dest_folder_id, new_physical_path.parent, in_folder,
                document.filename, db.session, DBDocument,
            )
            new_path = f"{in_folder}/{resolved_filename}" if in_folder else resolved_filename
            new_physical_path = get_physical_path(new_path)
        if old_physical_path.exists():
            new_physical_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_physical_path), str(new_physical_path))
            logger.info(f"Moved file: {old_physical_path} -> {new_physical_path}")
        document.filename = resolved_filename
        document.path = new_path
        document.folder_id = dest_folder_id
        document.updated_at = datetime.datetime.now()
        db.session.commit()
        logger.info(f"Moved document {doc_id} to: {new_path}")
        return success_response(document.to_dict())
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error moving document: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error moving document: {e}", exc_info=True)
        return error_response("Failed to move document", 500, "MOVE_ERROR")


def _copy_document_into(document, dest_path: str, dest_folder_id):
    """Copy one document's file, thumbnail and row into ``dest_path``.

    Returns the new (added, uncommitted) row so a caller copying a whole tree
    commits once.
    """
    old_physical = get_physical_path(document.path)
    physical_filename = Path(document.path).name
    prefix = dest_path.lstrip("/") if dest_path and dest_path != "/" else ""
    new_rel_path = f"{prefix}/{physical_filename}" if prefix else physical_filename

    # Handle name collision
    new_physical = get_physical_path(new_rel_path)
    if new_physical.exists():
        new_filename = f"{old_physical.stem} (Copy){old_physical.suffix}"
        new_rel_path = f"{prefix}/{new_filename}" if prefix else new_filename
        new_physical = get_physical_path(new_rel_path)

    new_physical.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(old_physical), str(new_physical))

    # Also copy thumbnail if it exists
    thumb_name = old_physical.stem + ".jpg"
    thumb_src = old_physical.parent / "thumbnails" / thumb_name
    if thumb_src.exists():
        dest_thumb_dir = new_physical.parent / "thumbnails"
        dest_thumb_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(thumb_src), str(dest_thumb_dir / thumb_name))

    new_doc = DBDocument(
        filename=Path(new_rel_path).name,
        path=new_rel_path,
        type=document.type,
        folder_id=dest_folder_id,
        size=document.size,
        index_status="NOT_INDEXED",
        is_code_file=document.is_code_file,
        file_metadata=document.file_metadata,
        uploaded_at=datetime.datetime.now(),
        updated_at=datetime.datetime.now(),
    )
    db.session.add(new_doc)
    return new_doc


@files_bp.route("/document/<int:doc_id>/copy", methods=["POST"])
@ensure_db_session_cleanup
def copy_document(doc_id):
    """POST /api/files/document/:id/copy - Copy document to a different folder"""
    logger.info(f"API: Copy document {doc_id}")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        data = request.get_json()
        if not data or "destination_path" not in data:
            return error_response("Destination path required", 400, "MISSING_DESTINATION")
        dest_path = data["destination_path"].strip()
        if not ensure_path_is_safe(dest_path):
            return error_response("Invalid destination path", 400, "INVALID_PATH")

        # Resolve destination folder
        dest_folder_id = None
        if dest_path and dest_path != "/":
            dest_folder = Folder.query.filter_by(path=dest_path).first()
            if not dest_folder:
                return error_response("Destination folder not found", 404, "DEST_NOT_FOUND")
            dest_folder_id = dest_folder.id

        new_doc = _copy_document_into(document, dest_path, dest_folder_id)
        new_rel_path = new_doc.path
        db.session.commit()
        logger.info(f"Copied document {doc_id} to {new_rel_path} (new id={new_doc.id})")
        return success_response(new_doc.to_dict(), "Document copied successfully", status_code=201)
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error copying document: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error copying document: {e}", exc_info=True)
        return error_response("Failed to copy document", 500, "COPY_ERROR")


def _delete_document_file(document) -> bool:
    """Remove the file behind a document that is being deleted. True when a
    file was removed.

    A file in uploads is found by the usual join. A generated file kept
    outside uploads is removed only when the record names that exact file and
    no other record does; a record that merely shares a name with a file is
    never grounds to delete it.
    """
    from backend.services.document_path_resolver import file_outside_uploads

    outside = file_outside_uploads(document)
    if outside is None:
        physical_path = get_physical_path(document.path)
        if physical_path.exists() and physical_path.is_file():
            physical_path.unlink()
            logger.info(f"Deleted physical file: {physical_path}")
            return True
        return False
    shared = DBDocument.query.filter(
        DBDocument.path == document.path, DBDocument.id != document.id,
    ).count()
    if shared:
        logger.info(f"Kept {outside}: {shared} other document(s) name the same file")
        return False
    outside.unlink()
    logger.info(f"Deleted physical file outside uploads: {outside}")
    return True


@files_bp.route("/document/<int:doc_id>", methods=["DELETE"])
@ensure_db_session_cleanup
def delete_document(doc_id):
    """DELETE /api/files/document/:id - Delete document"""
    logger.info(f"API: Delete document {doc_id}")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        doc_filename = document.filename
        _delete_document_file(document)
        # Remove from vector index if it was indexed
        index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
        storage_dir = current_app.config.get("STORAGE_DIR")
        try:
            from backend.services.indexing_service import purge_document_vectors
            # Node ids are `doc_<id>_<hash>` per source fragment, so `delete_ref_doc`
            # matched on a bare document id never found anything -- it removed nothing
            # and logged success, leaving deleted documents answering questions.
            # purge_document_vectors does the prefix match the ids actually need, and
            # needs no loaded index.
            _removed = purge_document_vectors(
                document.id, getattr(document, "project_id", None))
            logger.info(f"Removed document {doc_id} from vector index ({_removed} chunk(s))")
        except Exception as index_err:
            logger.warning(f"Failed to remove doc {doc_id} from index (continuing): {index_err}")
        if (index_instance and storage_dir and
                hasattr(index_instance, "delete_ref_doc")):
            try:
                index_instance.storage_context.persist(persist_dir=storage_dir)
            except Exception as persist_err:
                logger.warning(f"Failed to persist index after deletion: {persist_err}")
        db.session.delete(document)
        db.session.commit()
        logger.info(f"Deleted document {doc_id}: {doc_filename}")
        return success_response({"message": "Document deleted successfully", "document_id": doc_id, "filename": doc_filename})
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error deleting document: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error deleting document: {e}", exc_info=True)
        return error_response("Failed to delete document", 500, "DELETE_ERROR")


@files_bp.route("/bulk-delete", methods=["POST"])
@ensure_db_session_cleanup
def bulk_delete():
    """POST /api/files/bulk-delete - Delete multiple folders and/or documents in one call.
    Body: { "items": [ {"type": "folder"|"document", "id": N}, ... ] }
    Returns aggregated results. Deindexes collected at end when possible.
    """
    logger.info("API: Bulk delete request")
    data = request.get_json(silent=True) or {}
    raw_items = data.get("items") or []
    # Also accept convenience arrays
    folder_ids = data.get("folder_ids") or []
    document_ids = data.get("document_ids") or []
    items = list(raw_items)
    for fid in folder_ids:
        items.append({"type": "folder", "id": int(fid)})
    for did in document_ids:
        items.append({"type": "document", "id": int(did)})

    if not items:
        return error_response("No items provided", 400, "NO_ITEMS")

    deleted_folders = []
    deleted_documents = []
    doc_ids_to_deindex = []
    errors = []

    try:
        for item in items:
            typ = (item or {}).get("type")
            iid = (item or {}).get("id")
            if not iid:
                errors.append({"item": item, "error": "missing id"})
                continue
            try:
                if typ == "folder":
                    folder = db.session.get(Folder, int(iid))
                    if not folder:
                        errors.append({"type": "folder", "id": iid, "error": "not found"})
                        continue
                    # Reuse recursive (it does physical + db.delete + per-sub deindex attempts, no commit)
                    _delete_folder_recursive(folder, deleted_folders, deleted_documents)
                    # Collect any docs it may have marked? Recursive already appended names; for deindex we rely on its internal
                elif typ == "document":
                    document = db.session.get(DBDocument, int(iid))
                    if not document:
                        errors.append({"type": "document", "id": iid, "error": "not found"})
                        continue
                    doc_ids_to_deindex.append((document.id, getattr(document, "project_id", None)))
                    try:
                        _delete_document_file(document)
                    except Exception as e:
                        logger.warning(f"Failed to delete the file of document {document.id}: {e}")
                    deleted_documents.append(document.filename)
                    db.session.delete(document)
                else:
                    errors.append({"item": item, "error": "unknown type"})
            except Exception as item_err:
                errors.append({"item": item, "error": str(item_err)})
                logger.warning(f"Bulk delete item failed: {item} -> {item_err}")

        # One commit for the batch
        db.session.commit()

        # Best-effort deindex collected (in addition to any done inside folder recursive)
        index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
        storage_dir = current_app.config.get("STORAGE_DIR")
        if doc_ids_to_deindex:
            from backend.services.indexing_service import purge_document_vectors
            # Same id mismatch as the other delete paths: node ids are
            # `doc_<id>_<hash>`, so a bare document id matched nothing. No loaded
            # index is needed to purge.
            for ref_doc_id, ref_project_id in doc_ids_to_deindex:
                try:
                    _removed = purge_document_vectors(ref_doc_id, ref_project_id)
                    logger.info(f"Bulk: removed document {ref_doc_id} from vector index ({_removed} chunk(s))")
                except Exception:
                    logger.warning(f"Bulk: failed to remove doc {ref_doc_id} from index (continuing)")
        if doc_ids_to_deindex and index_instance and storage_dir and hasattr(index_instance, "delete_ref_doc"):
            try:
                index_instance.storage_context.persist(persist_dir=storage_dir)
            except Exception as pe:
                logger.warning(f"Bulk: failed to persist index after bulk delete: {pe}")

        logger.info(f"Bulk delete complete: folders={len(deleted_folders)}, docs={len(deleted_documents)}, errors={len(errors)}")
        return success_response({
            "message": "Bulk delete completed",
            "deleted_folders": len(deleted_folders),
            "deleted_documents": len(deleted_documents),
            "errors": errors,
            "folder_names": deleted_folders[:10],  # sample
        })
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"DB error in bulk delete: {e}", exc_info=True)
        return error_response("Database error during bulk delete", 500, "DB_ERROR")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in bulk delete: {e}", exc_info=True)
        return error_response("Failed bulk delete", 500, "DELETE_ERROR")


@files_bp.route("/document/<int:doc_id>/link", methods=["PUT"])
@ensure_db_session_cleanup
def link_document_to_entity(doc_id):
    """PUT /api/files/document/:id/link - Link document to entities"""
    logger.info(f"API: Link document {doc_id} to entities")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        data = request.get_json()
        if not data:
            return error_response("No data provided", 400, "NO_DATA")
        if "client_id" in data:
            client_id = data["client_id"]
            if client_id and not db.session.get(Client, client_id):
                return error_response("Client not found", 404, "CLIENT_NOT_FOUND")
            document.client_id = client_id
        if "project_id" in data:
            project_id = data["project_id"]
            if project_id and not db.session.get(Project, project_id):
                return error_response("Project not found", 404, "PROJECT_NOT_FOUND")
            document.project_id = project_id
        if "website_id" in data:
            website_id = data["website_id"]
            if website_id and not db.session.get(Website, website_id):
                return error_response("Website not found", 404, "WEBSITE_NOT_FOUND")
            document.website_id = website_id
        if "tags" in data:
            tags = data["tags"]
            if isinstance(tags, list):
                document.tags = json.dumps(tags) if tags else None
            else:
                document.tags = tags if tags else None
        if "notes" in data:
            document.notes = data["notes"] if data["notes"] else None
        document.updated_at = datetime.datetime.now()
        db.session.commit()
        logger.info(f"Updated entity links for document {doc_id}")
        return success_response(document.to_dict())
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error(f"Database error linking document: {e}", exc_info=True)
        return error_response("Database error", 500, "DB_ERROR")
    except Exception as e:
        logger.error(f"Error linking document: {e}", exc_info=True)
        return error_response("Failed to link document", 500, "LINK_ERROR")


@files_bp.route("/document/<int:doc_id>", methods=["GET"])
def get_document(doc_id):
    """GET /api/files/document/:id - Return one document's full record (incl. parsed metadata).

    Folder listings use to_dict_light for speed; consumers that need the full
    record (audio player modal, file properties, etc.) hit this endpoint to
    pull the heavier fields on demand.
    """
    document = db.session.get(DBDocument, doc_id)
    if not document:
        return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
    return success_response(document.to_dict())


@files_bp.route("/document/<int:doc_id>/download", methods=["GET"])
def download_document(doc_id):
    """GET /api/files/document/:id/download - Download file"""
    logger.info(f"API: Download document {doc_id}")
    try:
        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        # The resolver finds files outside UPLOAD_DIR too (generator output
        # folders) and serves only what lies, symlinks followed, inside the
        # uploads or an output folder.
        from backend.services.document_path_resolver import resolve_document_path
        physical_path = resolve_document_path(document)
        if not physical_path:
            return error_response("File not found on disk", 404, "FILE_NOT_FOUND")
        # Serve inline for media files and PDFs so <video>, <img>, <audio>, and <iframe>
        # tags can play/display them; fall back to attachment for everything else.
        media_exts = {
            '.mp4', '.webm', '.avi', '.mov', '.mkv',                  # video
            '.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg',          # image
            '.wav', '.mp3', '.ogg', '.flac', '.m4a', '.aac', '.opus',  # audio
            '.pdf',
        }
        as_attachment = physical_path.suffix.lower() not in media_exts
        # conditional=True enables Range requests and ETag/Last-Modified 304s.
        # Ranges matter for large PDFs (browsers render page 1 while streaming
        # the rest) and for <video> seeking; without them a 15MB PDF must fully
        # download before anything paints.
        response = send_file(
            physical_path,
            as_attachment=as_attachment,
            download_name=document.filename,
            conditional=True,
        )
        # Disable long-term caching so edited images are served fresh; the
        # conditional ETag still lets unchanged files revalidate as cheap 304s
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response
    except Exception as e:
        logger.error(f"Error downloading document: {e}", exc_info=True)
        return error_response("Failed to download document", 500, "DOWNLOAD_ERROR")


def _thumbnail_dirs(physical: Path) -> list[Path]:
    """Directories that may hold a cached thumbnail for ``physical``, nearest first.

    Uploads, copies (``_copy_document_into``) and the ffmpeg fallback below keep
    ``thumbnails/`` beside the file. The batch image and video generators lay a
    batch out as ``<batch>/images/<file>`` (``<item>/videos/<file>``) with
    ``<batch>/thumbnails/<stem>.jpg`` one level up, so a file in an ``images/``
    or ``videos/`` directory is also looked up there.
    """
    dirs = [physical.parent / "thumbnails"]
    if physical.parent.name in ("images", "videos"):
        dirs.append(physical.parent.parent / "thumbnails")
    return dirs


# Long sides a sized thumbnail is made at; a request is rounded up to one of
# these so each file has at most four cached sizes.
_THUMB_SIZES = (160, 320, 480, 640)
_THUMB_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
_THUMB_VIDEO_EXTS = {".mp4", ".webm", ".avi", ".mov", ".mkv", ".flv", ".wmv", ".m4v"}


def _thumb_size(raw: str) -> Optional[int]:
    try:
        wanted = int(raw)
    except (TypeError, ValueError):
        return None
    if wanted <= 0:
        return None
    return next((s for s in _THUMB_SIZES if s >= wanted), _THUMB_SIZES[-1])


def _thumb_cache_path(source: Path, tag: str) -> Path:
    import hashlib
    from backend.config import CACHE_DIR
    st = source.stat()
    key = hashlib.sha1(
        f"{os.path.abspath(source)}|{st.st_mtime_ns}|{st.st_size}|{tag}".encode()
    ).hexdigest()
    return Path(CACHE_DIR) / "thumbnails" / key[:2] / f"{key}.{'jpg' if tag == 'frame' else 'webp'}"


def _video_frame(physical: Path) -> Optional[Path]:
    """A still of a video: the generator's own thumbnail when there is one,
    else its first frame, extracted once into the thumbnail cache."""
    from backend.services.document_path_resolver import servable_file
    for candidate_dir in _thumbnail_dirs(physical):
        for name in (f"{physical.stem}_thumb.jpg", f"{physical.stem}.jpg"):
            found = servable_file(candidate_dir / name)
            if found is not None:
                return found
    frame = _thumb_cache_path(physical, "frame")
    if frame.is_file():
        return frame
    import subprocess
    frame.parent.mkdir(parents=True, exist_ok=True)
    tmp = frame.with_suffix(f".{uuid.uuid4().hex}.tmp.jpg")
    try:
        subprocess.run(
            ["ffmpeg", "-i", str(physical), "-vf", "select=eq(n\\,0)",
             "-frames:v", "1", "-q:v", "3", "-y", str(tmp)],
            capture_output=True, timeout=15,
        )
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, frame)
            return frame
    except Exception as e:
        logger.warning(f"Failed to take a frame of {physical.name}: {e}")
    finally:
        tmp.unlink(missing_ok=True)
    return None


def _sized_thumbnail(physical: Path, size: int) -> Optional[Path]:
    """A WebP of an image or video at most ``size`` px on its long side, cached
    under data/cache/thumbnails by path, modification time and size. None for
    other kinds of file."""
    ext = physical.suffix.lower()
    if ext in _THUMB_VIDEO_EXTS:
        source = _video_frame(physical)
    elif ext in _THUMB_IMAGE_EXTS:
        source = physical
    else:
        return None
    if source is None:
        return None
    out = _thumb_cache_path(physical, str(size))
    if out.is_file():
        return out
    from PIL import Image, ImageOps
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(f".{uuid.uuid4().hex}.tmp.webp")
    try:
        with Image.open(source) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
            im.save(tmp, "WEBP", quality=80, method=4)
        os.replace(tmp, out)
        return out
    except Exception as e:
        logger.warning(f"Failed to make a thumbnail of {physical.name}: {e}")
        return None
    finally:
        tmp.unlink(missing_ok=True)


@files_bp.route("/thumbnail", methods=["GET"])
def get_thumbnail():
    """GET /api/files/thumbnail - Get thumbnail for a document.

    Two ways to identify the file:
      ?path=<virtual_path>    - legacy. Joins against UPLOAD_BASE. Only
                                works for files inside data/uploads/.
      ?document_id=<int>      - preferred. Routes through
                                resolve_document_path so files outside
                                UPLOAD_BASE (e.g. plugins/comfyui/.../output)
                                are reachable too.

    Looks for a cached thumbnail in a thumbnails/ subdirectory next to
    the source, then in the batch's thumbnails/ one level up (see
    _thumbnail_dirs). Generates one on the fly for video files via ffmpeg.
    Falls back to serving the original file when nothing else hits.

      &size=<px>   - a WebP at most that many px on its long side (rounded up
                     to 160/320/480/640), for images and videos only; other
                     files get 404 instead of the original.
      &v=<stamp>   - the file's modification stamp; the reply may then be
                     cached by the browser for a week.
    """
    from backend.services.document_path_resolver import resolve_document_path, servable_file

    doc_id_arg = request.args.get("document_id", "").strip()
    doc_path = request.args.get("path", "").strip()

    doc_physical: Path | None = None

    if doc_id_arg:
        # The document_id path. Lets us thumbnail anything the resolver
        # can find — including comfyui outputs that the path-based form
        # always 404'd for.
        try:
            doc_id = int(doc_id_arg)
        except ValueError:
            return error_response("document_id must be an integer", 400, "INVALID_DOC_ID")
        doc_row = db.session.get(DBDocument, doc_id)
        if doc_row is None:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
        doc_physical = resolve_document_path(doc_row)
        if doc_physical is None:
            return error_response("File not found", 404, "FILE_NOT_FOUND")
    elif doc_path:
        if not ensure_path_is_safe(doc_path):
            return error_response("Invalid path", 400, "INVALID_PATH")
        base = get_upload_base_path()
        doc_physical = servable_file(contained(base, doc_path.lstrip("/")))
        if doc_physical is None:
            return error_response("File not found", 404, "FILE_NOT_FOUND")
    else:
        return error_response("path or document_id parameter required", 400, "NO_TARGET")

    cache_age = 7 * 86400 if request.args.get("v") else None
    size = _thumb_size(request.args.get("size"))
    if size:
        thumb = _sized_thumbnail(doc_physical, size)
        if thumb is None:
            return error_response("No thumbnail for this file", 404, "NO_THUMBNAIL")
        return send_file(str(thumb), mimetype="image/webp", conditional=True, max_age=cache_age)

    # Look for a cached thumbnail, nearest location first.
    parent_dir = doc_physical.parent
    thumb_dir = parent_dir / "thumbnails"
    thumb_name = doc_physical.stem + ".jpg"
    thumb_path = thumb_dir / thumb_name

    for candidate_dir in _thumbnail_dirs(doc_physical):
        # <stem>_thumb.jpg is the video generators' name for a clip's still.
        for name, mimetype in ((doc_physical.stem + ".jpg", "image/jpeg"),
                               (doc_physical.stem + ".png", "image/png"),
                               (doc_physical.stem + "_thumb.jpg", "image/jpeg")):
            candidate = servable_file(candidate_dir / name)
            if candidate is not None:
                return send_file(str(candidate), mimetype=mimetype, max_age=cache_age)

    # For video files, try to generate a thumbnail on the fly via ffmpeg
    video_exts = {'.mp4', '.webm', '.avi', '.mov', '.mkv', '.flv', '.wmv', '.m4v'}
    # ffmpeg -y writes through a link, so only into a real folder and a new name.
    if (doc_physical.suffix.lower() in video_exts
            and not thumb_dir.is_symlink() and not os.path.lexists(thumb_path)):
        try:
            import subprocess
            thumb_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["ffmpeg", "-i", str(doc_physical), "-vf", "select=eq(n\\,0)",
                 "-frames:v", "1", "-q:v", "2", "-y", str(thumb_path)],
                capture_output=True, timeout=15,
            )
            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                return send_file(str(thumb_path), mimetype="image/jpeg")
        except Exception as e:
            logger.warning(f"Failed to generate video thumbnail: {e}")

    # Fallback: serve the original file (works for images, not ideal for video)
    return send_file(str(doc_physical))


# ============================================================================
# IMAGE EDITING
# ============================================================================

@files_bp.route("/image/edit", methods=["POST"])
def edit_image():
    """POST /api/files/image/edit - Apply edits to an image and save.

    JSON body:
      document_id:  int (required) - document to edit
      operations:   list of operations to apply in order, each is a dict:
        {"type": "rotate", "angle": 90}          - rotate CW by angle degrees
        {"type": "crop", "x": 0, "y": 0, "width": 100, "height": 100, "unit": "px"|"%"}
        {"type": "resize", "width": 800, "height": 600}  - resize (aspect preserved if one is 0)
        {"type": "flip", "direction": "horizontal"|"vertical"}
      picture:      a picture of the Image Edit page to save in the document's place
                    or beside it, instead of the document's own pixels
      save_mode:    "overwrite" | "copy" (default "copy")
      format:       "png" | "jpeg" | "webp" | null (keep original)
      quality:      int 1-100 (for jpeg/webp, default 90)
    """
    try:
        from PIL import Image as PILImage, ImageOps

        data = request.get_json()
        if not data:
            return error_response("JSON body required", 400, "NO_DATA")

        doc_id = data.get("document_id")
        if not doc_id:
            return error_response("document_id required", 400, "NO_DOC_ID")

        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")

        physical_path = get_physical_path(document.path)
        if not physical_path.exists():
            return error_response("File not found on disk", 404, "FILE_NOT_FOUND")

        operations = data.get("operations", [])
        save_mode = data.get("save_mode", "copy")
        out_format = data.get("format")  # None = keep original
        quality = min(max(data.get("quality", 90), 1), 100)

        source_path = physical_path
        if data.get("picture"):
            from backend.api.image_edit_api import _open_picture, full_size_picture
            source_path = full_size_picture(data["picture"])
            if not source_path:
                return error_response("That picture is not one the Image Edit page made.", 404, "PICTURE_NOT_FOUND")

        # Open image
        img = _open_picture(source_path) if data.get("picture") else PILImage.open(str(source_path))
        img = ImageOps.exif_transpose(img)  # Fix orientation from EXIF

        # Apply operations in order
        for op in operations:
            op_type = op.get("type")
            if op_type == "rotate":
                angle = op.get("angle", 0)
                img = img.rotate(-angle, expand=True, resample=PILImage.BICUBIC)
            elif op_type == "crop":
                unit = op.get("unit", "px")
                cx, cy = op.get("x", 0), op.get("y", 0)
                cw, ch = op.get("width", img.width), op.get("height", img.height)
                if unit == "%":
                    cx = int(cx / 100 * img.width)
                    cy = int(cy / 100 * img.height)
                    cw = int(cw / 100 * img.width)
                    ch = int(ch / 100 * img.height)
                else:
                    cx, cy, cw, ch = int(cx), int(cy), int(cw), int(ch)
                # Clamp to image bounds
                cx = max(0, min(cx, img.width - 1))
                cy = max(0, min(cy, img.height - 1))
                cw = max(1, min(cw, img.width - cx))
                ch = max(1, min(ch, img.height - cy))
                img = img.crop((cx, cy, cx + cw, cy + ch))
            elif op_type == "resize":
                rw = op.get("width", 0)
                rh = op.get("height", 0)
                if rw and rh:
                    img = img.resize((int(rw), int(rh)), PILImage.LANCZOS)
                elif rw:
                    ratio = int(rw) / img.width
                    img = img.resize((int(rw), int(img.height * ratio)), PILImage.LANCZOS)
                elif rh:
                    ratio = int(rh) / img.height
                    img = img.resize((int(img.width * ratio), int(rh)), PILImage.LANCZOS)
            elif op_type == "flip":
                direction = op.get("direction", "horizontal")
                if direction == "horizontal":
                    img = img.transpose(PILImage.FLIP_LEFT_RIGHT)
                else:
                    img = img.transpose(PILImage.FLIP_TOP_BOTTOM)

        # Determine output format
        orig_ext = physical_path.suffix.lower().lstrip(".")
        format_map = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp", "gif": "png"}
        target_format = out_format or format_map.get(orig_ext, "png")
        target_ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(target_format, ".png")

        # Convert RGBA to RGB for JPEG
        if target_format == "jpeg" and img.mode in ("RGBA", "LA", "P"):
            bg = PILImage.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if img.mode == "RGBA" else None)
            img = bg

        # Determine save path. A name is taken when a file or a row has it; a
        # sibling is never written over.
        def _name_taken(path: Path, doc_path: str) -> bool:
            return path.exists() or DBDocument.query.filter_by(path=doc_path).first() is not None

        old_path = None
        previous = (document.filename, document.path, document.type, document.size)
        if save_mode == "overwrite":
            out_path = physical_path.with_suffix(target_ext)
            out_doc = document
            if out_path != physical_path:
                # Format changed: the row moves to the new name and the original
                # file goes once the row is committed.
                new_doc_path = str(Path(document.path).with_suffix(target_ext))
                if _name_taken(out_path, new_doc_path):
                    return error_response(
                        f"{out_path.name} already exists in this folder. "
                        "Save as a copy instead, or rename that file first.",
                        409, "NAME_TAKEN",
                    )
                out_doc.filename = physical_path.stem + target_ext
                out_doc.path = new_doc_path
                out_doc.type = target_ext
                old_path = physical_path
        else:
            # Save as copy with _edited suffix
            stem = physical_path.stem
            counter = 1
            while True:
                new_name = f"{stem}_edited{f'_{counter}' if counter > 1 else ''}{target_ext}"
                out_path = physical_path.parent / new_name
                new_doc_path = str(Path(document.path).parent / new_name)
                if not _name_taken(out_path, new_doc_path):
                    break
                counter += 1

            # Create new document record; size is set once the file is written.
            out_doc = DBDocument(
                filename=new_name,
                path=new_doc_path,
                folder_id=document.folder_id,
                type=target_ext,
                index_status="NOT_INDEXED",
                uploaded_at=datetime.datetime.now(),
            )
            db.session.add(out_doc)

        # Write beside the target, commit the row, then move the file into
        # place and drop the original, so a failure at any step leaves the
        # original file and row as they were.
        save_kwargs = {}
        if target_format in ("jpeg", "webp"):
            save_kwargs["quality"] = quality
        if target_format == "png":
            save_kwargs["optimize"] = True
        tmp_path = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp")
        try:
            img.save(str(tmp_path), format=target_format.upper(), **save_kwargs)
            out_doc.size = tmp_path.stat().st_size
            db.session.commit()
        except Exception:
            db.session.rollback()
            tmp_path.unlink(missing_ok=True)
            raise
        try:
            os.replace(tmp_path, out_path)
        except OSError:
            tmp_path.unlink(missing_ok=True)
            if save_mode == "overwrite":
                out_doc.filename, out_doc.path, out_doc.type, out_doc.size = previous
            else:
                db.session.delete(out_doc)
            db.session.commit()
            raise
        if old_path is not None and old_path != out_path and old_path.exists():
            old_path.unlink()

        logger.info(f"Image edited: doc={doc_id}, mode={save_mode}, format={target_format}, path={out_path}")
        return success_response({
            "document_id": out_doc.id,
            "filename": out_doc.filename,
            "path": out_doc.path,
            "file_size": out_doc.size,
            "width": img.width,
            "height": img.height,
        }, "Image saved successfully")

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error editing image: {e}", exc_info=True)
        return error_response(f"Failed to edit image: {str(e)}", 500, "EDIT_ERROR")


@files_bp.route("/image/info/<int:doc_id>", methods=["GET"])
def get_image_info(doc_id):
    """GET /api/files/image/info/:id - Get image dimensions and metadata"""
    try:
        from PIL import Image as PILImage

        document = db.session.get(DBDocument, doc_id)
        if not document:
            return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")

        physical_path = get_physical_path(document.path)
        if not physical_path.exists():
            return error_response("File not found on disk", 404, "FILE_NOT_FOUND")

        with PILImage.open(str(physical_path)) as img:
            width, height = img.size
            mode = img.mode
            fmt = img.format or physical_path.suffix.lstrip(".")

        return success_response({
            "document_id": doc_id,
            "filename": document.filename,
            "width": width,
            "height": height,
            "mode": mode,
            "format": fmt,
            "file_size": document.size,
        })
    except Exception as e:
        logger.error(f"Error getting image info: {e}", exc_info=True)
        return error_response("Failed to get image info", 500, "INFO_ERROR")


# ============================================================================
# SEARCH & UTILITIES
# ============================================================================

@files_bp.route("/search", methods=["GET"])
def search_files():
    """GET /api/files/search?q=invoice - Search files and folders"""
    logger.info("API: Search files request")
    try:
        query = request.args.get("q", "").strip()
        limit = min(request.args.get("limit", 50, type=int), 100)  # Cap at 100
        if not query:
            return error_response("Search query required", 400, "NO_QUERY")

        # BUG FIX #18: Sanitize search query to prevent SQL injection
        # Escape SQL wildcards and limit length
        query = query.replace('%', '\\%').replace('_', '\\_')[:100]

        folders = Folder.query.filter(Folder.name.ilike(f"%{query}%", escape='\\')).limit(limit).all()
        documents = DBDocument.query.filter(DBDocument.filename.ilike(f"%{query}%", escape='\\')).limit(limit).all()
        return success_response({
            "query": query,
            "folders": [f.to_dict() for f in folders],
            "documents": [d.to_dict() for d in documents],
            "total_results": len(folders) + len(documents)
        })
    except Exception as e:
        logger.error(f"Error searching files: {e}", exc_info=True)
        return error_response("Search failed", 500, "SEARCH_ERROR")


# File extensions behind /recent?kind=...
_RECENT_KINDS = {
    "image": (".png", ".jpg", ".jpeg", ".webp", ".gif"),
    "video": (".mp4", ".webm", ".mov", ".mkv", ".m4v"),
}


@files_bp.route("/recent", methods=["GET"])
def get_recent_files():
    """GET /api/files/recent?limit=20&kind=image - Newest files first.

    kind (optional): "image" or "video" keeps only files of that kind, so a
    library full of documents still answers with its latest pictures or clips.
    """
    logger.info("API: Get recent files request")
    try:
        limit = max(1, min(request.args.get("limit", 20, type=int), 500))
        kind = request.args.get("kind", "").strip().lower()
        query = DBDocument.query
        if kind:
            extensions = _RECENT_KINDS.get(kind)
            if extensions is None:
                return error_response("kind must be image or video", 400, "INVALID_KIND")
            name = sa_func.lower(DBDocument.filename)
            query = query.filter(sa_or(*[name.like(f"%{ext}") for ext in extensions]))
        documents = query.order_by(DBDocument.uploaded_at.desc()).limit(limit).all()
        return success_response({"documents": [d.to_dict() for d in documents]})
    except Exception as e:
        logger.error(f"Error getting recent files: {e}", exc_info=True)
        return error_response("Failed to get recent files", 500, "RECENT_ERROR")


# ============================================================================
# BULK IMPORT OPERATIONS
# ============================================================================

# Use Redis for job status storage (shared between Flask and Celery)
import redis
import json as json_lib

try:
    _redis_client = redis.Redis.from_url(os.environ.get('REDIS_URL', 'redis://localhost:6379/0'), decode_responses=True)
    _redis_client.ping()
    logger.info("Connected to Redis for bulk import job storage")
    USE_REDIS = True
except Exception as e:
    logger.warning(f"Redis not available, using in-memory storage: {e}")
    USE_REDIS = False
    _bulk_import_jobs = {}

def get_job_status(job_id):
    """Get job status from Redis or in-memory storage"""
    if USE_REDIS:
        data = _redis_client.get(f"bulk_import_job:{job_id}")
        return json_lib.loads(data) if data else None
    else:
        return _bulk_import_jobs.get(job_id)

def set_job_status(job_id, status_data):
    """Set job status in Redis or in-memory storage"""
    if USE_REDIS:
        _redis_client.setex(
            f"bulk_import_job:{job_id}",
            3600,  # Expire after 1 hour
            json_lib.dumps(status_data)
        )
    else:
        _bulk_import_jobs[job_id] = status_data


@files_bp.route("/bulk-import", methods=["POST"])
@ensure_db_session_cleanup
def start_bulk_import():
    """POST /api/files/bulk-import - Start a bulk import job"""
    logger.info("API: Start bulk import request")
    try:
        data = request.get_json()
        if not data or "source_path" not in data:
            return error_response("source_path is required", 400, "MISSING_SOURCE_PATH")

        source_path = data.get("source_path", "").strip()
        if not source_path:
            return error_response("source_path cannot be empty", 400, "INVALID_SOURCE_PATH")

        # The same folders the picker may browse; the task then walks the
        # resolved path, not the one the request named.
        source_path, refusal = resolve_import_directory(source_path)
        if refusal:
            return error_response(refusal, 403, "PATH_NOT_ALLOWED")
        if not os.path.isdir(source_path):
            return error_response("source_path is not a directory", 400, "INVALID_SOURCE_PATH")

        # Generate a job ID
        import uuid
        job_id = str(uuid.uuid4())

        # Extract parameters. A folder id names one exact folder at any depth;
        # a bare name is found or created at the top level, as before. A name
        # with a slash is a path and must name an existing folder: matched by
        # name it used to create a stray top-level folder called "A/B".
        target_folder_id = data.get("target_folder_id")
        target_folder = (data.get("target_folder") or "").strip() or "Imports"
        if target_folder_id not in (None, ""):
            try:
                target = db.session.get(Folder, int(target_folder_id))
            except (TypeError, ValueError):
                target = None
            if not target:
                return error_response("The folder to import into was not found", 404, "TARGET_NOT_FOUND")
            target_folder_id, target_folder = target.id, target.path
        elif "/" in target_folder:
            stored = target_folder.strip("/")
            target = Folder.query.filter(Folder.path.in_([stored, f"/{stored}"])).first()
            if not target:
                return error_response(f"There is no folder at {target_folder}", 404, "TARGET_NOT_FOUND")
            target_folder_id, target_folder = target.id, target.path
        else:
            target_folder_id = None

        # Store job info
        job_data = {
            "job_id": job_id,
            "status": "queued",
            "message": "Bulk import job queued",
            "progress": 0,
            "stats": {},
            "created_at": now_iso(),
        }
        set_job_status(job_id, job_data)
        project_id = data.get("project_id")
        client_id = data.get("client_id")
        website_id = data.get("website_id")
        reindex_missing = data.get("reindex_missing", True)
        # Copy unless the caller asks to move; a move empties the source folder.
        force_copy = data.get("force_copy", True)
        dry_run = data.get("dry_run", False)

        # Submit to background task via Celery
        try:
            from backend.celery_tasks_isolated import bulk_import_documents_task

            # Update status to processing
            job_data = get_job_status(job_id)
            job_data["status"] = "processing"
            job_data["message"] = "Starting bulk import..."
            set_job_status(job_id, job_data)

            # The folder id goes only when set, so a request naming the folder
            # by name still runs on a worker that predates the keyword.
            options = {"queue": "indexing"}
            if target_folder_id:
                options["kwargs"] = {"target_folder_id": target_folder_id}
            task = bulk_import_documents_task.apply_async(
                args=(
                    job_id,
                    source_path,
                    target_folder,
                    project_id,
                    client_id,
                    website_id,
                    reindex_missing,
                    force_copy,
                    dry_run,
                ),
                **options,
            )

            job_data["celery_task_id"] = task.id
            set_job_status(job_id, job_data)
            logger.info(f"Submitted bulk import task {task.id} for job {job_id}")

        except ImportError:
            # Celery not available, mark as error
            job_data = get_job_status(job_id)
            job_data["status"] = "error"
            job_data["message"] = "Celery worker not available"
            set_job_status(job_id, job_data)
            logger.error("Cannot import bulk_import_documents_task - Celery task not defined")
            return error_response(
                "Bulk import task not available - Celery worker may not be configured",
                503,
                "CELERY_NOT_AVAILABLE"
            )
        except TaskNotStarted as e:
            # Otherwise the job reads "processing" to every status poll.
            job_data = get_job_status(job_id)
            job_data["status"] = "error"
            job_data["message"] = str(e)
            set_job_status(job_id, job_data)
            return error_response(str(e), 503, e.code)

        # Return response in format frontend expects (unwrapped)
        job_data = get_job_status(job_id)
        return jsonify({
            "job_id": job_id,
            "status": job_data["status"],
            "message": "Bulk import started"
        }), 202

    except Exception as e:
        logger.error(f"Error starting bulk import: {e}", exc_info=True)
        return error_response("Failed to start bulk import", 500, "BULK_IMPORT_ERROR")


@files_bp.route("/bulk-import/<job_id>/status", methods=["GET"])
def get_bulk_import_status_endpoint(job_id):
    """GET /api/files/bulk-import/:job_id/status - Get bulk import job status"""
    logger.info(f"API: Get bulk import status for job {job_id}")
    try:
        job_info = get_job_status(job_id)
        if not job_info:
            return jsonify({"error": "Job not found"}), 404

        # Return unwrapped response for frontend compatibility
        return jsonify(job_info), 200

    except Exception as e:
        logger.error(f"Error getting bulk import status: {e}", exc_info=True)
        return jsonify({"error": "Failed to get job status"}), 500


BULK_IMPORT_ROOTS_ENV = "GUAARDVARK_ALLOWED_PATHS"
# Where Linux and macOS mount removable and extra drives; each is a root only
# while it exists on this machine.
DRIVE_MOUNT_ROOTS = ("/media", "/run/media", "/mnt", "/Volumes")
# Under WSL, /mnt holds the Windows drives (/mnt/c is all of C:), so it is not
# a root there; GUAARDVARK_ALLOWED_PATHS adds a Windows folder by name.
WSL_SKIPPED_MOUNT_ROOTS = ("/mnt",)


def _on_wsl() -> bool:
    """True under WSL1 or WSL2, by the marker scripts/platform/detect.sh reads."""
    try:
        with open("/proc/version", encoding="utf-8", errors="replace") as fh:
            return bool(re.search(r"microsoft|wsl", fh.read(), re.IGNORECASE))
    except OSError:
        return False


def bulk_import_roots() -> list:
    """Directories Bulk Import may browse and import from, the home folder first.

    The user's home folder, Guaardvark's uploads folder, the drive mount
    points present on this machine (/media, /run/media, /Volumes, and /mnt
    except under WSL) and the folders in GUAARDVARK_ALLOWED_PATHS
    (colon-separated, the same variable the automation tools honour). The rest
    of the data folder is refused even where the home folder holds it (see
    :func:`_inside_data_folder`). Everything else on the disk, /etc and /
    included, is refused: the route serves every LAN browser once network
    access is on.
    """
    from backend import config

    skipped = WSL_SKIPPED_MOUNT_ROOTS if _on_wsl() else ()
    candidates = [os.path.expanduser("~"), getattr(config, "UPLOAD_DIR", "")]
    candidates += [mount for mount in DRIVE_MOUNT_ROOTS
                   if mount not in skipped and os.path.isdir(mount)]
    candidates += (os.environ.get(BULK_IMPORT_ROOTS_ENV) or "").split(":")
    roots = []
    for candidate in candidates:
        candidate = os.path.expanduser(str(candidate or "").strip())
        if candidate and candidate not in roots:
            roots.append(candidate)
    return roots


def browse_purpose_roots(purpose: str) -> list:
    """Folders a picker may also browse, never import from, for one purpose.
    "training" adds the training datasets folder: the dataset picker opens
    there, and a stock install keeps it inside the data folder."""
    if purpose != "training":
        return []
    try:
        from backend.api.training.routes import training_datasets_dir
    except ImportError:
        return []
    return [str(training_datasets_dir())]


def _with_extra_roots(extra_roots) -> list:
    roots = bulk_import_roots()
    roots += [root for root in extra_roots if root not in roots]
    return roots


def _hidden_below_root(path: str, root: str) -> bool:
    """True when a component of ``path`` below ``root`` starts with a dot
    (~/.ssh, ~/.gnupg, ~/.config, .git)."""
    rel = os.path.relpath(path, root)
    return any(part.startswith(".") for part in rel.split(os.sep) if part not in ("", "."))


def _containing_root(target: str, roots) -> str:
    """The deepest resolved root that contains ``target``, or None. The
    deepest one decides the hidden check, so a root configured under a hidden
    folder (GUAARDVARK_UPLOAD_DIR=~/.local/share/...) works while ~/.local
    itself stays refused."""
    from backend.utils.path_safety import is_within, resolve

    deepest = None
    for root in roots:
        root_real = resolve(root)
        if is_within(target, [root_real]) and (deepest is None or len(root_real) > len(deepest)):
            deepest = root_real
    return deepest


def _inside_data_folder(target: str, root: str) -> bool:
    """True when ``target`` is in Guaardvark's data or backup folder but the
    root that admitted it is not. A stock install keeps both under the home
    folder; importing data/'s docstore.json, index files or config/ would break
    the install, and backups/ holds full copies of it. The uploads folder, and
    a GUAARDVARK_ALLOWED_PATHS folder inside either, are roots of their own and
    stay usable."""
    from backend import config
    from backend.utils.path_safety import is_within, resolve

    for folder in (getattr(config, "STORAGE_DIR", ""), getattr(config, "BACKUP_DIR", "")):
        if not folder:
            continue
        folder_real = resolve(folder)
        if is_within(target, [folder_real]) and not is_within(root, [folder_real]):
            return True
    return False


def display_path(path: str, home: str) -> str:
    """``path`` with the home folder written as ~, for text a person reads."""
    base = home.rstrip("/")
    if path == base:
        return "~"
    return "~" + path[len(base):] if path.startswith(base + "/") else path


def resolve_import_directory(requested: str, extra_roots=()):
    """``(resolved_path, None)`` when ``requested`` is a directory Bulk Import
    may use, else ``(None, reason)``. Symlinks are resolved first, on the path
    and on the roots, so a link inside the home folder cannot point out of it.
    ``extra_roots`` (from :func:`browse_purpose_roots`) widens browsing only;
    the import route never passes it."""
    from backend.utils.path_safety import resolve

    roots = _with_extra_roots(extra_roots)
    home = roots[0]
    target = resolve(requested or home, base=home)
    root = _containing_root(target, roots)
    if root is None:
        named = ["your home folder"] + [display_path(r, home) for r in roots[1:]]
        return None, (
            "Bulk Import can only use folders in " + ", ".join(named)
            + f" ({BULK_IMPORT_ROOTS_ENV} adds more)."
        )
    if _hidden_below_root(target, root):
        return None, "Hidden folders (names starting with a dot) are not imported."
    if _inside_data_folder(target, root):
        return None, "Guaardvark's own data and backup folders are not imported; its uploads folder can be."
    return target, None


@files_bp.route("/browse-server", methods=["GET"])
def browse_server_directory():
    """GET /api/files/browse-server?path=/some/path&include_files=true

    Lists a folder for the Bulk Import page's folder picker. No ``path`` lists
    the home folder. Only folders under :func:`bulk_import_roots` are listed,
    never hidden entries, and never credential files (path_safety.is_sensitive).
    """
    logger.info("API: Browse server directory")
    try:
        from backend.utils.path_safety import is_sensitive

        include_files = request.args.get("include_files", "false").lower() == "true"
        extra = browse_purpose_roots(request.args.get("purpose", ""))
        requested_path, refusal = resolve_import_directory(request.args.get("path", ""), extra)
        roots = _with_extra_roots(extra)
        if refusal:
            # The roots travel with the refusal so the picker can offer them;
            # ``home`` lets it write the home folder as ~ on screen.
            return jsonify({"error": refusal, "code": "PATH_NOT_ALLOWED",
                            "roots": roots, "home": roots[0]}), 403

        if not os.path.exists(requested_path):
            return jsonify({"error": "Path does not exist"}), 404

        if not os.path.isdir(requested_path):
            return jsonify({"error": "Path is not a directory"}), 400

        try:
            entries = os.listdir(requested_path)
            directories = []
            files = []

            for entry in sorted(entries):
                if entry.startswith('.'):
                    continue

                entry_path = os.path.join(requested_path, entry)
                try:
                    stat_info = os.stat(entry_path)
                    if os.path.isdir(entry_path):
                        # A symlink to a folder outside the roots is not
                        # offered; opening it would only be refused.
                        if resolve_import_directory(entry_path, extra)[1]:
                            continue
                        # Count items in directory for preview
                        try:
                            item_count = len([e for e in os.listdir(entry_path) if not e.startswith('.')])
                        except (PermissionError, OSError):
                            item_count = -1  # Permission denied or error

                        directories.append({
                            "name": entry,
                            "item_count": item_count,
                            "modified": stat_info.st_mtime
                        })
                    elif include_files and not is_sensitive(entry):
                        # Get file extension for type identification
                        _, ext = os.path.splitext(entry)
                        files.append({
                            "name": entry,
                            "size": stat_info.st_size,
                            "modified": stat_info.st_mtime,
                            "extension": ext.lower().lstrip('.')
                        })
                except (PermissionError, OSError):
                    # Skip entries we can't access
                    continue

            # The parent is offered only while it is still an allowed folder,
            # so the picker's Up button stops at a root instead of erroring.
            parent = os.path.dirname(requested_path)
            parent_allowed, _ = resolve_import_directory(parent, extra)
            response_data = {
                "path": requested_path,
                "directories": directories,
                "parent_path": parent if parent != requested_path and parent_allowed else None,
                "roots": roots,
                "home": roots[0],
            }

            if include_files:
                response_data["files"] = files
                response_data["total_files"] = len(files)
                response_data["total_directories"] = len(directories)

            return jsonify(response_data), 200

        except PermissionError:
            return jsonify({"error": "Permission denied to read directory"}), 403

    except Exception as e:
        logger.error(f"Error browsing server directory: {e}", exc_info=True)
        return jsonify({"error": "Failed to browse directory"}), 500
