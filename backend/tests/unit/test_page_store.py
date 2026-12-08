"""The page store: pages written, found with exact filters, replaced and removed; nothing while it is off."""
import pytest

from backend.services import page_store, page_sync


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(page_store, "db_path", lambda: tmp_path / "index.sqlite")
    monkeypatch.setattr(page_store, "enabled", lambda: True)
    monkeypatch.setattr(page_store, "_local", type("L", (), {})())
    return page_store


def _write(kind, source_id, pages):
    page_store.apply([("write", kind, source_id, pages)])


def test_a_page_is_found_by_its_words(store):
    _write("chat", 7, [{"ref": "chat:s1:7", "body": "roast the yams before the marshmallows", "date": "2026-11-26"}])
    hits = store.search("yams marshmallows")
    assert [h["ref"] for h in hits] == ["chat:s1:7"]
    assert "yams" in hits[0]["snippet"]


def test_filters_are_exact(store):
    _write("output", "a", [{"ref": "output:1", "body": "duck in a scarf", "date": "2026-12-06", "project_id": 1}])
    _write("output", "b", [{"ref": "output:2", "body": "duck in a scarf", "date": "2026-12-02", "project_id": 2}])
    _write("output", "c", [{"ref": "output:3", "body": "duck in a scarf", "date": "2026-12-06"}])
    assert {h["ref"] for h in store.search("duck", since="2026-12-06")} == {"output:1", "output:3"}
    in_one = {h["ref"] for h in store.search("duck", project_id=1)}
    assert in_one == {"output:1", "output:3"}  # its own and unscoped pages, never project 2's
    assert {h["ref"] for h in store.search("duck", project_id=1, include_unscoped=False)} == {"output:1"}
    assert store.search("duck", kinds=["chat"]) == []


def test_documents_and_other_pages_are_merged(store):
    _write("doc", 5, [{"ref": "doc:5:p1", "title": "handbook.pdf", "body": "tire pressure 80 to 90 psi"}])
    _write("memory", "m", [{"ref": "memory:m", "body": "road tire pressure preference"}])
    assert {h["kind"] for h in store.search("tire pressure")} == {"doc", "memory"}
    assert [h["kind"] for h in store.search("tire pressure", kinds=["doc"])] == ["doc"]


def test_rewriting_a_source_replaces_its_pages(store):
    _write("doc", 9, [{"ref": "doc:9:p1", "body": "first text"}, {"ref": "doc:9:p2", "body": "second text"}])
    _write("doc", 9, [{"ref": "doc:9:p1", "body": "changed text"}])
    assert store.read("doc:9:p2") is None
    assert store.read("doc:9:p1")["body"] == "changed text"
    page_store.apply([("remove", "doc", 9)])
    assert store.read("doc:9:p1") is None


def test_unchanged_pages_are_not_rewritten(store):
    page = {"ref": "rule:1", "body": "say the tool failed"}
    _write("rule", 1, [page])
    assert page_store.write_source("rule", 1, [page]) == 0


def test_nothing_is_written_or_found_while_off(tmp_path, monkeypatch):
    monkeypatch.setattr(page_store, "db_path", lambda: tmp_path / "index.sqlite")
    monkeypatch.setattr(page_store, "enabled", lambda: False)
    assert page_store.apply([("write", "chat", 1, [{"ref": "chat:s:1", "body": "hello"}])]) == 0
    assert page_store.search("hello") == []
    assert not (tmp_path / "index.sqlite").exists()


def test_quoted_phrases_stay_phrases():
    assert page_store.match_query('the "night ferry" render please') == '"night ferry" OR "render"'


def test_an_output_page_carries_its_prompt_and_kind_words():
    row = {"id": 3, "path": "Images/ImageBatch_12-06-2026_1/images/a.png", "filename": "a.png",
           "file_metadata": '{"source": "batch_generation", "original_prompt": "a grumpy duck"}',
           "uploaded_at": None, "project_id": 4, "client_id": None}
    kind, pages = page_sync.document_pages(row)
    assert kind == "output"
    assert "a grumpy duck" in pages[0]["body"] and "image" in pages[0]["tags"]
    assert pages[0]["project_id"] == 4


def test_a_document_is_cut_into_pages():
    row = {"id": 8, "path": "notes/long.md", "filename": "long.md", "content": "line\n" * 2000, "file_metadata": None}
    kind, pages = page_sync.document_pages(row)
    assert kind == "doc" and len(pages) > 1 and pages[0]["ref"] == "doc:8:p1"


def test_a_tool_output_without_a_row_gets_a_page(store, monkeypatch):
    sent = []
    monkeypatch.setattr(page_sync, "_submit", sent.append)
    page_sync.record_tool_output("edit_image", {"instruction": "give it a blue bow tie"},
                                 {"image_url": "/api/outputs/generated_images/edit_1.png"},
                                 {"chat_session_id": "s9", "project_id": None})
    (_, ops), = sent
    page = ops[0][3][0]
    assert page["ref"] == "outfile:generated_images/edit_1.png" and "blue bow tie" in page["body"]
    assert page["session_id"] == "s9"
