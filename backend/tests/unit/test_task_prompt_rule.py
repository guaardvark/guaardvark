"""The Prompt Rule a Jobs-page job chose reaches the generic runner's model call."""

import json
import types

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.services import task_scheduler
from backend.services.task_scheduler import system_with_rule, task_rule_id, task_rule_text, with_rule


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rules (id INTEGER PRIMARY KEY, rule_text TEXT, is_active BOOLEAN)"))
        conn.execute(text("INSERT INTO rules VALUES (1, '  Answer in French.  ', 1), (2, 'Unused.', 0)"))
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def test_rule_id_from_dict_string_and_object():
    assert task_rule_id({"workflow_config": {"prompt_rule_id": 3}}) == 3
    assert task_rule_id({"workflow_config": json.dumps({"prompt_rule_id": "4"})}) == 4
    assert task_rule_id(types.SimpleNamespace(workflow_config='{"prompt_rule_id": 5}')) == 5
    assert task_rule_id({"workflow_config": None}) is None
    assert task_rule_id({"workflow_config": "not json"}) is None
    assert task_rule_id({"workflow_config": {"prompt_rule_id": None}}) is None


def test_rule_text_only_for_an_active_rule(session):
    assert task_rule_text({"workflow_config": {"prompt_rule_id": 1}}, session) == "Answer in French."
    assert task_rule_text({"workflow_config": {"prompt_rule_id": 2}}, session) == ""
    assert task_rule_text({"workflow_config": {"prompt_rule_id": 99}}, session) == ""
    assert task_rule_text({"workflow_config": {}}, session) == ""


def test_prompt_and_system_composition():
    assert with_rule("Write a poem", "Answer in French.") == "Answer in French.\n\nWrite a poem"
    assert with_rule("Write a poem", "") == "Write a poem"
    assert system_with_rule("You write code.", "Use tabs.") == "You write code.\n\nUse tabs."
    assert system_with_rule("You write code.", "") == "You write code."


def test_unified_runner_sends_the_rule_before_the_prompt(session, monkeypatch):
    from backend.tasks import unified_task_executor as executor

    sent = {}

    class FakeLLM:
        def complete(self, prompt):
            sent["prompt"] = prompt
            return "Un poème"

    monkeypatch.setattr(executor, "get_db_session", lambda: session)
    monkeypatch.setattr("backend.utils.ollama_resource_manager.build_ollama", lambda *a, **k: FakeLLM())
    session.close = lambda: None  # the fixture closes it

    task = {"id": 1, "name": "Poem", "prompt_text": "Write a poem", "workflow_config": {"prompt_rule_id": 1}}
    out = executor._generate_llm_content(task, "any-model", lambda *a: None)

    assert out == "Un poème"
    assert sent["prompt"] == "Answer in French.\n\nWrite a poem"


def test_unified_runner_without_a_rule_sends_the_prompt_alone(session, monkeypatch):
    from backend.tasks import unified_task_executor as executor

    sent = {}

    class FakeLLM:
        def complete(self, prompt):
            sent["prompt"] = prompt
            return "ok"

    monkeypatch.setattr(executor, "get_db_session", lambda: session)
    monkeypatch.setattr("backend.utils.ollama_resource_manager.build_ollama", lambda *a, **k: FakeLLM())
    session.close = lambda: None

    executor._generate_llm_content({"id": 2, "name": "x", "prompt_text": "Write a poem"}, "m", lambda *a: None)
    assert sent["prompt"] == "Write a poem"


def test_scheduler_code_path_puts_the_rule_in_the_system_message(session, monkeypatch):
    sent = {}

    class FakeLLM:
        def chat(self, messages):
            sent["messages"] = messages
            return types.SimpleNamespace(message=types.SimpleNamespace(content="print(1)"))

    monkeypatch.setattr("backend.utils.ollama_resource_manager.build_ollama", lambda *a, **k: FakeLLM())
    monkeypatch.setattr(task_scheduler, "db", types.SimpleNamespace(session=session))

    task = types.SimpleNamespace(
        id=3, name="Script", prompt_text="Print one", description="", output_filename="one.py",
        workflow_config='{"prompt_rule_id": 1}',
    )
    assert task_scheduler._generate_code_file_fallback(task, "m") == "print(1)"
    assert sent["messages"][0].content.endswith("\n\nAnswer in French.")
    assert "Print one" in sent["messages"][1].content


def test_a_long_rule_is_cut_to_the_cap(session):
    session.execute(text("INSERT INTO rules VALUES (3, :t, 1)"), {"t": "x" * (task_scheduler.MAX_RULE_CHARS + 500)})
    got = task_rule_text({"workflow_config": {"prompt_rule_id": 3}}, session)
    assert len(got) == task_scheduler.MAX_RULE_CHARS


def test_a_failed_read_rolls_the_session_back():
    calls = []

    class BrokenSession:
        def execute(self, *a, **k):
            raise RuntimeError("relation does not exist")

        def rollback(self):
            calls.append("rollback")

    assert task_rule_text({"workflow_config": {"prompt_rule_id": 1}}, BrokenSession()) == ""
    assert calls == ["rollback"]
