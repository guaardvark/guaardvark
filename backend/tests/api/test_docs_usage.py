"""GET /api/docs/<id>/usage: the saved chat replies that were given text from a
document, counted from what each reply recorded."""
from datetime import datetime, timedelta

import pytest
from flask import Flask

from backend.models import Document, LLMMessage, LLMSession, Project, db

T0 = datetime(2026, 12, 20, 9, 0)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    from backend.api.docs_api import docs_bp

    app.register_blueprint(docs_bp)
    with app.app_context():
        db.create_all()
        db.session.add_all([
            Document(id=1, filename="lease.pdf", path="a/lease.pdf", index_status="INDEXED", indexed_at=T0),
            Document(id=12, filename="caf\u00e9 \"rules\".md", path="a/cafe.md", index_status="INDEXED"),
            Document(id=3, filename="notes.txt", path="a/notes.txt", index_status="INDEXED"),
            Document(id=4, filename="notes.txt", path="b/notes.txt", index_status="INDEXED"),
            Project(id=5, name="Duplex"),
            LLMSession(id="session_1", user="default"),
            LLMSession(id="session_2", user="default", project_id=5),
        ])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


def _turn(n, question, extra, session="session_1"):
    at = T0 + timedelta(hours=n)
    reply = LLMMessage(session_id=session, role="assistant", content="ok", extra_data=extra, timestamp=at)
    db.session.add(LLMMessage(session_id=session, role="user", content=question, timestamp=at - timedelta(minutes=1)))
    db.session.flush()
    db.session.add(reply)
    db.session.commit()
    return reply.id


def _given(doc_id, name, passages=1, **more):
    return {"document_id": doc_id, "source": name, "passages": passages, **more}


def _usage(app, doc_id):
    response = app.test_client().get(f"/api/docs/{doc_id}/usage")
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_a_document_no_reply_was_given_reports_none(app):
    _turn(1, "hi", {"provenance": {"rag_sources": []}})
    usage = _usage(app, 1)
    assert (usage["reply_count"], usage["last_used"], usage["replies"], usage["unclear"]) == (0, None, [], 0)


def test_replies_are_listed_newest_first_with_what_was_asked(app):
    first = _turn(1, "When is rent\n due?", {"provenance": {"given_from": [_given(1, "lease.pdf", 2, relevance=0.91)]}})
    _turn(2, "And pets?", {"provenance": {"given_from": [_given(12, "cafe.md")]}})
    last = _turn(3, "Read the lease", {"steps": [{"tool_calls": [
        {"tool_name": "search_knowledge_base", "given_from": [_given(1, "lease.pdf", relevance=0.4)]},
        {"tool_name": "read_document_section", "given_from": [_given(1, "lease.pdf", 3)]}]}]}, session="session_2")
    usage = _usage(app, 1)
    assert usage["reply_count"] == 2 and usage["matched_by_name"] == 0
    assert [(r["message_id"], r["session_id"], r["project_id"], r["question"], r["passages"], r["relevance"])
            for r in usage["replies"]] == [
        (last, "session_2", 5, "Read the lease", 4, 0.4), (first, "session_1", None, "When is rent due?", 2, 0.91)]
    assert usage["last_used"] == usage["replies"][0]["answered_at"]


def test_an_id_that_only_starts_the_same_is_not_a_match(app):
    _turn(1, "q", {"provenance": {"given_from": [_given(12, "cafe.md")]}})
    assert _usage(app, 1)["reply_count"] == 0
    assert _usage(app, 12)["reply_count"] == 1


def test_an_older_reply_is_matched_by_a_name_only_one_document_has(app):
    name = "caf\u00e9 \"rules\".md"
    _turn(1, "q", {"provenance": {"rag_sources": [name], "rag_passages": [
        {"source": name, "text": "t", "score": 0.7}, {"source": "lease.pdf", "text": "t", "score": 0.9}]}})
    _turn(2, "q", {"provenance": {"rag_sources": [name]}})
    usage = _usage(app, 12)
    assert usage["reply_count"] == usage["matched_by_name"] == 2
    assert [(r["passages"], r["relevance"]) for r in usage["replies"]] == [(None, None), (1, 0.7)]


def test_a_shared_name_is_not_credited_to_either_file(app):
    _turn(1, "q", {"provenance": {"rag_sources": ["notes.txt"]}})
    _turn(2, "q", {"provenance": {"rag_sources": ["notes.txt"], "given_from": [_given(4, "notes.txt")]}})
    assert [(u["reply_count"], u["unclear"]) for u in (_usage(app, 3), _usage(app, 4))] == [(0, 1), (1, 1)]


def test_a_reply_that_only_mentions_the_name_does_not_count(app):
    _turn(1, "q", {"steps": [{"tool_calls": [{"tool_name": "find_files", "output_preview": "lease.pdf",
                                              "params": {"name": "lease.pdf"}}]}]})
    assert _usage(app, 1)["reply_count"] == 0


def test_every_reply_is_counted_and_the_newest_twenty_are_listed(app):
    for n in range(23):
        _turn(n, f"q{n}", {"provenance": {"given_from": [_given(1, "lease.pdf")]}})
    usage = _usage(app, 1)
    assert usage["reply_count"] == 23 and len(usage["replies"]) == 20
    assert usage["replies"][0]["question"] == "q22"


def test_an_unindexed_document_keeps_its_record_and_an_unknown_one_is_404(app):
    _turn(1, "q", {"provenance": {"given_from": [_given(1, "lease.pdf")]}})
    db.session.get(Document, 1).index_status = "ERROR"
    db.session.commit()
    assert _usage(app, 1)["reply_count"] == 1
    assert app.test_client().get("/api/docs/99/usage").status_code == 404


def test_older_replies_whose_document_tools_read_the_file_are_found(app):
    search = {"tool_name": "search_knowledge_base", "success": True, "params": {"query": "lease.pdf"}}
    _turn(1, "a", {"steps": [{"tool_calls": [{**search, "output_preview": "KNOWLEDGE BASE\n\n[1] lease.pdf p.4 (rerank 0.9)\nRent"}]}]})
    _turn(2, "b", {"steps": [{"tool_calls": [{"tool_name": "read_document_section", "success": True,
                                              "output_preview": "lease.pdf · section ~ Rent — passages 1-2 of 2"}]}]})
    _turn(3, "named in the question only", {"steps": [{"tool_calls": [
        {**search, "output_preview": 'KNOWLEDGE BASE — 1 result(s) for "lease.pdf"\n\n[1] old-lease.pdf (score 0.2)\nx'}]}]})
    usage = _usage(app, 1)
    assert [r["question"] for r in usage["replies"]] == ["b", "a"] and usage["matched_by_name"] == 2


def test_a_file_deleted_and_uploaded_again_keeps_its_replies(app):
    _turn(1, "q", {"provenance": {"given_from": [_given(1, "lease.pdf", 2, relevance=0.8)]}})
    db.session.delete(db.session.get(Document, 1))
    db.session.flush()
    db.session.add(Document(id=30, filename="lease.pdf", path="a/lease.pdf", index_status="INDEXED"))
    db.session.commit()
    usage = _usage(app, 30)
    assert (usage["reply_count"], usage["matched_by_name"]) == (1, 1)
    assert (usage["replies"][0]["passages"], usage["replies"][0]["relevance"]) == (2, 0.8)
