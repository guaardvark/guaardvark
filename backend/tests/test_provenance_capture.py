"""A reply knows what produced it, and the client learns which row it became.

Feedback names one message and flows back to the sources in its provenance,
so every save path must write the block and announce the id.
"""
import os
import sys

import pytest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from flask import Flask
from backend.models import db, LLMMessage, AgentMemory


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _engine(app):
    from backend.services.unified_chat_engine import UnifiedChatEngine
    eng = UnifiedChatEngine.__new__(UnifiedChatEngine)
    eng.app = app
    eng._project_id = None
    eng._request_id = "req-1"
    eng._emit_fn = MagicMock()
    eng._prov = {"request_id": "req-1", "tier": 2, "model": "gemma4:e4b",
                 "memory_ids": ["m1"], "rag_sources": ["notes.pdf"]}
    eng._brain_state = None
    return eng


def test_assistant_save_writes_provenance_and_announces_the_row(app):
    eng = _engine(app)
    steps = [{"iteration": 1, "tool_calls": [{"tool_name": "web_search"}, {"tool_name": "web_search"}]}]
    with patch("backend.services.agent_control_service.get_agent_control_service") as acs:
        acs.return_value.drain_recipe_usage.return_value = {"recipe": {"name": "youtube_search", "fallback": False},
                                                            "agent_tasks": ["open youtube"]}
        new_id = eng._save_message("s1", "assistant", "hello", extra_data={"steps": steps})
    row = db.session.get(LLMMessage, new_id)
    prov = row.extra_data["provenance"]
    assert prov["request_id"] == "req-1"
    assert prov["tier"] == 2
    assert prov["model"] == "gemma4:e4b"
    assert prov["memory_ids"] == ["m1"]
    assert prov["rag_sources"] == ["notes.pdf"]
    assert prov["tools"] == ["web_search"]
    assert prov["recipe"] == {"name": "youtube_search", "fallback": False}
    assert prov["agent_tasks"] == ["open youtube"]
    assert row.extra_data["steps"] == steps, "existing keys survive"
    eng._emit_fn.assert_called_once()
    event, payload = eng._emit_fn.call_args.args
    assert event == "chat:message_saved"
    assert payload == {"session_id": "s1", "request_id": "req-1", "message_id": new_id, "role": "assistant"}


def test_user_save_neither_annotates_nor_announces(app):
    eng = _engine(app)
    new_id = eng._save_message("s1", "user", "hi")
    row = db.session.get(LLMMessage, new_id)
    assert row.extra_data is None
    eng._emit_fn.assert_not_called()


def test_memory_ids_are_popped_once(app):
    from backend.api import memory_api
    m = AgentMemory(id="mem-a", content="the user prefers short answers", source="manual",
                    type="note", importance=0.9, confidence=1.0, status="active")
    db.session.add(m)
    db.session.commit()
    text = memory_api._get_memories_for_context_inner(limit=5, query="short answers")
    assert "short answers" in text
    assert memory_api.pop_last_selected_ids() == ["mem-a"]
    assert memory_api.pop_last_selected_ids() == [], "pop, never peek"


def test_recipe_usage_drains_once():
    from backend.services.agent_control_service import AgentControlService
    svc = AgentControlService.__new__(AgentControlService)
    svc._recipe_usage_buffer = []
    svc.note_recipe_usage("open youtube")
    svc.note_recipe_usage("search cats", "youtube_search", fallback=True)
    assert svc.drain_recipe_usage() == {"agent_tasks": ["open youtube", "search cats"],
                                        "recipe": {"name": "youtube_search", "fallback": True}}
    assert svc.drain_recipe_usage() == {"recipe": None}


def test_brain_persist_turn_announces_assistant_rows_only(app):
    from backend.services.agent_brain import _persist_turn, _brain_provenance
    emit = MagicMock()
    with patch("backend.services.agent_control_service.get_agent_control_service") as acs:
        acs.return_value.drain_recipe_usage.return_value = {"recipe": None}
        prov = _brain_provenance("req-9", 1, None, [{"tools": ["agent_task_execute"]}])
    assert prov == {"request_id": "req-9", "tier": 1, "tools": ["agent_task_execute"], "recipe": None}
    uid = _persist_turn(app, "s2", "user", "ping", None, emit_fn=emit, request_id="req-9")
    aid = _persist_turn(app, "s2", "assistant", "pong", {"provenance": prov}, emit_fn=emit, request_id="req-9")
    assert uid and aid and aid > uid
    emit.assert_called_once_with("chat:message_saved", {
        "session_id": "s2", "request_id": "req-9", "message_id": aid, "role": "assistant"})
    assert db.session.get(LLMMessage, aid).extra_data["provenance"]["tier"] == 1


def test_engine_reuses_the_request_id_it_was_given():
    """The HTTP layer's id must be the one on chat:complete and the saved row."""
    from backend.services.unified_chat_engine import UnifiedChatEngine
    import inspect
    src = inspect.getsource(UnifiedChatEngine.chat)
    assert 'options or {}).get("request_id")' in src


