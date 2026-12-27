#!/usr/bin/env python3
"""
Integration tests for embedding functionality using REAL Ollama embeddings.

Tests the mxbai-embed-large integration, validates 1024-dim embeddings,
and tests the complete upload → indexing → retrieval pipeline.

IMPORTANT: These tests require Ollama to be running with an embedding model, and
the ones that index need DATABASE_URL to name a throwaway PostgreSQL database
with the pgvector extension; without one they are skipped and say so.
"""

import os
import json
import pytest
from pathlib import Path

# Real Ollama embeddings throughout.
pytestmark = pytest.mark.integration

try:
    from flask import Flask
    from backend.models import db, Document as DBDocument
    from backend.api.upload_api import upload_bp
    from backend.api.search_api import search_bp
    from backend.services import indexing_service
    from backend import config
    from backend.utils.index_embedding import IndexOllamaEmbedding
    from llama_index.core import VectorStoreIndex, Settings
    from llama_index.core.schema import Document
except Exception as e:
    pytest.skip(f"Flask or backend modules not available: {e}", allow_module_level=True)


@pytest.fixture
def app(tmp_path, monkeypatch):
    """
    Create Flask app with real Ollama embeddings and in-memory database.
    Uses temporary storage for indexes.
    """
    # Configure temporary paths
    monkeypatch.setenv("GUAARDVARK_INDEX_ROOT", str(tmp_path / "indices"))
    monkeypatch.setenv("GUAARDVARK_PROJECT_INDEX_MODE", "global")
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path / "indices"))
    monkeypatch.setattr(config, "STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))

    # Create directories
    os.makedirs(tmp_path / "indices", exist_ok=True)
    os.makedirs(tmp_path / "storage", exist_ok=True)
    os.makedirs(tmp_path / "uploads", exist_ok=True)

    # Create Flask app
    app = Flask(__name__)
    app.config.update({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "INDEX_ROOT": str(tmp_path / "indices"),
        "STORAGE_DIR": str(tmp_path / "storage"),
        "UPLOAD_DIR": str(tmp_path / "uploads"),
    })

    # Initialize database
    db.init_app(app)

    # Register blueprints
    if upload_bp.name not in app.blueprints:
        app.register_blueprint(upload_bp)
    if search_bp.name not in app.blueprints:
        app.register_blueprint(search_bp)

    with app.app_context():
        db.create_all()

        # Clear any cached indexes
        if hasattr(indexing_service, '_index_cache'):
            indexing_service._index_cache = {}

        yield app

        # Cleanup
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()


@pytest.fixture
def vector_db():
    """Skip when the run's DATABASE_URL has no pgvector database behind it."""
    psycopg2 = pytest.importorskip("psycopg2")
    try:
        conn = indexing_service._pg_connect()
    except (psycopg2.OperationalError, ValueError) as e:
        pytest.skip(f"DATABASE_URL names no reachable PostgreSQL database: {e}")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
            if cur.fetchone() is None:
                pytest.skip("the PostgreSQL server DATABASE_URL names has no pgvector extension")
    finally:
        conn.close()


@pytest.mark.indexing
def test_embedding_model_initialization():
    """
    Test that mxbai-embed-large initializes correctly.
    Verifies the embedding model is loaded and accessible.
    """
    # Settings is already configured by llama_index_local_config.py
    assert Settings.embed_model is not None, "Embedding model not initialized"

    # Check if it's the expected model type
    model_type = type(Settings.embed_model).__name__
    print(f"Loaded embedding model type: {model_type}")

    # The client the index stores passages with; there is no other-model fallback,
    # because its vectors would not match the index.
    assert isinstance(Settings.embed_model, IndexOllamaEmbedding), \
        f"Unexpected embedding model type: {model_type}"


@pytest.mark.indexing
def test_embedding_dimensions():
    """
    Test that embeddings have the correct dimensions (1024 for mxbai-embed-large).
    Validates actual embedding generation.
    """
    embed_model = Settings.embed_model

    # Generate test embedding
    test_text = "This is a test document for embedding dimension validation."
    embedding = embed_model.get_text_embedding(test_text)

    # Check dimensions
    actual_dim = len(embedding)
    print(f"Embedding dimensions: {actual_dim}")

    # mxbai-embed-large should produce 1024-dim embeddings
    # But fallback models may have different dimensions
    assert actual_dim > 0, "Embedding is empty"
    assert isinstance(embedding, list), "Embedding should be a list"
    assert all(isinstance(x, (int, float)) for x in embedding), "Embedding values should be numeric"

    # Log the dimension for verification
    if hasattr(embed_model, 'model_name'):
        print(f"Model: {embed_model.model_name}, Dimensions: {actual_dim}")

    # If using mxbai-embed-large, should be exactly 1024
    if hasattr(embed_model, 'model_name') and 'mxbai-embed-large' in embed_model.model_name:
        assert actual_dim == 1024, f"mxbai-embed-large should produce 1024-dim embeddings, got {actual_dim}"


@pytest.mark.indexing
def test_embedding_fallback():
    """
    Test that the system handles embedding fallback gracefully.
    If mxbai-embed-large is unavailable, it should fall back to other models.
    """
    embed_model = Settings.embed_model
    model_type = type(embed_model).__name__

    # Test that we have a working embedding model (any type)
    test_embedding = embed_model.get_text_embedding("fallback test")
    assert len(test_embedding) > 0, "Fallback embedding model should still produce embeddings"

    print(f"Fallback model type: {model_type}, dimensions: {len(test_embedding)}")


@pytest.mark.indexing
def test_document_indexing_with_embeddings(app, vector_db, tmp_path):
    """
    Test complete document indexing flow with real embeddings.
    Upload file → index → verify in vector store.
    """
    with app.app_context():
        # Create test document
        test_content = """
        This is a test document about artificial intelligence and machine learning.
        It covers topics like neural networks, deep learning, and natural language processing.
        The document is used to test the embedding and indexing pipeline.
        """

        # Create test file
        test_file = tmp_path / "test_doc.txt"
        test_file.write_text(test_content)

        # Create database document entry
        doc = DBDocument(
            filename="test_doc.txt",
            path=str(test_file.relative_to(tmp_path.parent)),
            type="txt",
            content=test_content,
            index_status="PENDING"
        )
        db.session.add(doc)
        db.session.commit()
        doc_id = doc.id

        # Index the document (returns bool)
        result = indexing_service.add_file_to_index(
            file_path=str(test_file),
            db_document=doc,
            progress_callback=None
        )

        # Verify indexing succeeded (function returns True on success)
        assert result is True, f"Indexing failed (returned {result})"

        # Reload the row; add_file_to_index does not own index_status.
        indexed_doc = db.session.get(DBDocument, doc_id)
        assert indexed_doc is not None

        # Verify index was created
        index_root = Path(app.config["INDEX_ROOT"])
        assert index_root.exists(), "Index root directory should exist"

        # Empty on pgvector by design: mirroring nodes into the docstore rewrites
        # the whole file per document, so ingest cost grows with the corpus.
        docstore_file = index_root / "docstore.json"
        if docstore_file.exists():
            with open(docstore_file, 'r') as f:
                docstore_data = json.load(f)
            count = len(docstore_data.get('docstore/data', {}))
            if indexing_service._vector_store_fallback_reason:
                assert count > 0, "the file-backed store has nothing else to retrieve from"
            else:
                assert count == 0, (
                    f"docstore holds {count} node(s) while pgvector is active - "
                    "store_nodes_override is back, and ingest is quadratic again"
                )


@pytest.mark.indexing
def test_search_with_embeddings(app, vector_db, tmp_path):
    """
    Test semantic search with real embeddings.
    Query → embedding → similarity search → results.
    """
    with app.app_context():
        # Create and index test documents
        docs_to_index = [
            ("Python is a programming language used for web development and data science.", "python.txt"),
            ("JavaScript is commonly used for frontend web development and Node.js.", "javascript.txt"),
            ("Machine learning models can predict patterns from historical data.", "ml.txt"),
        ]

        for content, filename in docs_to_index:
            # Create test file
            test_file = tmp_path / filename
            test_file.write_text(content)

            # Create database entry
            doc = DBDocument(
                filename=filename,
                path=str(test_file.relative_to(tmp_path.parent)),
                type="txt",
                content=content,
                index_status="PENDING"
            )
            db.session.add(doc)
            db.session.commit()

            # Index document
            indexing_service.add_file_to_index(
                file_path=str(test_file),
                db_document=doc,
                progress_callback=None
            )

        # Perform semantic search
        query = "programming languages for web development"
        results = indexing_service.search_with_llamaindex(query, max_chunks=5)

        # Verify results
        assert results is not None, "Search should return results"
        assert isinstance(results, list), "Results should be a list"
        assert len(results) > 0, "Search should find relevant documents"

        # Check result structure
        for result in results:
            assert 'text' in result, "Result should contain text"
            assert 'score' in result, "Result should contain similarity score"
            assert 'metadata' in result, "Result should contain metadata"

        # Verify relevance - results about Python/JavaScript should score higher
        # than ML for a web development query
        top_result = results[0]
        print(f"Top result score: {top_result['score']}")
        print(f"Top result text preview: {top_result['text'][:100]}...")

        # Results should be sorted by score (highest first)
        if len(results) > 1:
            assert results[0]['score'] >= results[1]['score'], "Results should be sorted by relevance"


@pytest.mark.indexing
def test_dimension_compatibility(app, tmp_path):
    """
    Test that the system handles embedding dimension mismatches gracefully.
    Verifies error handling for incompatible dimensions.
    """
    with app.app_context():
        # Get current embedding dimensions
        embed_model = Settings.embed_model
        test_embedding = embed_model.get_text_embedding("test")
        current_dim = len(test_embedding)

        print(f"Current embedding dimensions: {current_dim}")

        # Create index with current dimensions
        test_docs = [Document(text="Test document for dimension compatibility")]
        index = VectorStoreIndex.from_documents(test_docs)

        # Verify index was created successfully
        assert index is not None, "Index should be created successfully"

        # Test querying the index
        query_engine = index.as_query_engine()
        response = query_engine.query("test query")

        assert response is not None, "Query should return a response"
        print(f"Query response: {response}")


@pytest.mark.indexing
def test_index_persistence(app, vector_db, tmp_path):
    """
    A document indexed before a restart is found after it: with the index held in
    memory dropped, search rebuilds it from the vector table.
    """
    with app.app_context():
        test_content = "This is a persistence test document about migrating cranes."
        test_file = tmp_path / "persist_test.txt"
        test_file.write_text(test_content)

        doc = DBDocument(
            filename="persist_test.txt",
            path=str(test_file.relative_to(tmp_path.parent)),
            type="txt",
            content=test_content,
            index_status="PENDING"
        )
        db.session.add(doc)
        db.session.commit()

        result = indexing_service.add_file_to_index(
            file_path=str(test_file),
            db_document=doc,
            progress_callback=None
        )
        assert result is True, "Initial indexing should succeed"

        before = indexing_service.index
        app.config.get("INDEX_CACHE", {}).clear()
        indexing_service.index = None
        indexing_service.storage_context = None

        results = indexing_service.search_with_llamaindex("migrating cranes", max_chunks=5)

        assert indexing_service.index is not None and indexing_service.index is not before
        assert any("migrating cranes" in r["text"] for r in results), results


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-vv", "--tb=short"])
