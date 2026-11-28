"""Whole-file chat context: only readable text, ranked by relevance to the
question, and never ahead of the passages the retriever found unless the
question names the file. In-memory SQLite and a stubbed retriever; no live
database, index or model."""

import sys
import types
from datetime import datetime, timedelta

import pytest

from backend.utils import chat_file_context as cfc

PDF_BYTES_AS_TEXT = "%PDF-1.7\n%\ufffd\ufffd\ufffd\ufffd\n2660 0 obj\n<</Linearized 1/L 14783492>>\nendobj\n" * 50
QUESTION = "What caused the oxygen tank failure on Apollo 13?"


def _chunk(name, **flags):
    return {"source": name, "content": name, "metadata": dict(flags)}


def test_pdf_and_office_rows_have_no_stored_text():
    assert cfc.stored_text("Apollo_17_Mission_Report.pdf", PDF_BYTES_AS_TEXT) is None
    assert cfc.stored_text("briefing.docx", "plain looking words") is None
    assert cfc.stored_text("clip.mp4", "plain looking words") is None
    assert not cfc.has_stored_text("report.PDF")


def test_decoded_binary_under_a_text_name_is_not_text():
    assert cfc.stored_text("notes.txt", PDF_BYTES_AS_TEXT) is None
    assert cfc.stored_text("data.txt", "RIFF\ufffd\ufffd\x01\x02WAVE" * 20) is None


def test_real_text_is_returned_unchanged():
    text = "Chain: clean and lube every 200 miles.\n\tTabs and\r\nnewlines are text.\n"
    assert cfc.stored_text("bike_maintenance.txt", text) == text
    assert cfc.stored_text("app.py", "def main():\n    return 1\n") is not None
    assert cfc.stored_text("notes.txt", "") is None
    assert cfc.stored_text("notes.txt", None) is None


def test_retrieval_ranks_keep_each_files_best_position():
    results = [
        {"metadata": {"source_filename": "b.pdf"}},
        {"metadata": {"source_filename": "a.txt"}},
        {"metadata": {"source_filename": "b.pdf"}},
        {"metadata": {"source_document": "c.md"}},
        {"metadata": None},
    ]
    assert cfc.retrieval_ranks(results) == {"b.pdf": 0, "a.txt": 1, "c.md": 3}
    assert cfc.retrieval_ranks([]) == {}


def test_candidates_rank_named_then_retrieved_then_filename_score():
    def candidate(name, score, *reasons):
        return {"filename": name, "match_score": score, "match_reasons": list(reasons)}

    ranked = cfc.rank_candidates(
        [
            candidate("apollo_17.txt", 8.0, "partial_name:apollo"),
            candidate("apollo_16.txt", 13.0, "partial_name:apollo", "recent_upload"),
            candidate("apollo_13.txt", 8.0, "partial_name:apollo"),
            candidate("notes.txt", 12.0, "base_name"),
        ],
        {"apollo_13.txt": 0},
    )
    assert [c["filename"] for c in ranked] == ["notes.txt", "apollo_13.txt", "apollo_16.txt", "apollo_17.txt"]


def test_passages_come_before_files_the_retriever_did_not_find():
    files = [_chunk("apollo_17.txt"), _chunk("apollo_16.txt")]
    passages = [_chunk("p1"), _chunk("p2"), _chunk("p3")]
    ordered = cfc.order_context(files, [], passages)
    assert [c["source"] for c in ordered] == ["p1", "p2", "p3", "apollo_17.txt", "apollo_16.txt"]


def test_retrieved_files_lead_but_leave_a_prompt_slot_for_a_passage():
    files = [_chunk(n, retrieved=True) for n in ("a.txt", "b.txt", "c.txt")]
    passages = [_chunk("p1"), _chunk("p2")]
    ordered = cfc.order_context(files, [], passages)
    assert [c["source"] for c in ordered] == ["a.txt", "b.txt", "p1", "p2", "c.txt"]


def test_named_files_lead_alone():
    files = [_chunk("other.txt", retrieved=True), _chunk("asked.txt", named=True)]
    ordered = cfc.order_context(files, [_chunk("entity")], [_chunk("p1")])
    assert [c["source"] for c in ordered] == ["asked.txt", "entity", "p1", "other.txt"]


def test_files_are_the_context_when_nothing_was_retrieved():
    files = [_chunk("a.txt"), _chunk("b.txt")]
    assert [c["source"] for c in cfc.order_context(files, [_chunk("entity")], [])] == ["a.txt", "b.txt", "entity"]


# --- the route's context builder, against stored rows ---------------------


