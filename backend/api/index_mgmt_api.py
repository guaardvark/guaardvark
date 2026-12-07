# backend/api/index_mgmt_api.py
# Extracted from meta_api for index management endpoints

import json
import logging

from backend.utils.clock import iso_local
import os
import shutil

from flask import Blueprint, current_app, jsonify, request

try:
    from llama_index.core import Settings
    from llama_index.core.storage.docstore import SimpleDocumentStore
    from llama_index.core.storage.index_store import SimpleIndexStore

    llama_index_available = True
except Exception:
    Settings = SimpleDocumentStore = SimpleIndexStore = None
    llama_index_available = False

try:
    from backend.models import Document, db
    from backend.services.indexing_service import \
        get_or_create_index as initialize_llama_index_from_service
except Exception:
    db = Document = initialize_llama_index_from_service = None

index_mgmt_bp = Blueprint("index_mgmt_api", __name__, url_prefix="/api/meta")
logger = logging.getLogger(__name__)


@index_mgmt_bp.route("/index-info", methods=["GET"])
def get_index_info():
    """Return basic statistics about the current vector index."""
    logger.info("API: Received GET /api/meta/index-info request")

    if not llama_index_available:
        return jsonify({"error": "LlamaIndex unavailable"}), 503

    storage_dir = current_app.config.get("STORAGE_DIR")
    if not storage_dir:
        return jsonify({"error": "STORAGE_DIR not configured"}), 500

    docstore_path = os.path.join(storage_dir, "docstore.json")
    chunk_count = 0
    last_rebuilt = None

    if os.path.exists(docstore_path):
        try:
            with open(docstore_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                docs_obj = data.get("docs")
                if not docs_obj and isinstance(data.get("docstore"), dict):
                    docs_obj = data["docstore"].get("docs")
                if isinstance(docs_obj, dict):
                    chunk_count = len(docs_obj)
            last_rebuilt = os.path.getmtime(docstore_path)
        except Exception as e:
            logger.error(f"Index info: Error reading docstore.json: {e}", exc_info=True)

    # With pgvector the vectors live in the database and docstore.json is never
    # filled, so it read 0 however much was indexed: count the vector table.
    summary_count = None
    document_count = None
    count_source = "docstore"
    try:
        from backend.services.indexing_service import vector_store_stats
        stats = vector_store_stats()
        if stats.get("backend") == "pgvector":
            count_source = "vector_table"
            chunk_count = int(stats.get("chunks", 0)) if stats.get("exists") else 0
            summary_count = int(stats.get("summaries", 0)) if stats.get("exists") else 0
            document_count = int(stats.get("documents", 0)) if stats.get("exists") else 0
            if stats.get("error"):
                count_source = "vector_table_unreadable"
                chunk_count = None
    except Exception as e:
        logger.warning(f"Index info: could not count the vector table: {e}")

    # ==========================================================================
    # PROTECTED CODE - DO NOT MODIFY WITHOUT EXPLICIT PERMISSION
    # --------------------------------------------------------------------------
    # This embedding model detection logic supports RouterEmbeddingAdapter and
    # OllamaEmbedding. It displays the actual Ollama model name on SettingsPage.
    # Do NOT change this to show SimpleTextEmbedding or similar fallbacks.
    # Changes require direct permission from the project owner.
    #
    # Last verified working: 2026-01-31
    # ==========================================================================

    # Try to get embedding model from app config first, then Settings
    embed_model = None
    try:
        embed_model = current_app.config.get("LLAMA_INDEX_EMBED_MODEL")
    except Exception:
        pass
    
    if not embed_model:
        try:
            from llama_index.core import Settings as LISettings
            embed_model = getattr(LISettings, "embed_model", None)
        except Exception as e:
            logger.warning(f"Could not access Settings.embed_model: {e}")
    
    model_name = "Unknown"
    if embed_model is not None:
        # Try multiple ways to get the model name from OllamaEmbedding
        try:
            class_name = type(embed_model).__name__
            logger.debug(f"Attempting to extract model name from {class_name}")
            
            # OllamaEmbedding stores model_name as a direct attribute
            model_name = getattr(embed_model, "model_name", None)
            # Guard against property descriptors or non-string values
            if model_name is not None and not isinstance(model_name, str):
                model_name = None

            # If not found, try private attribute or instance variables
            if not model_name:
                # Check all attributes that might contain the model name
                attrs_to_check = ["_model_name", "model", "_model", "base_model"]
                for attr in attrs_to_check:
                    value = getattr(embed_model, attr, None)
                    if value and isinstance(value, str):
                        model_name = value
                        logger.debug(f"Found model name in attribute '{attr}': {model_name}")
                        break
            
            # If still not found, inspect __dict__ for model-related keys
            if not model_name and hasattr(embed_model, "__dict__"):
                for key, value in embed_model.__dict__.items():
                    if ("model" in key.lower() and value and isinstance(value, str) and 
                        key != "__class__" and not key.startswith("__")):
                        model_name = value
                        logger.debug(f"Found model name in __dict__['{key}']: {model_name}")
                        break
            
            # If still not found and it's OllamaEmbedding or RouterEmbeddingAdapter, use VRAM-aware selection
            embedding_adapter_classes = ["OllamaEmbedding", "RouterEmbeddingAdapter"]
            if (not model_name or model_name in ["OllamaEmbedding", "SimpleTextEmbedding", "FallbackEmbedding", "RouterEmbeddingAdapter"]) and class_name in embedding_adapter_classes:
                try:
                    from backend.config import get_active_embedding_model
                    model_name = get_active_embedding_model()
                    logger.info(f"Detected embedding model via VRAM-aware selection: {model_name}")
                except Exception as api_error:
                    logger.debug(f"Could not determine embedding model: {api_error}")
            
            # Final fallback
            if not model_name or model_name in ["OllamaEmbedding", "SimpleTextEmbedding", "FallbackEmbedding", "RouterEmbeddingAdapter"]:
                if class_name in ["OllamaEmbedding", "RouterEmbeddingAdapter"]:
                    # Try to get from config as last resort
                    try:
                        from backend.config import get_active_embedding_model
                        model_name = get_active_embedding_model()
                    except Exception:
                        model_name = f"{class_name} (model name unavailable)"
                else:
                    model_name = class_name
                    
            logger.info(f"Final embedding model name: {model_name} (from {class_name})")
        except Exception as e:
            logger.warning(f"Error extracting embedding model name: {e}", exc_info=True)
            model_name = type(embed_model).__name__ if embed_model else "Unknown"
    else:
        logger.warning("Embedding model not found in app config or Settings")

    return (
        jsonify(
            {
                "chunk_count": chunk_count,
                "summary_count": summary_count,
                "document_count": document_count,
                "count_source": count_source,
                "embedding_model": model_name,
                "last_rebuilt": last_rebuilt,
            }
        ),
        200,
    )


@index_mgmt_bp.route("/reset-index", methods=["POST"])
def reset_index():
    logger.info("API: Received POST /api/meta/reset-index request")
    return _reset_index_storage(requeue=True)


def _reset_index_storage(requeue: bool):
    """Clear the index and its vectors; (response, status).

    The documents that were indexed lose their vectors, so they are queued to
    be indexed again (``requeue``) or left PENDING for a caller that indexes
    them itself. No other row changes status: generated media stay STORED.
    """
    if not (
        llama_index_available
        and SimpleDocumentStore
        and SimpleIndexStore
        and initialize_llama_index_from_service
    ):
        logger.error("Core components unavailable for index reset.")
        return jsonify({"error": "Core components unavailable for index reset."}), 503

    storage_dir = current_app.config.get("STORAGE_DIR")
    if not storage_dir:
        logger.error("STORAGE_DIR not configured.")
        return jsonify({"error": "STORAGE_DIR not configured."}), 500

    abs_storage_dir = os.path.abspath(storage_dir)
    logger.warning(
        f"Reset Index: Attempting to clear only index files from: {abs_storage_dir}"
    )
    
    # Define index-related files to delete (preserve database, uploads, outputs, cache, etc.)
    index_files_to_delete = [
        "docstore.json",
        "index_store.json",
        "graph_store.json",
        "default__vector_store.json",
    ]
    
    deleted_files = []
    deleted_dirs = []
    
    try:
        # Delete index files in the main storage directory
        for index_file in index_files_to_delete:
            file_path = os.path.join(abs_storage_dir, index_file)
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                    deleted_files.append(index_file)
                    logger.info(f"Reset Index: Deleted {index_file}")
                except OSError as e:
                    logger.error(f"Reset Index: Failed to delete {index_file}: {e}")
        
        # Vectors live in Postgres under the pgvector backend, so deleting the JSON
        # state alone would leave every embedding orphaned while the index reported
        # itself empty. Drop the backing tables too.
        #
        # ALL of them, not the one the active scope names. Changing the embedding
        # model is the main reason to reset, and the table name carries the model's
        # dimension -- so after that change the derived name points at the new
        # table and the old vectors would survive a reset that said it cleared
        # everything. Per-project and per-profile tables are the same story.
        #
        # The active width's tables are emptied rather than dropped: a Celery
        # worker that already set its store up on one keeps inserting into it,
        # where a dropped table fails every insert until the worker restarts.
        try:
            from backend.services.indexing_service import (
                _active_embed_dim, drop_all_vector_stores, empty_vector_tables,
            )
            active_dim = _active_embed_dim()
            if active_dim:
                deleted_files.extend(empty_vector_tables(active_dim).get("emptied") or [])
            vs_result = drop_all_vector_stores(keep_width=active_dim)
            _dropped = vs_result.get("dropped") or []
            if _dropped:
                deleted_files.extend(_dropped)
                logger.info("Reset Index: dropped %d vector table(s): %s",
                            len(_dropped), ", ".join(_dropped))
            for _f in (vs_result.get("failed") or []):
                logger.error("Reset Index: could not drop %s: %s",
                             _f.get("table"), _f.get("error"))
            if vs_result.get("error"):
                logger.error(f"Reset Index: vector table enumeration failed: {vs_result['error']}")
        except Exception as e:
            logger.error(f"Reset Index: could not drop vector store: {e}")

        # Delete per-project index directories if they exist
        projects_dir = os.path.join(abs_storage_dir, "projects")
        if os.path.isdir(projects_dir):
            import shutil
            for project_subdir in os.listdir(projects_dir):
                project_path = os.path.join(projects_dir, project_subdir)
                if os.path.isdir(project_path):
                    # Delete index files in each project subdirectory
                    for index_file in index_files_to_delete:
                        proj_file_path = os.path.join(project_path, index_file)
                        if os.path.exists(proj_file_path):
                            try:
                                os.remove(proj_file_path)
                                deleted_files.append(f"projects/{project_subdir}/{index_file}")
                                logger.info(f"Reset Index: Deleted projects/{project_subdir}/{index_file}")
                            except OSError as e:
                                logger.error(f"Reset Index: Failed to delete {proj_file_path}: {e}")
                    # If project directory is now empty (only had index files), remove it
                    try:
                        if not os.listdir(project_path):
                            os.rmdir(project_path)
                            deleted_dirs.append(f"projects/{project_subdir}")
                            logger.info(f"Reset Index: Removed empty project directory: projects/{project_subdir}")
                    except OSError:
                        pass  # Directory not empty or other error, leave it
        
        logger.info(
            f"Reset Index: Deleted {len(deleted_files)} index files and {len(deleted_dirs)} empty directories. "
            f"Preserved database, uploads, outputs, cache, context, and other data."
        )
        logger.info(
            "Reset Index: Calling indexing_service.get_or_create_index to set up new empty index..."
        )
        initialize_llama_index_from_service()
        from backend.services.indexing_service import index as new_global_index
        from backend.services.indexing_service import \
            storage_context as new_global_storage_context

        if new_global_index is None or new_global_storage_context is None:
            logger.error(
                "Reset Index: get_or_create_index failed to set up a new index/storage_context."
            )
            return (
                jsonify(
                    {"error": "Failed to re-initialize index after clearing storage."}
                ),
                500,
            )

        current_app.config["LLAMA_INDEX_INDEX"] = new_global_index
        current_app.config["LLAMA_INDEX_STORAGE_CONTEXT"] = new_global_storage_context
        
        # Clear both cache systems to prevent stale index references
        try:
            # Clear indexing_service cache
            current_app.config.pop("INDEX_CACHE", None)
            logger.info("Reset Index: Cleared INDEX_CACHE from Flask app config")
            
            # Clear index_manager cache
            from backend.utils.index_manager import clear_indexes
            clear_indexes()
            logger.info("Reset Index: Cleared _index_cache from index_manager")
        except Exception as cache_error:
            logger.warning(f"Reset Index: Cache clearing failed: {cache_error}")
        
        logger.info(
            "Reset Index: LlamaIndex components re-initialized in app.config with an empty index."
        )

        status_note = "Document statuses reset."
        if db and Document:
            try:
                if requeue:
                    from backend.api.indexing_api import requeue_indexed_documents
                    requeued = requeue_indexed_documents()
                    status_note = f"{requeued['queued']} document(s) queued to be indexed again."
                    if requeued["pending"]:
                        status_note += f" {requeued['pending']} left pending."
                else:
                    updated_count = (
                        Document.query.filter(Document.index_status == "INDEXED")
                        .update({"index_status": "PENDING", "indexed_at": None, "error_message": None},
                                synchronize_session=False)
                    )
                    db.session.commit()
                    status_note = f"{updated_count} document(s) to index again."
                logger.info(f"Reset Index: {status_note}")
            except Exception as e:
                db.session.rollback()
                logger.error(
                    f"Reset Index: Failed to update document statuses: {e}",
                    exc_info=True,
                )
        else:
            logger.warning(
                "Reset Index: DB or Document model not available, skipping status reset."
            )
        return (
            jsonify(
                {
                    "message": f"Index storage cleared and re-initialized. {status_note}"
                }
            ),
            200,
        )
    except Exception as e:
        logger.error(f"Error during index reset operation: {e}", exc_info=True)
        return (
            jsonify({"error": f"An error occurred during index reset: {str(e)}"}),
            500,
        )


@index_mgmt_bp.route("/purge-index", methods=["POST"])
def purge_index():
    """Purge selected indexed content. Honors the PurgeIndexModal options:
    purgeDocuments / purgeEmbeddings / purgeMetadata (bools) + afterDate/beforeDate
    (YYYY-MM-DD). Was a placebo that only acknowledged the request; now does real work
    and reports honest counts.
    """
    logger.info("API: Received POST /api/meta/purge-index request")
    options = request.get_json(silent=True) or {}
    purge_documents = bool(options.get("purgeDocuments"))
    purge_embeddings = bool(options.get("purgeEmbeddings"))
    purge_metadata = bool(options.get("purgeMetadata"))
    after_date = (options.get("afterDate") or "").strip()
    before_date = (options.get("beforeDate") or "").strip()

    if not (purge_documents or purge_embeddings or purge_metadata):
        return jsonify({"error": "Select at least one of: Indexed Documents, Embeddings, Metadata."}), 400

    # Resolve the index (same on-demand load fallback as optimize_index)
    index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
    storage_dir = current_app.config.get("STORAGE_DIR")
    if (not index_instance or not hasattr(index_instance, "storage_context")) and initialize_llama_index_from_service:
        try:
            result = initialize_llama_index_from_service()
            index_instance = result[0] if isinstance(result, tuple) else result
            if index_instance and hasattr(index_instance, "storage_context"):
                current_app.config["LLAMA_INDEX_INDEX"] = index_instance
        except Exception as e:
            logger.error(f"Purge Index: on-demand index load failed: {e}")
    if not index_instance or not hasattr(index_instance, "storage_context"):
        return jsonify({"error": "No index available. Index some documents first."}), 503
    if not (db and Document):
        return jsonify({"error": "Database not available"}), 503

    try:
        from datetime import datetime

        # 1) Resolve target document_ids via the optional date window (None => all).
        target_ids = None
        if after_date or before_date:
            q = Document.query
            if after_date:
                try:
                    q = q.filter(Document.indexed_at >= datetime.fromisoformat(after_date))
                except ValueError:
                    return jsonify({"error": f"Invalid afterDate '{after_date}' (expected YYYY-MM-DD)."}), 400
            if before_date:
                try:
                    q = q.filter(Document.indexed_at <= datetime.fromisoformat(before_date + "T23:59:59"))
                except ValueError:
                    return jsonify({"error": f"Invalid beforeDate '{before_date}' (expected YYYY-MM-DD)."}), 400
            target_ids = {str(d.id) for d in q.all()}
            if not target_ids:
                return jsonify({"message": "No documents matched the date range; nothing purged.",
                                "nodes_removed": 0, "metadata_cleared": 0, "documents_reset": 0}), 200

        removed_nodes = 0
        cleared_metadata = 0

        # Purge from the vector store, not from the docstore. On pgvector the
        # docstore is deliberately empty -- node text lives in Postgres -- so
        # walking `docstore.docs` collected nothing, deleted nothing, and reported
        # success. The rows are addressable directly, and by the same document-id
        # prefix the ingest path purges by.
        if purge_documents or purge_embeddings:
            from backend.services.indexing_service import purge_document_vectors
            if target_ids is None:
                # Whole-index purge: every document the registry knows about.
                from backend.models import Document as _Doc
                target_ids = {str(d.id) for d in _Doc.query.with_entities(_Doc.id).all()}
            for _did in target_ids:
                try:
                    removed_nodes += purge_document_vectors(_did)
                except Exception as e:
                    logger.warning(f"Purge Index: purge_document_vectors({_did}) failed: {e}")
        # 3b) Metadata-only purge (keep the nodes): clear their metadata entries.
        elif purge_metadata:
            # Metadata-only purge reaches into SimpleVectorStore's in-memory dicts,
            # which PGVectorStore does not have. Rather than silently clear nothing,
            # say so: the rows are in Postgres and clearing their metadata there is a
            # different operation than this one was written for.
            from backend.services.indexing_service import _vector_backend
            if _vector_backend() == "pgvector":
                return jsonify({
                    "error": "Metadata-only purge is not supported on the pgvector "
                             "backend. Purge documents or embeddings instead.",
                }), 400

            # File-backed store only, so the docstore is populated and is the right
            # place to resolve which nodes are in scope.
            node_ids_in_scope = [
                node_id
                for node_id, node in list(index_instance.storage_context.docstore.docs.items())
                if target_ids is None
                or str((getattr(node, "metadata", {}) or {}).get("document_id") or "") in target_ids
            ]
            sc = index_instance.storage_context
            stores = []
            vs = getattr(sc, "vector_store", None)
            if vs is not None:
                stores.append(vs)
            vdict = getattr(sc, "vector_stores", None)
            if isinstance(vdict, dict):
                stores.extend(vdict.values())
            for store in stores:
                data = getattr(store, "data", None) or getattr(store, "_data", None)
                md = getattr(data, "metadata_dict", None)
                if isinstance(md, dict):
                    for node_id in node_ids_in_scope:
                        if md.pop(node_id, None) is not None:
                            cleared_metadata += 1

        # 4) Persist, then reset DB status for purged docs so they can be re-indexed.
        try:
            index_instance.storage_context.persist(persist_dir=storage_dir)
        except Exception as e:
            logger.warning(f"Purge Index: persist failed: {e}")

        documents_reset = 0
        if purge_documents or purge_embeddings:
            upd = Document.query
            if target_ids is not None:
                upd = upd.filter(Document.id.in_([int(x) for x in target_ids]))
            documents_reset = upd.update(
                {"index_status": "INDEXING", "indexed_at": None, "error_message": None},
                synchronize_session=False,
            )
            db.session.commit()

        msg = (f"Purge complete — nodes_removed={removed_nodes}, metadata_cleared={cleared_metadata}, "
               f"documents_reset={documents_reset} (scope: {'date-filtered' if target_ids is not None else 'all'}).")
        logger.info(f"Purge Index: {msg}")
        return jsonify({"message": msg, "nodes_removed": removed_nodes,
                        "metadata_cleared": cleared_metadata, "documents_reset": documents_reset}), 200
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"Purge Index: error: {e}", exc_info=True)
        return jsonify({"error": f"Purge failed: {e}"}), 500


