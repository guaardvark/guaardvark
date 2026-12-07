# backend/services/unified_upload_service.py
# Unified Upload Service
# Handles file uploads with support for both folder-based and project-based uploads

import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

from werkzeug.utils import secure_filename
from flask import current_app

from backend.models import Folder, Document as DBDocument, Client, Project, Website, db
from backend.utils.unified_progress_system import get_unified_progress, ProcessType
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path
from backend.utils.file_kinds import flags_as_code_file, never_read_as_text

logger = logging.getLogger(__name__)


def _is_code_file(filename: str) -> bool:
    """Whether the upload is flagged is_code_file (source, markup, config, markdown)."""
    return flags_as_code_file(filename)


def _is_text_file(filename: str) -> bool:
    """Detect if a file is a text file that should have content stored."""
    text_extensions = {
        # Code files (already covered by _is_code_file)
        '.js', '.jsx', '.ts', '.tsx', '.py', '.java', '.cpp', '.c', '.h', '.cs', 
        '.php', '.rb', '.go', '.rs', '.swift', '.kt', '.scala', '.sh', '.sql',
        '.css', '.scss', '.sass', '.html', '.htm', '.xml', '.json', '.yaml', '.yml',
        '.md', '.markdown', '.vue', '.svelte', '.dart', '.r', '.matlab', '.pl', '.lua',
        # Text documents
        '.txt', '.rtf', '.csv', '.tsv', '.log',
        # Configuration files
        '.ini', '.cfg', '.conf', '.toml', '.properties',
        # Documentation
        '.rst', '.tex', '.asciidoc', '.adoc',
        # Data files
        '.jsonl', '.ndjson', '.xml', '.xsl', '.xslt',
        # Other text formats
        '.diff', '.patch', '.gitignore', '.env'
    }
    
    _, ext = os.path.splitext(filename.lower())
    return ext in text_extensions


def _read_file_content(file_path: str, max_size_mb: int = 100) -> Optional[str]:
    """Read file content safely with increased size limits."""
    try:
        if not os.path.exists(file_path):
            logger.error(f"File does not exist: {file_path}")
            return None
            
        file_size = os.path.getsize(file_path)
        max_size_bytes = max_size_mb * 1024 * 1024  # Convert MB to bytes
        
        if file_size > max_size_bytes:
            logger.warning(f"File {file_path} is too large ({file_size} bytes, limit: {max_size_bytes} bytes) to store content")
            return None
            
        # Try different encodings for better compatibility
        encodings = ['utf-8', 'utf-8-sig', 'latin1', 'cp1252', 'iso-8859-1']
        
        for encoding in encodings:
            try:
                with open(file_path, 'r', encoding=encoding, errors='replace') as f:
                    content = f.read()
                    logger.debug(f"Successfully read file using {encoding} encoding")
                    return content
            except UnicodeDecodeError:
                continue
        
        # If all encodings fail, try binary mode and decode with error replacement
        logger.warning(f"All text encodings failed for {file_path}, using binary mode")
        with open(file_path, 'rb') as f:
            raw_content = f.read()
            content = raw_content.decode('utf-8', errors='replace')
            return content
            
    except (OSError, IOError, UnicodeDecodeError) as e:
        logger.error(f"Failed to read file content from {file_path}: {e}")
        return None


# Statuses of an existing copy that an identical upload may be answered with.
# A copy whose indexing failed or never ran is not reused: the new upload is
# the user's retry and is stored and queued as usual.
_REUSABLE_STATUSES = {"INDEXED", "INDEXING", "PENDING", "STORED", "STORED_TRUNCATED"}


def reuse_duplicates_enabled() -> bool:
    """Whether an upload identical to a file already in the same place is
    answered with that file instead of a second copy. Off by default
    (setting upload_reuse_duplicates, or GUAARDVARK_UPLOAD_REUSE_DUPLICATES)."""
    try:
        from backend.utils.settings_utils import get_setting
        return bool(get_setting("upload_reuse_duplicates", default=False, cast=bool))
    except Exception as e:
        logger.warning(f"Could not read upload_reuse_duplicates: {e}")
        return False