def test_a_reflex_reply_is_persisted_under_the_turn_id(app):
    """Tier 1 used to answer without writing any row; a thumb had nothing to name."""
    from backend.services.agent_brain import AgentBrain
    from backend.services.brain_state import BrainState
    from types import SimpleNamespace
    BrainState.reset()
    try:
        state = BrainState.get_instance()
        state.health.reflexes_loaded = True
        state.health.llm_available = False
        state.health.tools_available = False
        reflex = SimpleNamespace(
            name="greeting",
            handler=lambda msg, match, ctx: SimpleNamespace(
                success=True, response="Hello there.", tool_called=None, tool_params=None),
        )
        state.match_reflex = lambda message: (reflex, None)
        brain = AgentBrain(state=state)
        emit = MagicMock()
        result = brain.process("s3", "hello", {"request_id": "req-http"}, emit, app=app)
        assert result["tier"] == 1 and result["request_id"] == "req-http"
        events = [c.args[0] for c in emit.call_args_list]
        assert events[-1] == "chat:message_saved"
        saved = emit.call_args_list[-1].args[1]
        rows = LLMMessage.query.filter_by(session_id="s3").order_by(LLMMessage.id).all()
        assert [r.role for r in rows] == ["user", "assistant"]
        assert saved["message_id"] == rows[1].id and saved["request_id"] == "req-http"
        prov = rows[1].extra_data["provenance"]
        assert prov["tier"] == 1 and prov["reflex"] == "greeting" and prov["request_id"] == "req-http"
        complete = [c.args[1] for c in emit.call_args_list if c.args[0] == "chat:complete"][0]
        assert complete["request_id"] == "req-http", "the ack, chat:complete and the row agree"
    finally:
        BrainState.reset()


def _passages():
    return {"passages": [
        {"label": "lease.pdf", "source": "lease.pdf", "text": "Rent is due on the first.", "score": 0.91234,
         "page": "4", "section": None, "similarity": 0.7},
        {"label": "Handbook", "source": "ks:Handbook", "text": "Quiet hours start at ten.", "score": None}],
        "notes": {"rag_legs": ["vector", "bm25"]}, "error": None, "failed": False}


def test_a_reply_keeps_the_passages_it_was_given_and_the_page_gets_them(app):
    eng = _engine(app)
    prompt = eng._format_passages(_passages())
    assert "Rent is due on the first." in prompt
    new_id = eng._save_message("s1", "assistant", "On the first.")
    kept = db.session.get(LLMMessage, new_id).extra_data["provenance"]["rag_passages"]
    assert kept == [
        {"source": "lease.pdf", "text": "Rent is due on the first.", "page": "4", "score": 0.912, "similarity": 0.7},
        {"source": "Handbook", "text": "Quiet hours start at ten."}]
    _, payload = eng._emit_fn.call_args.args
    assert payload["passages"] == {"items": kept, "legs": ["vector", "bm25"]}


def test_a_reply_given_no_passages_announces_none(app):
    eng = _engine(app)
    eng._format_passages({"passages": [], "notes": {}, "error": None, "failed": False})
    eng._save_message("s1", "assistant", "hello")
    assert "passages" not in eng._emit_fn.call_args.args[1]


def test_the_search_says_where_each_passage_is(monkeypatch):
    from backend.services.unified_chat_engine import UnifiedChatEngine
    eng = UnifiedChatEngine.__new__(UnifiedChatEngine)
    eng._project_id = None
    monkeypatch.setattr("backend.services.knowledge_sources.retrieve_from_sources", lambda q: [])
    monkeypatch.setattr("backend.services.indexing_service.search_with_llamaindex", lambda *a, **k: {
        "results": [{"text": "Rent is due.", "score": 0.4, "rerank_score": 0.9, "vector_score": 0.7,
                     "metadata": {"source_filename": "lease.pdf", "page_label": "4", "heading_path": "Payment > Rent"}}],
        "trace": {"legs": ["vector", "bm25"], "error": None}})
    found = eng._find_passages("when is rent due")
    assert found["notes"]["rag_legs"] == ["vector", "bm25"]
    assert found["passages"] == [{"label": "lease.pdf", "source": "lease.pdf", "text": "Rent is due.", "score": 0.9,
                                  "page": "4", "section": "Payment > Rent", "similarity": 0.7}]


def test_feedback_keeps_the_scores_and_leaves_the_text_on_the_message():
    from types import SimpleNamespace
    from backend.services.feedback_teacher import _provenance_of
    row = SimpleNamespace(extra_data={"provenance": {"rag_sources": ["a.pdf"], "rag_scores": [0.9],
                                                     "rag_passages": [{"source": "a.pdf", "text": "long"}]}})
    assert _provenance_of(row) == {"rag_sources": ["a.pdf"], "rag_scores": [0.9]}
    assert "rag_passages" in row.extra_data["provenance"], "the message keeps them"


