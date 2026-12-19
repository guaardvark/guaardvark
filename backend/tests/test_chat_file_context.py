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


def test_upload_route_text_check(tmp_path):
    from backend.api import upload_api

    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.7\n\x00\x01binary")
    notes = tmp_path / "notes.txt"
    notes.write_text("plain words\n")
    assert not upload_api._text_on_disk(str(pdf))
    assert upload_api._text_on_disk(str(notes))
