"""Run-level taint, outcome checks and file undo, through the tool registry."""

import os

import pytest

from backend.services import file_undo, outcome_verifier, run_taint
from backend.services.agent_tools import BaseTool, ToolParameter, ToolRegistry, ToolResult
from backend.utils.agent_output_parser import format_tool_result_for_llm


class _Reader(BaseTool):
    name = "page_reader"
    description = "reads a page"
    read_only = True
    reads_outside = "a web page"
    parameters = {}

    def execute(self, **kwargs):
        return ToolResult(success=True, output="page text")


class _Writer(BaseTool):
    name = "file_writer"
    description = "writes a file"
    read_only = False
    parameters = {
        "path": ToolParameter(name="path", type="string", required=True, description="where"),
        "text": ToolParameter(name="text", type="string", required=False, description="what"),
    }

    def file_effects(self, params):
        return [{"op": "write", "path": params["path"]}]

    def execute(self, **kwargs):
        if kwargs.get("text") is not None:
            with open(kwargs["path"], "w", encoding="utf-8") as f:
                f.write(kwargs["text"])
        return ToolResult(success=True, output="written")


class _Deleter(BaseTool):
    name = "file_deleter"
    description = "deletes a file"
    read_only = False
    parameters = {"path": ToolParameter(name="path", type="string", required=True, description="which")}

    def file_effects(self, params):
        return [{"op": "delete", "path": params["path"]}]

    def execute(self, **kwargs):
        os.remove(kwargs["path"])
        return ToolResult(success=True, output="deleted")


@pytest.fixture
def registry(tmp_path, monkeypatch):
    import backend.config as cfg
    monkeypatch.setattr(cfg, "STORAGE_DIR", str(tmp_path / "data"))
    monkeypatch.delenv(run_taint.ENV_VAR, raising=False)
    reg = ToolRegistry()
    for cls in (_Reader, _Writer, _Deleter):
        reg.register(cls())
    return reg


# --- taint ---------------------------------------------------------------

def test_taint_is_off_by_default(registry, monkeypatch):
    monkeypatch.setattr(run_taint, "_cached", None)
    run_taint.note_tool_result("run-off", registry.get_tool("page_reader"))
    assert run_taint.sources("run-off") == ["a web page"]
    assert run_taint.approval_reason("run-off", registry.get_tool("file_writer")) is None


def test_tainted_run_asks_for_changes_only(registry, monkeypatch):
    monkeypatch.setenv(run_taint.ENV_VAR, "true")
    writer, reader = registry.get_tool("file_writer"), registry.get_tool("page_reader")
    assert run_taint.approval_reason("run-a", writer) is None
    run_taint.note_tool_result("run-a", reader)
    reason = run_taint.approval_reason("run-a", writer)
    assert reason and "a web page" in reason
    assert run_taint.approval_reason("run-a", reader) is None
    assert run_taint.approval_reason("run-b", writer) is None
    run_taint.clear("run-a")
    assert run_taint.approval_reason("run-a", writer) is None


def test_chat_card_asks_past_a_standing_approval(registry, monkeypatch):
    from backend.services import unified_chat_engine as uce
    monkeypatch.setenv(run_taint.ENV_VAR, "true")
    writer = registry.get_tool("file_writer")
    assert uce._needs_card("s-taint", writer, "file_writer", {}, {"file_writer"}) is False
    run_taint.note_tool_result("s-taint", registry.get_tool("page_reader"))
    try:
        assert uce._needs_card("s-taint", writer, "file_writer", {}, {"file_writer"}) is True
        detail = uce._approval_detail(writer, "file_writer", {}, session_id="s-taint")
        assert detail["taint"] is True and "a web page" in detail["warning"]
    finally:
        uce.clear_task_scoped_tool_grants("s-taint")
    assert uce._needs_card("s-taint", writer, "file_writer", {}, set()) is False


# --- outcome checks ------------------------------------------------------

def test_a_write_that_did_not_happen_is_a_failure(registry, tmp_path):
    result = registry.execute_tool("file_writer", path=str(tmp_path / "never.txt"))
    assert result.success is False
    assert "does not exist" in result.error
    assert result.metadata["verification"]["ok"] is False
    assert "does not exist" in format_tool_result_for_llm("file_writer", result)


