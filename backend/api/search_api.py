import logging

from flask import Blueprint, jsonify, request

from backend.models import Document, db
from backend.services.metadata_service import (get_docs_by_project,
                                               get_docs_by_tag)

search_bp = Blueprint("search", __name__, url_prefix="/api/search")
logger = logging.getLogger("backend.api.search_api")

_ANSWER_PASSAGES = 3
_PASSAGE_CHARS = 600


def _passage(chunk: dict) -> str:
    meta = chunk.get("metadata") or {}
    text = str(meta.get("original_text") or chunk.get("text") or "").strip()
    return text[:_PASSAGE_CHARS] + ("…" if len(text) > _PASSAGE_CHARS else "")


@search_bp.route("/semantic", methods=["POST"])
def search_semantic():
    """The passages of the knowledge index that best match a query.

    Uses the retrieval chat uses (indexing_service.search_with_llamaindex).
    Body: query, optional limit (1 to 20, default 5) and project_id. Returns
    ``answer``, the best passages as text, and ``sources``: each source's
    metadata with ``content``, ``filename`` and ``score``.
    """
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"error": "Query is required"}), 400
    try:
        limit = max(1, min(int(data.get("limit") or 5), 20))
    except (TypeError, ValueError):
        limit = 5
    project_id = data.get("project_id")
    try:
        from backend.services.indexing_service import search_with_llamaindex

        chunks = search_with_llamaindex(query, max_chunks=limit, project_id=project_id) or []
    except Exception as e:
        logger.error(f"Semantic search failed: {e}", exc_info=True)
        return jsonify({"error": "Semantic search failed.", "details": str(e)}), 500

    if not chunks:
        return jsonify({"answer": None, "sources": [],
                        "debug": "No source documents matched this query."}), 200
    sources = []
    for chunk in chunks:
        meta = dict(chunk.get("metadata") or {})
        meta.pop("original_text", None)
        sources.append({**meta, "content": _passage(chunk), "score": chunk.get("score"),
                        "filename": meta.get("source_filename")})
    answer = "\n\n".join(
        f"{src.get('filename') or 'Document'}"
        + (f" ({src['heading_path']})" if src.get("heading_path") else "")
        + f": {src['content']}"
        for src in sources[:_ANSWER_PASSAGES])
    return jsonify({"answer": answer, "sources": sources}), 200


@search_bp.route("/by-tag/<tag>", methods=["GET"])
def search_by_tag(tag):
    try:
        doc_ids = get_docs_by_tag(tag)
        docs = db.session.query(Document).filter(Document.id.in_(doc_ids)).all()
        return (
            jsonify(
                [
                    {
                        "id": d.id,
                        "filename": d.filename,
                        "type": d.type,
                        "indexed_at": d.indexed_at,
                        "path": d.path,
                    }
                    for d in docs
                ]
            ),
            200,
        )
    except Exception as e:
        logger.error(f"Tag search failed: {e}", exc_info=True)
        return jsonify({"error": "Tag search failed."}), 500


@search_bp.route("/by-project/<project_id>", methods=["GET"])
def search_by_project(project_id):
    try:
        doc_ids = get_docs_by_project(project_id)
        docs = db.session.query(Document).filter(Document.id.in_(doc_ids)).all()
        return (
            jsonify(
                [
                    {
                        "id": d.id,
                        "filename": d.filename,
                        "type": d.type,
                        "indexed_at": d.indexed_at,
                        "path": d.path,
                    }
                    for d in docs
                ]
            ),
            200,
        )
    except Exception as e:
        logger.error(f"Project search failed: {e}", exc_info=True)
        return jsonify({"error": "Project search failed."}), 500