def file_sha256(file_path: str) -> str:
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_same_content(
    upload_folder: str,
    new_file_path: str,
    folder_id: Optional[int],
    project_id: Optional[int] = None,
    client_id: Optional[int] = None,
    website_id: Optional[int] = None,
) -> Optional[DBDocument]:
    """The document already holding exactly this file's bytes in the same
    folder and with the same project, client and website, or None.

    Only rows of the same size are read from disk, so an upload with no
    same-size sibling costs one query. The oldest match wins.
    """
    size = os.path.getsize(new_file_path)
    candidates = (
        DBDocument.query
        .filter(
            DBDocument.folder_id.is_(None) if folder_id is None else DBDocument.folder_id == folder_id,
            DBDocument.size == size,
            DBDocument.project_id.is_(None) if project_id is None else DBDocument.project_id == project_id,
            DBDocument.client_id.is_(None) if client_id is None else DBDocument.client_id == client_id,
            DBDocument.website_id.is_(None) if website_id is None else DBDocument.website_id == website_id,
            DBDocument.index_status.in_(_REUSABLE_STATUSES),
        )
        .order_by(DBDocument.id)
        .all()
    )
    if not candidates:
        return None
    new_real = os.path.realpath(new_file_path)
    new_digest = None
    for candidate in candidates:
        try:
            existing_path = contained_path(upload_folder, candidate.path)
            if os.path.realpath(existing_path) == new_real or not os.path.isfile(existing_path):
                continue
            if os.path.getsize(existing_path) != size:
                continue
            new_digest = new_digest or file_sha256(new_file_path)
            if file_sha256(existing_path) == new_digest:
                return candidate
        except (OSError, ValueError, PathEscapesRoot) as e:
            logger.debug(f"Duplicate check skipped document {candidate.id}: {e}")
    return None


