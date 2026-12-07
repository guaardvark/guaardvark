"""The inbound MCP audit record: what it holds and where it is written."""

import json
import logging
from types import SimpleNamespace

import pytest

from backend.mcp import audit


@pytest.fixture
def audit_file(tmp_path, monkeypatch):
    path = tmp_path / "mcp_audit.log"
    monkeypatch.setattr(audit, "audit_log_path", lambda: path)
    monkeypatch.setattr(audit, "_file_path", None)
    monkeypatch.setattr(audit, "_file_failed", False)
    monkeypatch.setattr(audit, "_transport", "stdio")
    return path


def _ctx(name="claude-code", version="2.1"):
    info = SimpleNamespace(name=name, version=version)
    return SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(client_info=info)))


def test_a_call_leaves_one_line_naming_the_tool_client_and_arguments(audit_file, caplog):
    with caplog.at_level(logging.INFO, logger="guaardvark.mcp.audit"):
        with audit.audit_call("tools/call", "generate_image", ctx=_ctx(), arguments={"prompt": "x" * 900}) as rec:
            rec["outcome"], rec["error_code"] = "error", "timeout"
    (line,) = audit_file.read_text().splitlines()
    record = json.loads(line)
    assert (record["method"], record["target"], record["client"]) == ("tools/call", "generate_image", "claude-code/2.1")
    assert (record["principal"], record["outcome"], record["error_code"]) == ("stdio-local", "error", "timeout")
    assert len(record["arguments"]) == audit.MAX_ARGUMENT_CHARS + 1 and record["latency_ms"] >= 0
    assert "tools/call generate_image -> error [timeout]" in caplog.text and "claude-code/2.1" in caplog.text


def test_a_handler_that_named_its_failure_keeps_it_when_it_raises(audit_file):
    with pytest.raises(FileNotFoundError):
        with audit.audit_call("resources/read", "guaardvark://outputs/x") as rec:
            rec["outcome"], rec["error_code"] = "error", "not_found"
            raise FileNotFoundError("x")
    with pytest.raises(ValueError):
        with audit.audit_call("resources/list", "outputs"):
            raise ValueError("bad cursor")
    first, second = (json.loads(line) for line in audit_file.read_text().splitlines())
    assert (first["outcome"], first["error_code"]) == ("error", "not_found")
    assert (second["outcome"], second["error_code"], second["client"]) == ("exception", "ValueError", None)


def test_the_http_transport_is_named_and_a_large_file_is_moved_aside(audit_file, monkeypatch):
    audit_file.write_bytes(b"x" * 64)
    monkeypatch.setattr(audit, "MAX_LOG_BYTES", 32)
    audit.set_transport("http")
    with audit.audit_call("tools/call", "inspect_gpu", ctx=_ctx(), arguments={}):
        pass
    assert json.loads(audit_file.read_text())["principal"] == "http"
    assert audit_file.with_name("mcp_audit.log.1").read_bytes() == b"x" * 64


def test_an_unwritable_log_folder_does_not_fail_the_call(tmp_path, monkeypatch, audit_file):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(audit, "audit_log_path", lambda: blocker / "sub" / "mcp_audit.log")
    with audit.audit_call("tools/call", "inspect_gpu"):
        pass


def test_secrets_in_arguments_are_redacted(audit_file):
    with audit.audit_call(
        "tools/call",
        "fetch_url",
        arguments={"url": "https://example.com", "api_key": "super-secret-value", "header": "Bearer tok123456789"},
    ):
        pass
    record = json.loads(audit_file.read_text())
    assert "super-secret-value" not in record["arguments"]
    assert "tok123456789" not in record["arguments"]
    assert "***" in record["arguments"]