@pytest.fixture
def library(monkeypatch):
    """A manager over a small library: three Apollo PDFs whose rows still hold
    raw bytes, an indexed PDF with no stored content, and two text files."""
    from flask import Flask

    from backend.api import enhanced_chat_api as eca
    from backend.models import Document, db

    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)

    searches = []

    def fake_search(query, max_chunks=None, project_id=None, filters=None, **_):
        searches.append({"query": query, "filters": filters})
        if query.startswith("entity_summary"):
            return []
        name = (filters or {}).get("source_filename", "Apollo_13_Review_Board_Final_Report.pdf")
        return [
            {"text": f"{name}: oxygen tank no. 2 failed from combustion within the tank.",
             "score": 0.99, "metadata": {"source_filename": name}},
            {"text": f"{name}: the thermostatic switches welded shut.",
             "score": 0.97, "metadata": {"source_filename": name}},
        ]

    monkeypatch.setitem(sys.modules, "backend.services.indexing_service",
                        types.SimpleNamespace(search_with_llamaindex=fake_search))
    monkeypatch.setattr(eca, "ContextManager", None)

    manager = object.__new__(eca.EnhancedChatManager)
    manager._context_manager = None
    manager._index_manager = None
    manager._rag_chunker = None
    monkeypatch.setattr(eca, "EnhancedRAGChunker", None)
    manager.stats = {"rag_queries": 0}

    old = datetime.now() - timedelta(days=30)
    with app.app_context():
        db.create_all()
        rows = [
            ("Apollo_17_Mission_Report.pdf", ".pdf", PDF_BYTES_AS_TEXT, 3),
            ("Apollo_16_Mission_Report.pdf", ".pdf", PDF_BYTES_AS_TEXT, 2),
            ("Apollo_13_Review_Board_Final_Report.pdf", ".pdf", PDF_BYTES_AS_TEXT, 1),
            ("Lunar_Rover_Manual.pdf", ".pdf", None, 0),
            ("garden_notes.txt", ".txt", "Tomatoes: water deeply twice a week.", 0),
            ("apollo_trivia.txt", ".txt", "Apollo 13 launched on April 11, 1970.", 0),
        ]
        for name, ext, content, minutes in rows:
            db.session.add(Document(filename=name, path=f"Imports/{name}", type=ext, content=content,
                                    index_status="INDEXED", uploaded_at=old + timedelta(minutes=minutes)))
        db.session.commit()
        yield manager, searches
        db.session.remove()
        db.drop_all()


def test_a_shared_filename_word_no_longer_dumps_pdf_bytes(library):
    manager, _searches = library
    chunks = manager._retrieve_relevant_context(QUESTION, "s1")

    assert chunks, "retrieved passages must reach the prompt"
    for chunk in chunks:
        assert "%PDF" not in chunk["content"]
        assert "\ufffd" not in chunk["content"]
    assert [c["source"] for c in chunks[:2]] == ["Apollo_13_Review_Board_Final_Report.pdf"] * 2
    assert "combustion within the tank" in chunks[0]["content"]


def test_a_weak_text_match_follows_the_retrieved_passages(library):
    manager, _searches = library
    chunks = manager._retrieve_relevant_context(QUESTION, "s1")
    sources = [c["source"] for c in chunks]
    assert sources.index("Complete File: apollo_trivia.txt") > sources.index("Apollo_13_Review_Board_Final_Report.pdf")


def test_a_weak_match_spends_no_per_file_lookup(library):
    manager, searches = library
    manager._retrieve_relevant_context(QUESTION, "s1")
    assert all(not s["filters"] for s in searches)


def test_a_named_pdf_is_answered_from_its_indexed_passages(library):
    manager, searches = library
    chunks = manager._retrieve_relevant_context("Summarize Apollo_17_Mission_Report.pdf", "s1")

    assert {"source_filename": "Apollo_17_Mission_Report.pdf"} in [s["filters"] for s in searches]
    first = chunks[0]
    assert first["source"] == "File passages: Apollo_17_Mission_Report.pdf"
    assert first["metadata"]["is_excerpt"] is True
    assert "MOST RELEVANT PASSAGES" in first["content"]
    assert "COMPLETE FILE CONTENT" not in first["content"]
    assert "Apollo_17_Mission_Report.pdf: oxygen tank no. 2 failed" in first["content"]
    assert "%PDF" not in first["content"]


def test_an_indexed_pdf_without_stored_content_is_still_reachable_by_name(library):
    manager, _searches = library
    files = manager._retrieve_uploaded_files_context("Summarize Lunar_Rover_Manual.pdf", "s1")
    assert [f["source"] for f in files][0] == "File passages: Lunar_Rover_Manual.pdf"


def test_a_named_text_file_leads_with_its_stored_text(library):
    manager, _searches = library
    chunks = manager._retrieve_relevant_context("what is in garden_notes.txt about tomatoes", "s1")
    assert chunks[0]["source"] == "Complete File: garden_notes.txt"
    assert "water deeply twice a week" in chunks[0]["content"]
    assert chunks[0]["metadata"]["named"] is True


def test_per_file_lookups_are_bounded_for_an_analysis_request(library):
    manager, searches = library
    manager._retrieve_uploaded_files_context("analyze the uploaded document", "s1")
    assert sum(1 for s in searches if s["filters"]) == manager.MAX_FILE_PASSAGE_LOOKUPS


def test_upload_route_text_check(tmp_path):
    from backend.api import upload_api

    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.7\n\x00\x01binary")
    notes = tmp_path / "notes.txt"
    notes.write_text("plain words\n")
    assert not upload_api._text_on_disk(str(pdf))
    assert upload_api._text_on_disk(str(notes))