class UnifiedUploadService:
    """Unified service for handling file uploads with all features"""
    
    @staticmethod
    def upload_file(
        file,
        folder_path: Optional[str] = None,
        project_id: Optional[int] = None,
        client_id: Optional[int] = None,
        website_id: Optional[int] = None,
        tags: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        store_content: bool = True,  # Whether to store content in DB for text/code files
        auto_index: bool = True,     # Whether to automatically trigger indexing
        onto_existing_file: bool = False,  # the upload is the file already at that name in uploads
        allow_reuse: bool = True,    # Whether the duplicate check may answer with an existing copy
    ) -> Tuple[DBDocument, Optional[str]]:
        """
        Upload a file with unified handling
        
        Args:
            file: File object from request
            folder_path: Optional folder path (database path like '/002')
            project_id: Optional project ID
            client_id: Optional client ID
            website_id: Optional website ID
            tags: Optional tags string
            metadata: Optional metadata dict
            store_content: Whether to store file content in database (for text/code files)
            auto_index: Whether to automatically trigger indexing
            allow_reuse: With the upload_reuse_duplicates setting on, return the
                document that already holds the same bytes in the same place
                (marked reused_existing) instead of storing a second copy
            
        Returns:
            Tuple of (document, job_id) where job_id is None if auto_index is False
        """
        if not file or not file.filename:
            raise ValueError("No file provided")
        
        # Get upload folder configuration
        upload_folder = current_app.config.get("UPLOAD_FOLDER")
        if not upload_folder:
            raise ValueError("Upload folder not configured")
        
        # Ensure upload directory exists
        os.makedirs(upload_folder, exist_ok=True)

        # Resolve folder + entities FIRST — the filename resolver needs folder_id
        # to know which siblings to compare against, and the entity validation
        # should fail-fast before we touch disk.
        folder_id = None
        if folder_path and folder_path != "/":
            folder = Folder.query.filter_by(path=folder_path).first()
            if not folder:
                raise ValueError(f"Folder not found: {folder_path}")
            folder_id = folder.id

        if client_id and not db.session.get(Client, client_id):
            raise ValueError(f"Client not found: {client_id}")
        if project_id and not db.session.get(Project, project_id):
            raise ValueError(f"Project not found: {project_id}")
        if website_id and not db.session.get(Website, website_id):
            raise ValueError(f"Website not found: {website_id}")

        # Keep the user's filename verbatim; let the collision resolver pick
        # a Files-app-style suffix if a sibling already holds the name. The
        # legacy YYYYMMDD_HHMMSS_ prefix is gone — it created divergence
        # between Document.filename (clean) and basename(Document.path)
        # (timestamped) that broke path resolution for any consumer assuming
        # the two agreed.
        from backend.utils.filename_resolver import resolve_storage_filename
        # A folder drop names each file by its path inside the dropped folder
        # ("service/app.py"); the folder arrives as folder_path, so keep the base
        # name. secure_filename alone would flatten it to "service_app.py".
        original_filename = secure_filename(os.path.basename((file.filename or "").replace("\\", "/")))
        # For database paths like '/002', remove leading slash for filesystem
        folder_path_clean = folder_path.lstrip('/') if folder_path and folder_path != "/" else ""
        # The file is stored under its display name, so the name must be free
        # on disk and as a row's path too, not only among sibling names.
        if onto_existing_file:
            from backend.utils.filename_resolver import resolve_filename
            chosen_filename = resolve_filename(folder_id, original_filename, db.session, DBDocument)
        else:
            chosen_filename = resolve_storage_filename(
                folder_id,
                contained_path(upload_folder, folder_path_clean) if folder_path_clean else upload_folder,
                folder_path_clean,
                original_filename,
                db.session,
                DBDocument,
            )

        # Determine storage path (filesystem path under UPLOAD_FOLDER)
        storage_path = f"{folder_path_clean}/{chosen_filename}" if folder_path_clean else chosen_filename

        # Construct full file path
        file_path = contained_path(upload_folder, storage_path)

        # Create directory if needed
        Path(file_path).parent.mkdir(parents=True, exist_ok=True)

        # Save file first
        file.save(file_path)
        file_size = os.path.getsize(file_path)
        logger.info(f"Saved file to: {file_path} ({file_size} bytes)")

        # A file written onto itself is its own source: removing it as a
        # duplicate would delete the only copy.
        if allow_reuse and not onto_existing_file and reuse_duplicates_enabled():
            existing = find_same_content(
                upload_folder, file_path, folder_id, project_id, client_id, website_id)
            if existing is not None:
                os.remove(file_path)
                logger.info(
                    f"Upload {original_filename!r} has the same content as document {existing.id} "
                    f"({existing.filename}); kept the existing copy")
                # Read by the upload routes to say so in their reply.
                existing.reused_existing = True
                return existing, None

        # Get file size for progress tracking (use actual saved size)
        total_size = file_size

        # Detect file types — chosen_filename keeps the original's extension
        # since the resolver only adds a ' (N)' suffix before the extension.
        is_code = _is_code_file(chosen_filename)
        is_text = _is_text_file(chosen_filename)
        file_ext = '.' + chosen_filename.split('.')[-1].lower() if '.' in chosen_filename else ''
        
        # Create progress tracking
        progress_system = get_unified_progress()
        job_id = None
        
        if auto_index and progress_system:
            job_id = progress_system.create_process(
                ProcessType.INDEXING,
                f"Processing {chosen_filename}",
                {"filename": chosen_filename, "size": total_size, "document_id": None}
            )
            if progress_system and job_id:
                progress_system.update_process(job_id, 10, f"Uploading {chosen_filename}")
        
        # Create document record
        document = DBDocument(
            filename=chosen_filename,
            path=storage_path,
            type=file_ext,
            folder_id=folder_id,
            client_id=client_id,
            project_id=project_id,
            website_id=website_id,
            tags=tags,
            size=file_size,
            index_status="PENDING",
            file_metadata=json.dumps(metadata) if metadata is not None else None,
            is_code_file=is_code,
            indexing_job_id=job_id
        )
        
        db.session.add(document)
        db.session.flush()  # Get ID without committing
        
        # Update progress with document ID
        if progress_system and job_id:
            progress_system.update_process(job_id, 20, f"Uploading {chosen_filename}")
        
        # Store content in database if requested and file is text/code
        if store_content and (is_text or is_code) and not never_read_as_text(file_path):
            try:
                file_content = _read_file_content(file_path)
                if file_content:
                    max_content_size = 200 * 1024 * 1024  # 200MB limit
                    if len(file_content) > max_content_size:
                        truncated_content = file_content[:max_content_size] + f"\n\n[CONTENT TRUNCATED - Original size: {len(file_content)} bytes, showing first {max_content_size} bytes]"
                        document.content = truncated_content
                        document.index_status = "STORED_TRUNCATED"
                        document.error_message = f"File truncated due to size: {len(file_content)} bytes (stored {max_content_size} bytes)"
                        logger.warning(f"File {chosen_filename} truncated for storage")
                    else:
                        document.content = file_content
                        document.index_status = "STORED"
                        logger.info(f"Stored complete content for {'code' if is_code else 'text'} file: {chosen_filename}")
                else:
                    document.index_status = "STORAGE_FAILED"
                    document.error_message = "Failed to read file content"
                    logger.warning(f"Failed to store content for {chosen_filename}")
            except Exception as e:
                document.index_status = "STORAGE_FAILED"
                document.error_message = f"Content storage error: {str(e)}"
                logger.error(f"Error storing content for {chosen_filename}: {e}")
        
        # Commit document
        db.session.commit()
        logger.info(f"Document {document.id} ({chosen_filename}) successfully committed to database")
        
        # Update progress
        if progress_system and job_id:
            progress_system.update_process(job_id, 50, f"Upload complete: {chosen_filename}, starting indexing...")
        
        # Trigger indexing if requested
        if auto_index:
            try:
                from backend.celery_tasks_isolated import index_document_task
                
                # Submit indexing task to Celery directly (no HTTP delay)
                if progress_system and job_id:
                    progress_system.mark_queued(job_id)
                task = index_document_task.apply_async((document.id, job_id), queue='indexing')
                logger.info(f"Submitted indexing task for document {document.id}: {task.id}")
            except Exception as index_err:
                logger.error(f"Failed to trigger indexing for document {document.id}: {index_err}")
                # The upload stands; the row says that nothing is indexing it,
                # as /api/index/<id> does on the same failure, so callers and
                # the resume tick see the truth instead of a queued-looking row.
                try:
                    document.index_status = "ERROR"
                    document.error_message = f"Indexing could not be queued: {index_err}"
                    db.session.commit()
                except Exception as status_err:
                    db.session.rollback()
                    logger.warning(f"Could not record the queue failure on document {document.id}: {status_err}")
                if progress_system and job_id:
                    progress_system.error_process(job_id, f"Indexing trigger failed: {index_err}")
        
        return document, job_id