def test_a_reply_names_the_files_its_passages_came_from(app):
    eng = _engine(app)
    found = _passages()
    found["passages"][0]["document_id"] = "doc_12_ab3f"
    found["passages"].append({"label": "lease.pdf", "source": "lease.pdf", "text": "Late fee is $40.",
                              "score": 0.5, "document_id": "12"})
    eng._format_passages(found)
    new_id = eng._save_message("s1", "assistant", "On the first.")
    prov = db.session.get(LLMMessage, new_id).extra_data["provenance"]
    assert prov["given_from"] == [{"document_id": 12, "source": "lease.pdf", "passages": 2, "relevance": 0.912}]


def _search_result(monkeypatch, names, text="Rent is due. " * 45, query="late fee in lease.pdf"):
    import backend.tools.rag_tools as rag_tools
    monkeypatch.setattr(rag_tools, "is_mcp_transport", lambda tool: False)
    monkeypatch.setattr(rag_tools, "search_with_llamaindex", lambda *a, **k: {"trace": {"legs": ["vector"]}, "results": [
        {"text": text, "score": 0.5, "rerank_score": round(0.9 - n / 100, 2),
         "metadata": {"source_filename": name, "document_id": f"doc_{doc_id}_x"}} for n, (doc_id, name) in enumerate(names)]})
    return rag_tools.KnowledgeSearchTool().execute(query, top_k=len(names))


def test_a_search_call_records_only_the_passages_the_model_read(monkeypatch):
    """Nine long passages do not fit the tool's window: the cut ones are not
    counted, also when the question itself names the file."""
    from backend.services.unified_chat_engine import _given_from
    from backend.utils.agent_output_parser import format_tool_result_for_llm
    result = _search_result(monkeypatch, [(3, "a & b.md")] * 8 + [(4, "lease.pdf")])
    whole = format_tool_result_for_llm("search_knowledge_base", result, format="xml")
    assert "passages_from" not in whole, "the record is for the page, not the prompt"
    shown = whole[:4000]
    read = shown.count("] a & b.md")
    assert 0 < read < 8 and "lease.pdf" in shown
    assert _given_from(result, shown) == {"given_from": [
        {"document_id": 3, "source": "a & b.md", "passages": read, "relevance": 0.9}]}
    assert [f["document_id"] for f in _given_from(result, whole)["given_from"]] == [3, 4]
    result.success = False
    assert _given_from(result, whole) == {}


def test_reading_on_in_a_cut_result_records_the_passages_read(monkeypatch, tmp_path):
    from backend.services import research_workspace as rw
    from backend.services.unified_chat_engine import _given_from
    from backend.tools.research_tools import ReadResultTool
    monkeypatch.setattr(rw, "_session_dir", lambda session_id: tmp_path)
    result = _search_result(monkeypatch, [(3, "a.md"), (4, "b.md"), (5, "c.md")], text="one\ntwo\nthree")
    kept = rw.keep("s1", "search_knowledge_base", {}, result.output, result.metadata["passages_from"])
    lines = result.output.split("\n")
    two = next(n for n, line in enumerate(lines, 1) if line.startswith("[2]"))
    read = ReadResultTool().execute(id=kept["id"], start_line=two + 1, end_line=two + 2, _agent_context={"session_id": "s1"})
    assert [f["document_id"] for f in _given_from(read, read.output)["given_from"]] == [4]
    found = ReadResultTool().execute(id=kept["id"], pattern=r"^\[3\]", _agent_context={"session_id": "s1"})
    assert [f["document_id"] for f in _given_from(found, found.output)["given_from"]] == [5]


def test_an_agent_run_records_the_files_its_tools_read(monkeypatch):
    from backend.services.agent_executor import AgentResult, AgentStep
    result = _search_result(monkeypatch, [(3, "a.md"), (3, "a.md")])
    steps = [AgentStep(iteration=1, observations=[{"tool": "search_knowledge_base", "result": result.to_dict()},
                                                  {"tool": "web_search", "result": {"success": True, "output": "x", "metadata": None}}])]
    assert AgentResult(final_answer="ok", steps=steps).files_given() == [
        {"document_id": 3, "source": "a.md", "passages": 2, "relevance": 0.9}]


def test_a_document_read_from_disk_is_recorded_as_that_document(app, monkeypatch, tmp_path):
    from backend import config
    from backend.models import Document
    from backend.services.document_path_resolver import document_at
    from backend.services.indexing_service import files_given
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path))
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "lease.pdf").write_text("x")
    db.session.add(Document(id=9, filename="lease.pdf", path="a/lease.pdf"))
    db.session.commit()
    assert files_given(document_at(tmp_path / "a" / "lease.pdf"), "text") == [{"document_id": 9, "source": "lease.pdf"}]
    assert document_at(tmp_path / "a" / "other.pdf") == [] and document_at("/etc/hosts") == []