def test_a_real_write_is_confirmed(registry, tmp_path):
    result = registry.execute_tool("file_writer", path=str(tmp_path / "a.txt"), text="hello")
    assert result.success is True
    assert result.metadata["verification"]["ok"] is True
    assert "Checked:" in format_tool_result_for_llm("file_writer", result, format="xml")


def test_checks_can_be_turned_off(registry, tmp_path, monkeypatch):
    monkeypatch.setenv(outcome_verifier.ENV_VAR, "off")
    result = registry.execute_tool("file_writer", path=str(tmp_path / "never.txt"))
    assert result.success is True and "verification" not in (result.metadata or {})


def test_exit_code_and_page_status():
    class _Tool(BaseTool):
        name = "probe"
        description = "probe"
        read_only = False
        parameters = {}

        def outcome_checks(self, params, result):
            return result.metadata["specs"]

    def run(specs):
        result = ToolResult(success=True, output="ok", metadata={"specs": specs})
        return outcome_verifier.verify(_Tool(), {}, result)

    assert run([{"kind": "exit_code", "code": 0}])["ok"] is True
    assert run([{"kind": "exit_code", "code": 2}])["ok"] is False
    assert run([{"kind": "page_loaded", "url": "u", "status": 404}])["ok"] is False
    assert run([{"kind": "page_loaded", "url": "u", "status": None}])["ok"] is None
    assert run([{"kind": "process_running", "pid": os.getpid()}])["ok"] is True


# --- undo ----------------------------------------------------------------

def test_overwrite_is_undone_exactly(registry, tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("original")
    os.chmod(target, 0o640)
    before = os.stat(target)
    result = registry.execute_tool("file_writer", path=str(target), text="replaced")
    undo = result.metadata["undo"]
    assert undo["undoable"] and target.read_text() == "replaced"
    assert file_undo.undo(undo["id"])["undone"] is True
    after = os.stat(target)
    assert target.read_text() == "original"
    assert (after.st_mode, after.st_mtime_ns) == (before.st_mode, before.st_mtime_ns)
    assert file_undo.undo(undo["id"])["undone"] is False


def test_new_file_is_removed_and_delete_is_restored(registry, tmp_path):
    created = tmp_path / "new.txt"
    made = registry.execute_tool("file_writer", path=str(created), text="x").metadata["undo"]
    assert file_undo.undo(made["id"])["undone"] and not created.exists()

    doomed = tmp_path / "keep.txt"
    doomed.write_text("keep me")
    gone = registry.execute_tool("file_deleter", path=str(doomed)).metadata["undo"]
    assert not doomed.exists()
    assert file_undo.undo(gone["id"])["undone"] and doomed.read_text() == "keep me"


def test_a_file_changed_since_asks_first(registry, tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("original")
    undo = registry.execute_tool("file_writer", path=str(target), text="replaced").metadata["undo"]
    target.write_text("edited by a person")
    answer = file_undo.undo(undo["id"])
    assert answer["undone"] is False and answer["conflicts"][0]["path"] == str(target)
    assert target.read_text() == "edited by a person"
    assert file_undo.undo(undo["id"], force=True)["undone"] is True
    assert target.read_text() == "original"


def test_only_the_last_actions_are_kept(registry, tmp_path, monkeypatch):
    monkeypatch.setattr(file_undo, "MAX_ACTIONS", 3)
    ids = []
    for n in range(5):
        path = tmp_path / f"f{n}.txt"
        path.write_text("x")
        ids.append(registry.execute_tool("file_deleter", path=str(path)).metadata["undo"]["id"])
    kept = [a["id"] for a in file_undo.list_actions()]
    assert kept == list(reversed(ids[-3:]))
    assert file_undo.undo(ids[0]).get("missing") is True
    assert sorted(d for d in os.listdir(file_undo.holding_dir()) if len(d) == 16) == sorted(ids[-3:])


def test_an_action_over_the_size_cap_runs_without_a_copy(registry, tmp_path, monkeypatch):
    monkeypatch.setattr(file_undo, "MAX_ACTION_BYTES", 4)
    path = tmp_path / "big.bin"
    path.write_bytes(b"0123456789")
    result = registry.execute_tool("file_deleter", path=str(path))
    assert result.success and not path.exists()
    assert result.metadata["undo"]["undoable"] is False and result.metadata["undo"]["reason"]