@index_mgmt_bp.route("/index-errors", methods=["GET"])
def index_errors():
    """List documents whose indexing FAILED (index_status='ERROR'), with the error
    message, so failures are visible instead of masked as task 'success'. Read-only.
    """
    logger.info("API: Received GET /api/meta/index-errors request")
    if not (db and Document):
        return jsonify({"error": "Database not available"}), 503
    try:
        limit = request.args.get("limit", 200, type=int)
        limit = max(1, min(limit, 1000))
        rows = (
            Document.query
            .filter(Document.index_status == "ERROR")
            .order_by(Document.indexed_at.desc())
            .limit(limit)
            .all()
        )
        errors = [{
            "id": d.id,
            "filename": getattr(d, "filename", None),
            "folder_id": getattr(d, "folder_id", None),
            "error_message": getattr(d, "error_message", None),
            "indexed_at": iso_local(getattr(d, "indexed_at", None)),
        } for d in rows]
        return jsonify({"count": len(errors), "errors": errors}), 200
    except Exception as e:
        logger.error(f"Index Errors: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


def _rebuild_candidates(document_ids=None):
    """Rows a rebuild re-indexes: those the ingest pipeline has a text loader
    for (the set resume_pending_tick uses), not already queued, and among
    ``document_ids`` when given (a rebuild passes the ones indexed before it
    reset the index, so it restores what was searchable). Generated
    media (images, audio, video) are registered as documents too; pushing
    them through here would run vision or a missing transcriber on each and
    leave them PENDING for good."""
    from sqlalchemy import func, or_
    from backend.tasks.index_resume_tasks import _document_extensions

    exts = sorted(_document_extensions())
    match = [func.lower(Document.type).in_(exts)]
    match += [Document.path.ilike("%" + e) for e in exts]
    query = Document.query.filter(Document.index_status != "INDEXING").filter(or_(*match))
    if document_ids is not None:
        query = query.filter(Document.id.in_(list(document_ids)))
    return query.order_by(Document.id).all()


def _reindex_documents(add_file_to_index, docs, upload_folder_abs):
    """Run each document through add_file_to_index; (indexed, errors).

    add_file_to_index(file_path, db_document, progress_callback=None) reads
    the project from the row itself. The old call passed db_doc.project_id
    as the third positional argument, so the first document with a project
    raised TypeError (an int is not callable) after the index had already
    been reset."""
    indexed_count, error_count = 0, 0
    for db_doc in docs:
        full_doc_path = (
            db_doc.path
            if os.path.isabs(db_doc.path or "")
            else os.path.join(upload_folder_abs, db_doc.path or "")
        )
        if not db_doc.path or not os.path.exists(full_doc_path):
            logger.warning(
                f"Rebuild Index: Skipping doc ID {db_doc.id} ('{db_doc.filename}'), path invalid: {full_doc_path}"
            )
            db_doc.index_status, db_doc.error_message = (
                "ERROR",
                f"File not found: {full_doc_path}",
            )
            error_count += 1
            continue
        db_doc.index_status = "PENDING"
        db.session.commit()
        if add_file_to_index(full_doc_path, db_doc):
            indexed_count += 1
        else:
            error_count += 1
    return indexed_count, error_count


@index_mgmt_bp.route("/rebuild-index", methods=["POST"])
def rebuild_index():
    logger.info("API: Received POST /api/meta/rebuild-index request")
    try:
        from backend.services.indexing_service import add_file_to_index
    except ImportError as e:
        logger.critical(f"Failed to import add_file_to_index: {e}", exc_info=True)
        return jsonify({"error": "Indexing service function not found."}), 500

    if not (llama_index_available and db and Document):
        return jsonify({"error": "Core components unavailable for index rebuild."}), 503

    indexed_ids = [d.id for d in Document.query.filter(Document.index_status == "INDEXED").all()]
    logger.info("Rebuild Index: Performing a full index reset first...")
    reset_response_obj, reset_status = _reset_index_storage(requeue=False)
    if reset_status != 200:
        reset_data = reset_response_obj.get_json(silent=True) or {"error": "Unknown error during reset"}
        logger.error(
            f"Rebuild Index: Failed reset phase. Error: {reset_data.get('error')}"
        )
        return (
            jsonify(
                {"error": f"Rebuild failed during reset: {reset_data.get('error')}"}
            ),
            reset_status,
        )

    logger.info("Rebuild Index: Initial reset successful. Re-indexing documents.")
    if not current_app.config.get("LLAMA_INDEX_INDEX"):
        return jsonify({"error": "LlamaIndex index unavailable after reset."}), 500

    try:
        docs_to_reindex = _rebuild_candidates(indexed_ids)
        logger.info(
            f"Rebuild Index: Found {len(docs_to_reindex)} documents to re-index."
        )
        upload_folder_abs = current_app.config.get("UPLOAD_FOLDER")
        if not upload_folder_abs:
            return jsonify({"error": "Upload folder not set."}), 500

        indexed_count, error_count = _reindex_documents(add_file_to_index, docs_to_reindex, upload_folder_abs)
        db.session.commit()
        msg = f"Index rebuild attempt: {len(docs_to_reindex)}. Indexed: {indexed_count}, Errors/Skipped: {error_count}."
        logger.info(f"Rebuild Index: {msg}")
        return jsonify({"message": msg}), 200
    except Exception as e:
        db.session.rollback()
        logger.error(
            f"Rebuild Index: Error during document processing: {e}", exc_info=True
        )
        return jsonify({"error": f"Error during indexing: {e}"}), 500


@index_mgmt_bp.route("/optimize-index", methods=["POST"])
def optimize_index():
    """Remove orphaned vector entries whose source documents no longer exist in DB."""
    logger.info("API: Received POST /api/meta/optimize-index request")

    index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
    storage_dir = current_app.config.get("STORAGE_DIR")

    # Fallback: try to load the index on-demand if not in app config
    if not index_instance or not hasattr(index_instance, "storage_context"):
        logger.warning("Optimize Index: LLAMA_INDEX_INDEX not in app config, attempting on-demand load")
        if initialize_llama_index_from_service:
            try:
                result = initialize_llama_index_from_service()
                if isinstance(result, tuple):
                    index_instance = result[0]
                else:
                    index_instance = result
                if index_instance and hasattr(index_instance, "storage_context"):
                    current_app.config["LLAMA_INDEX_INDEX"] = index_instance
                    logger.info("Optimize Index: Successfully loaded index on-demand")
            except Exception as e:
                logger.error(f"Optimize Index: On-demand index load failed: {e}")

    if not index_instance or not hasattr(index_instance, "storage_context"):
        return jsonify({"error": "No index available. Index some documents first, then try again."}), 503

    if not (db and Document):
        return jsonify({"error": "Database not available"}), 503

    try:
        # On pgvector the docstore is deliberately empty, so the sweep below finds
        # nothing to inspect. The rows are in Postgres and can be checked against
        # the registry directly -- and only file-derived nodes are candidates,
        # because RAPTOR summaries, entity and repository summaries and metadata
        # documents all legitimately have no Document row. Measured on this corpus,
        # a plain anti-join would have called 1,404 live rows orphaned.
        from backend.services.indexing_service import _vector_backend, find_orphaned_vectors
        if _vector_backend() == "pgvector":
            res = find_orphaned_vectors(delete=True)
            if res.get("error"):
                return jsonify({"error": f"Orphan sweep failed: {res['error']}"}), 500
            removed = res.get("removed", 0)
            logger.info("Optimize Index: removed %d orphaned vector(s) from %s",
                        removed, res.get("table"))
            return jsonify({
                "message": (f"Removed {removed} orphaned vector(s)."
                            if removed else "No orphaned vectors found."),
                "orphans_found": res.get("orphans", 0),
                "removed": removed,
                "table": res.get("table"),
            }), 200

        docstore = index_instance.storage_context.docstore

        # Collect all unique ref_doc_ids from the docstore
        all_ref_doc_ids = set()
        for node_id, node in docstore.docs.items():
            ref_doc_id = getattr(node, "ref_doc_id", None)
            if not ref_doc_id:
                metadata = getattr(node, "metadata", {}) or {}
                ref_doc_id = metadata.get("document_id")
            if ref_doc_id:
                all_ref_doc_ids.add(ref_doc_id)

        logger.info(f"Optimize Index: Found {len(all_ref_doc_ids)} unique ref_doc_ids in docstore")

        # Check which ones still exist in DB
        orphaned = []
        for ref_id in all_ref_doc_ids:
            try:
                doc = db.session.get(Document, int(ref_id))
                if not doc:
                    orphaned.append(ref_id)
            except (ValueError, TypeError):
                orphaned.append(ref_id)

        logger.info(f"Optimize Index: Found {len(orphaned)} orphaned entries to remove")

        # Remove orphaned entries
        removed = 0
        for ref_id in orphaned:
            try:
                index_instance.delete_ref_doc(ref_id, delete_from_docstore=True)
                removed += 1
                logger.info(f"Optimize Index: Removed orphaned ref_doc_id={ref_id}")
            except Exception as e:
                logger.warning(f"Optimize Index: Failed to remove ref_doc_id={ref_id}: {e}")

        # Fallback: nodes with NO resolvable owning Document — ref_doc_id is None AND
        # metadata.document_id is missing or doesn't resolve. The primary loop above
        # skips these entirely (line collecting only truthy ref_doc_ids), so genuine
        # orphans (incl. stale-model leftovers) accumulate forever. Remove them
        # directly from the vector store data dicts + docstore.
        unowned_node_ids = []
        for node_id, node in list(docstore.docs.items()):
            if getattr(node, "ref_doc_id", None):
                continue  # had a ref_doc_id -> handled by the loop above
            meta = getattr(node, "metadata", {}) or {}
            doc_id = meta.get("document_id")
            owner = None
            if doc_id:
                try:
                    owner = db.session.get(Document, int(doc_id))
                except (ValueError, TypeError):
                    owner = None
            if owner is None:
                unowned_node_ids.append(node_id)

        if unowned_node_ids:
            sc = index_instance.storage_context
            stores = []
            vs = getattr(sc, "vector_store", None)
            if vs is not None:
                stores.append(vs)
            vdict = getattr(sc, "vector_stores", None)
            if isinstance(vdict, dict):
                stores.extend(vdict.values())
            for node_id in unowned_node_ids:
                try:
                    for store in stores:
                        data = getattr(store, "data", None) or getattr(store, "_data", None)
                        if data is None:
                            continue
                        for attr in ("embedding_dict", "text_id_to_ref_doc_id", "metadata_dict"):
                            d = getattr(data, attr, None)
                            if isinstance(d, dict):
                                d.pop(node_id, None)
                    docstore.docs.pop(node_id, None)
                    removed += 1
                except Exception as e:
                    logger.warning(f"Optimize Index: Failed to remove unowned node {node_id}: {e}")
            logger.info(f"Optimize Index: Removed {len(unowned_node_ids)} unowned (no-document) node(s)")

        # Persist changes
        if removed > 0:
            try:
                index_instance.storage_context.persist(persist_dir=storage_dir)
                logger.info(f"Optimize Index: Persisted index after removing {removed} orphans")
            except Exception as e:
                logger.warning(f"Optimize Index: Failed to persist after cleanup: {e}")

        msg = f"Optimization complete. Removed {removed} orphaned entries."
        logger.info(f"Optimize Index: {msg}")
        return jsonify({
            "message": msg,
            "orphaned_removed": removed,
            "total_checked": len(all_ref_doc_ids),
            "remaining": len(all_ref_doc_ids) - removed
        }), 200

    except Exception as e:
        logger.error(f"Optimize Index: Error during optimization: {e}", exc_info=True)
        return jsonify({"error": f"Optimization failed: {e}"}), 500


@index_mgmt_bp.route("/reranker", methods=["GET"])
def reranker_status():
    """The search reranker: on or off, installed or not, and any install in progress."""
    from backend.utils import reranker
    return jsonify(reranker.install_status()), 200


@index_mgmt_bp.route("/reranker/install", methods=["POST"])
def reranker_install():
    """Download the reranker's weights (Settings > Knowledge > Install). Searches never do."""
    from backend.utils import reranker
    return jsonify(reranker.start_install()), 202


@index_mgmt_bp.route("/reranker/score", methods=["POST"])
def reranker_score():
    """Score passages against a query with chat's reranker, on the GPU only.

    Called by Celery workers, which cannot see the GPU (reranker.rerank).
    Body: {"query": str, "passages": [str, ...], "model": str (optional)}.
    Answers 200 with {"applied": true, "scores": [one per passage, in order],
    "model", "device"}, or {"applied": false, "reason"} when the reranker here
    is off, is another model, or cannot run on the GPU now; the worker then
    scores on its own CPU. It reads only the text it is sent and stores
    nothing. Like every POST under /api/meta it answers this machine, the API
    key, and the local network while Network access is on
    (backend/utils/auth_guard.py).

    It does not wait for a chat turn (job_arbiter): a pass takes well under a
    second on the model chat itself holds, and background callers such as a
    research run already pause between units of work while chat runs.
    """
    from backend.utils import reranker

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    query, passages, model = body.get("query"), body.get("passages"), body.get("model")
    if not isinstance(query, str) or len(query) > reranker.MAX_REMOTE_QUERY_CHARS:
        return jsonify({"error": f"query must be a string of at most "
                                 f"{reranker.MAX_REMOTE_QUERY_CHARS} characters"}), 400
    if (not isinstance(passages, list) or len(passages) > reranker.MAX_REMOTE_PASSAGES
            or not all(isinstance(p, str) for p in passages)):
        return jsonify({"error": f"passages must be a list of at most "
                                 f"{reranker.MAX_REMOTE_PASSAGES} strings"}), 400
    if model is not None and not isinstance(model, str):
        return jsonify({"error": "model must be a string"}), 400
    return jsonify(reranker.score_on_gpu(query, passages, model=model)), 200


@index_mgmt_bp.route("/docling", methods=["GET"])
def docling_models_status():
    """The PDF layout models Docling reads: installed or not, and any install in progress."""
    from backend.utils import docling_loader
    return jsonify(docling_loader.install_status()), 200


@index_mgmt_bp.route("/docling/install", methods=["POST"])
def docling_models_install():
    """Download the PDF layout models (Settings > Knowledge > Install). Indexing never does."""
    from backend.utils import docling_loader
    return jsonify(docling_loader.start_install()), 202
