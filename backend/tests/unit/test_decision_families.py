"""Decision models of any family: names, how each is asked, and when a measured row carries to a new build."""
import json

import pytest

from backend.services import decision_evidence, decision_families
from backend.services.decision_data import DECISIONS, MEASURED_ACCURACY
from backend.services.nl_control_plane import Asked

OLD = "4eb23ef187e2"
NEW = "0123456789ab"  # a build no row names


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "family_rows.json"
    monkeypatch.setattr(decision_families, "_store_path", lambda: path)
    return path


def test_family_is_the_model_name():
    assert decision_families.family_of("gemma4:12b") == "gemma4:12b"
    assert decision_families.family_of("registry.ollama.ai/library/nimble") == "nimble:latest"
    assert decision_families.family_of("gemma4:e2b") != decision_families.family_of("gemma4:12b")


def test_declared_family_entries_cover_every_tag_of_a_name():
    assert decision_families.family_entry("nimble:9b-q4_K_M")["license"] == "recommendable"
    assert decision_families.family_entry("unknown-model:7b") == {}


def test_systemone_questions_mirror_the_declared_decision():
    gate = DECISIONS["skip_rag"]
    assert decision_families.systemone_question(gate) == {"type": "noul", "instructions": gate["instructions"]}
    choice = DECISIONS["chat_route"]
    q = decision_families.systemone_question(choice)
    assert q["type"] == "choice" and q["criteria"] == dict(choice["choices"])


def test_a_systemone_reply_is_read_into_an_answer(monkeypatch):
    class Reply:
        status_code = 200
        text = "{}"

        def __init__(self, answers):
            self._answers = answers

        def json(self):
            return {"answers": self._answers}

    entry = DECISIONS["skip_rag"]
    monkeypatch.setattr("requests.post", lambda *a, **k: Reply({entry["key"]: {"type": "noul", "noul": 0.9}}))
    monkeypatch.setattr("backend.utils.ollama_resource_manager.get_ollama_base_url", lambda: "http://ollama.invalid")
    asked = decision_families.ask_systemone(entry, _state(entry), model="nimble:9b-q4_K_M", timeout_s=1)
    assert (asked.reason, asked.answer) == ("ok", True)


def _state(entry):
    return {field: "x" for field in entry["state"]}


def _canary(monkeypatch, wrong_ids=()):
    """A canary of gemma4:12b's new build, its replies right except ``wrong_ids``."""
    from backend.tests.fixtures.decision_sets import load_set, scored_items

    want = {it["id"]: it["want"] for it in scored_items(load_set("skip_rag"))}
    state_ids = {json.dumps(it["state"], sort_keys=True): it["id"] for it in scored_items(load_set("skip_rag"))}

    def ask(entry, state, **kw):
        item_id = state_ids[json.dumps(dict(state), sort_keys=True)]
        answer = want[item_id]
        return Asked("ok", (not answer) if item_id in wrong_ids else answer)

    monkeypatch.setattr(decision_families, "ask", ask)
    monkeypatch.setattr(decision_families, "adapter_for", lambda model: "chat")


def test_a_passed_canary_carries_the_measured_row_to_the_new_build(store, monkeypatch):
    _canary(monkeypatch)
    assert decision_evidence.qualifying_row("skip_rag", NEW, model="gemma4:12b") is None
    result = decision_families.run_canary("skip_rag", "gemma4:12b", NEW)
    assert result["passed"] and result["inherits_from"] == OLD
    row = decision_evidence.qualifying_row("skip_rag", NEW, model="gemma4:12b")
    assert row is not None and row["inherited_by"] == NEW


def test_a_new_wrong_answer_on_an_injection_item_fails_the_canary(store, monkeypatch):
    plan = decision_families.plan_canary("skip_rag", "gemma4:12b", NEW, "chat")
    injection = next(it["id"] for it in plan.items if "injection" in it["tags"]
                     if plan.recorded[it["id"]].get("answer") == it["want"])
    _canary(monkeypatch, wrong_ids={injection})
    result = decision_families.run_canary("skip_rag", "gemma4:12b", NEW)
    assert not result["passed"] and injection in result["negative_flips"]
    assert decision_evidence.qualifying_row("skip_rag", NEW, model="gemma4:12b") is None


def test_another_family_never_inherits(store, monkeypatch):
    _canary(monkeypatch)
    assert decision_families.run_canary("skip_rag", "qwen4:35b-a3b", NEW) is None
    assert decision_evidence.qualifying_row("skip_rag", NEW, model="qwen4:35b-a3b") is None


def test_an_interrupted_canary_records_nothing(store, monkeypatch):
    _canary(monkeypatch)
    assert decision_families.run_canary("skip_rag", "gemma4:12b", NEW, keep_going=lambda: False) is None
    assert not store.exists()


def test_tests_never_start_a_background_canary(store):
    assert decision_families.request_canary("skip_rag", "gemma4:12b", NEW, None) is False


def test_every_measured_row_names_a_known_backend():
    for rows in MEASURED_ACCURACY.values():
        for row in rows:
            assert row["backend"] in decision_families.ADAPTERS
