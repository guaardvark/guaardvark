"""A batch CSV request writes the table its template describes, or says why not.

A stand-in LLM returns a fixed reply; the generate_csv tool, its table writer
and the file are real, in a temporary outputs folder.
"""

import csv
from types import SimpleNamespace

import pytest

from backend.services.unified_file_generation import (
    GenerationRequest,
    GenerationType,
    UnifiedFileGenerationService,
)
from backend.tools.generation_tools import CSVGeneratorTool

HEADER = "title,content,summary,date_created,category,tags,author,status"
ROWS = "\n".join(f'Sail {n},"Canvas, number {n}",Short {n},2026-01-0{n},rigging,"a, b",Dana,draft' for n in (1, 2, 3))


class _LLM:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def chat(self, messages):
        self.prompts.append(messages[0].content)
        return SimpleNamespace(message=SimpleNamespace(content=self.reply))


@pytest.fixture
def batch(tmp_path, monkeypatch):
    """Runs one batch request; returns (result, the prompts the model was sent)."""
    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr("backend.services.csv_table_writer.time.sleep", lambda s: None)

    def run(reply, template="general", **spec):
        llm = _LLM(reply)
        monkeypatch.setattr(CSVGeneratorTool, "_get_llm", lambda self: llm)
        spec = {"description": "sails for small boats", "row_count": 3, **spec}
        request = GenerationRequest(GenerationType.CSV_BATCH, "sails.csv", spec, template_name=template)
        return UnifiedFileGenerationService().generate(request), llm.prompts

    return run


def test_the_file_holds_the_rows_and_the_templates_columns(batch, tmp_path):
    result, prompts = batch(f"{HEADER}\n{ROWS}")
    assert result.success, result.error_message
    assert result.output_path == str(tmp_path / "csv" / "sails.csv")
    with open(result.output_path, newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == HEADER.split(",")
    assert [row[0] for row in rows[1:]] == ["Sail 1", "Sail 2", "Sail 3"]
    assert result.metadata["rows_generated"] == 3
    assert result.metadata["template_used"] == "general"
    assert "sails for small boats" in prompts[0] and HEADER in prompts[0]


def test_other_columns_than_the_templates_are_not_a_success(batch):
    result, _ = batch("name,price\nJib,10\nGenoa,20\nSpinnaker,30")
    assert not result.success
    assert "['name', 'price']" in result.error_message


def test_a_model_that_writes_no_table_is_not_a_success(batch, tmp_path):
    result, _ = batch("")
    assert not result.success and "empty reply" in result.error_message
    assert result.output_path is None
    assert not (tmp_path / "csv" / "sails.csv").exists()


@pytest.mark.parametrize("template, description, used", [
    ("generic", "blog articles about sails", "wordpress"),
    ("generic", "sails", "general"),
])
def test_a_request_without_a_template_gets_the_one_that_fits(batch, template, description, used):
    result, _ = batch("", template=template, description=description)
    assert result.metadata["template_used"] == used


@pytest.mark.parametrize("change, reason", [
    ({"template": "nonesuch"}, "template_name must be one of"),
    ({"description": " "}, "description"),
])
def test_a_request_that_cannot_be_met_asks_the_model_nothing(batch, change, reason):
    result, prompts = batch(f"{HEADER}\n{ROWS}", **change)
    assert not result.success and reason in result.error_message
    assert prompts == []


def test_a_long_table_returns_the_job_that_writes_it(batch, monkeypatch):
    sent = {}

    def request_json(method, path, payload=None, **_):
        sent.update(path=path, **payload)
        return SimpleNamespace(data={"task_id": 71})

    monkeypatch.setattr("backend.utils.backend_http.request_json", request_json)
    result, prompts = batch("", row_count=500)
    assert result.success and result.job_id == "71" and result.output_path is None
    assert sent["path"] == "/api/night-shift/jobs" and sent["arguments"]["row_count"] == 500
    assert prompts == []
