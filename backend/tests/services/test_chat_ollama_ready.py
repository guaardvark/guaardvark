"""A chat turn checks Ollama and its chat model before it starts.

Replaced here: Ollama's /api/tags answer (requests.get as ollama_resource_manager
reads it), its answer about one model through the chat client
(ollama_resource_manager.chat_client_has_model) and the plugin start (plugin_bridge._try_start_plugin, which calls the
plugin manager). The stage lookup, the gating, the wait, the engine's check and
the arrival save against a real (in-memory) database are real.
"""
from types import SimpleNamespace

import pytest
import requests
from flask import Flask

from backend.models import LLMMessage, db
from backend.services import chat_turn, plugin_bridge
from backend.services.plugin_bridge import JOB_SERVICE_START_ENV
from backend.services.unified_chat_engine import UnifiedChatEngine
from backend.utils import ollama_resource_manager as orm


pytestmark = pytest.mark.real_chat_check


class Ollama:
    """Whether Ollama answers, what it has, and which starts were asked for."""

    def __init__(self):
        self.up = True
        self.models = ["gemma4:e4b"]
        self.started = []
        self.refuse = None
        # Names Ollama answers to without listing them, and whether the chat
        # client's own address answers while /api/tags does not.
        self.unlisted = []
        self.client_up = None

    def get(self, url, timeout=None, **kw):
        if not self.up:
            raise requests.ConnectionError("connection refused")
        assert url.endswith("/api/tags")
        body = {"models": [{"name": name} for name in self.models]}
        return SimpleNamespace(ok=True, status_code=200, json=lambda: body)

    def has(self, model, timeout=None):
        if not (self.up if self.client_up is None else self.client_up):
            return None
        return model in self.models or model in self.unlisted

    def start(self, plugin_id, **kw):
        self.started.append(plugin_id)
        if self.refuse:
            return False, self.refuse
        self.up = True
        return True, "started"


@pytest.fixture
def ollama(monkeypatch):
    svc = Ollama()
    monkeypatch.setattr(orm.requests, "get", svc.get)
    monkeypatch.setattr(orm, "chat_client_has_model", svc.has)
    monkeypatch.setattr(plugin_bridge, "_try_start_plugin", svc.start)
    import backend.services.gpu_memory_orchestrator as gmo
    monkeypatch.setattr(gmo, "get_orchestrator", lambda: SimpleNamespace(prepare_for_stage=lambda c, s: {}))
    monkeypatch.setattr(plugin_bridge, "_stage_wait_s", lambda c, s: 0.0)
    for name in (JOB_SERVICE_START_ENV, "GUAARDVARK_PLUGIN_AUTO_ORCHESTRATOR", "GUAARDVARK_MCP_PROCESS",
                 "GUAARDVARK_DOCKER"):
        monkeypatch.delenv(name, raising=False)
    import backend.plugins.plugin_manager as pm
    monkeypatch.setattr(pm, "ollama_is_external", lambda: False)
    return svc


def _engine(model="gemma4:e4b"):
    engine = object.__new__(UnifiedChatEngine)
    engine.llm = SimpleNamespace(model=model)
    return engine


def _blocker(engine):
    events = []
    return engine._chat_model_blocker(lambda event, data: events.append((event, data))), events


# ── the helpers ────────────────────────────────────────────────────────────

def test_tags_are_none_only_when_ollama_does_not_answer(ollama):
    assert orm.ollama_tags_if_up() == [{"name": "gemma4:e4b"}]
    ollama.models = []
    assert orm.ollama_tags_if_up() == []
    ollama.up = False
    assert orm.ollama_tags_if_up() is None
    assert orm._ollama_tags() == []


def test_missing_model_message_keeps_its_docker_wording(monkeypatch):
    err = "model 'gemma4:e4b' not found (status code: 404)"
    monkeypatch.delenv("GUAARDVARK_DOCKER", raising=False)
    assert "ollama pull gemma4:e4b" in orm.missing_model_user_message(err)
    assert "docker compose" not in orm.missing_model_user_message(err)
    monkeypatch.setenv("GUAARDVARK_DOCKER", "1")
    assert "docker compose exec ollama ollama pull gemma4:e4b" in orm.missing_model_user_message(err)
    assert orm.missing_model_name(err) == "gemma4:e4b"
    assert orm.missing_model_name("EOF") is None and orm.missing_model_user_message("EOF") is None


def test_down_message_names_the_reason_and_the_step(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_DOCKER", raising=False)
    text = orm.ollama_down_user_message("plugin 'ollama' is user-disabled")
    assert "user-disabled" in text and "Plugins page" in text
    assert "Start your Ollama" in orm.ollama_down_user_message("anything", external=True)
    monkeypatch.setenv("GUAARDVARK_DOCKER", "1")
    assert "docker compose up -d ollama" in orm.ollama_down_user_message()


# ── the stage ──────────────────────────────────────────────────────────────

def test_a_chat_turn_starts_ollama_unless_switched_off(monkeypatch):
    monkeypatch.delenv(JOB_SERVICE_START_ENV, raising=False)
    assert plugin_bridge.plugins_for_stage("chat", "answering") == ["ollama"]
    assert plugin_bridge.job_service_start_enabled("chat") is True
    monkeypatch.setenv(JOB_SERVICE_START_ENV, "0")
    assert plugin_bridge.job_service_start_enabled("chat") is False


# ── the engine's check ─────────────────────────────────────────────────────

def test_a_ready_model_passes_and_nothing_is_started(ollama):
    blocked, events = _blocker(_engine())
    assert blocked is None and ollama.started == [] and events == []


def test_a_name_without_a_tag_is_latest(ollama):
    ollama.models = ["llama3:latest"]
    assert _blocker(_engine("llama3"))[0] is None


def test_a_stopped_ollama_is_started_and_the_turn_goes_on(ollama):
    ollama.up = False
    blocked, events = _blocker(_engine())
    assert blocked is None
    assert ollama.started == ["ollama"]
    assert events == [("chat:thinking", {"iteration": 0, "status": "Starting Ollama..."})]


def test_a_start_that_fails_is_refused_with_the_reason(ollama):
    ollama.up = False
    ollama.refuse = "plugin 'ollama' is user-disabled"
    blocked, _ = _blocker(_engine())
    assert blocked["code"] == "ollama_down" and blocked["external"] is False
    assert "user-disabled" in blocked["reason"] and "user-disabled" in blocked["error"]


def test_the_switch_off_is_refused_and_named(ollama, monkeypatch):
    ollama.up = False
    monkeypatch.setenv(JOB_SERVICE_START_ENV, "0")
    blocked, _ = _blocker(_engine())
    assert blocked["code"] == "ollama_down" and JOB_SERVICE_START_ENV in blocked["reason"]
    assert ollama.started == []


def test_an_ollama_the_person_runs_is_marked_external(ollama, monkeypatch):
    ollama.up = False
    ollama.refuse = "could not start 'ollama': Nothing answers"
    # The card's switch lives in .env, which this machine's own file would answer for.
    import backend.plugins.plugin_manager as pm
    monkeypatch.setattr(pm, "ollama_is_external", lambda: True)
    blocked, events = _blocker(_engine())
    assert blocked["code"] == "ollama_down" and blocked["external"] is True
    assert "Start your Ollama" in blocked["error"]
    # Nothing here starts it, and the person is not told it is being started.
    assert ollama.started == [] and events == []


def test_a_missing_chat_model_is_named(ollama):
    ollama.models = ["qwen3.5:4b"]
    blocked, _ = _blocker(_engine("gemma4:e4b"))
    assert blocked["code"] == "model_missing" and blocked["model"] == "gemma4:e4b"
    assert "gemma4:e4b" in blocked["error"]
    assert ollama.started == []


def test_a_name_ollama_answers_to_without_listing_it_passes(ollama):
    ollama.models = ["gemma4:e4b"]
    ollama.unlisted = ["library/gemma4:e4b"]
    assert _blocker(_engine("library/gemma4:e4b"))[0] is None
    assert _blocker(_engine("library/other:1b"))[0]["code"] == "model_missing"


def test_a_chat_client_on_another_address_that_answers_passes(ollama):
    ollama.up = False
    ollama.client_up = True
    blocked, events = _blocker(_engine())
    assert blocked is None and ollama.started == [] and events == []
    assert _blocker(_engine("absent:1b"))[0]["code"] == "model_missing"
    assert ollama.started == []


def test_a_started_ollama_without_the_model_is_still_refused(ollama):
    ollama.up = False
    ollama.models = []
    blocked, _ = _blocker(_engine())
    assert ollama.started == ["ollama"] and blocked["code"] == "model_missing"


# ── a picture sent with the turn ───────────────────────────────────────────

def test_a_picture_with_no_model_that_sees_is_refused_with_the_install(ollama, monkeypatch):
    from backend.services import unified_chat_engine as uce
    from backend.utils import chat_utils
    monkeypatch.setattr(chat_utils, "is_vision_model", lambda name: name == "sees:1b")
    ollama.models = ["gemma4:e4b", "qwen3.5:4b"]
    blocked = uce.picture_reader_blocker("qwen3.5:4b")
    assert blocked["code"] == "vision_model_missing" and blocked["model"]
    assert blocked["model"] in blocked["error"]
    # The chat model reads it itself, or another installed model does.
    assert uce.picture_reader_blocker("sees:1b") is None
    ollama.models.append("sees:1b")
    assert uce.picture_reader_blocker("qwen3.5:4b") is None


def test_a_picture_is_not_refused_when_ollama_cannot_be_asked(ollama, monkeypatch):
    from backend.services import unified_chat_engine as uce
    from backend.utils import chat_utils
    monkeypatch.setattr(chat_utils, "is_vision_model", lambda name: False)
    ollama.up = False
    assert uce.picture_reader_blocker("qwen3.5:4b") is None


# ── the tiers that bypass the engine ───────────────────────────────────────

def _brain(model="gemma4:e4b"):
    from backend.services.agent_brain import AgentBrain
    brain = object.__new__(AgentBrain)
    brain.state = SimpleNamespace(
        llm=SimpleNamespace(model=model), active_model=model, tool_registry=None,
        max_agent_iterations=3,
        health=SimpleNamespace(llm_available=True, tools_available=True),
    )
    return brain


def _no_run(monkeypatch):
    """Fail the test if a refused turn reaches the executor or the screen loop."""
    import backend.services.agent_executor as agent_executor

    def never(*a, **kw):
        raise AssertionError("a refused turn was run")
    monkeypatch.setattr(agent_executor, "AgentExecutor", never)
    import backend.services.agent_control_service as acs
    monkeypatch.setattr(acs, "get_agent_control_service", never)


def test_tier3_without_the_chat_model_is_refused_before_it_runs(ollama, monkeypatch):
    _no_run(monkeypatch)
    ollama.models = ["qwen3.5:4b"]
    events = []
    result = _brain()._deliberate("s1", "first search, then summarize", {}, lambda e, d: events.append((e, d)),
                                  app=None, request_id="r1")
    assert result["success"] is False and result["code"] == "model_missing" and result["tier"] == 3
    assert events == [("chat:error", {"error": result["error"], "code": "model_missing", "model": "gemma4:e4b",
                                      "session_id": "s1", "request_id": "r1"})]


def test_tier3_starts_a_stopped_ollama_like_a_plain_turn(ollama):
    ollama.up = False
    events = []
    assert _brain()._turn_refusal(lambda e, d: events.append((e, d)), "s1", "r1") is None
    assert ollama.started == ["ollama"]


def test_tier3_does_not_refuse_a_registry_path_name_or_another_address(ollama):
    ollama.unlisted = ["library/gemma4:e4b"]
    assert _brain("library/gemma4:e4b")._turn_refusal(lambda e, d: None, "s1", "r1") is None
    ollama.up = False
    ollama.client_up = True
    assert _brain()._turn_refusal(lambda e, d: None, "s1", "r1") is None
    assert ollama.started == []


def _screen_turn(brain, monkeypatch, *, display_up, need=None):
    import backend.api.agent_control_api as api
    import backend.utils.agent_display_utils as display
    import backend.utils.platform as platform
    monkeypatch.setattr(platform, "screen_agent_available", lambda: True)
    monkeypatch.setattr(display, "probe_display_socket", lambda *a: display_up)
    monkeypatch.setattr(display, "start_agent_display_if_needed", lambda: display_up)
    monkeypatch.setattr(api, "display_install_need", lambda: need)
    monkeypatch.setattr(type(brain), "_screen_task_by_decision", lambda self, m, o: True)
    events = []
    result = brain._screen_direct("s1", "open the browser and search", {}, lambda e, d: events.append((e, d)),
                                  app=None, request_id="r1")
    return result, events


def test_a_screen_turn_without_the_chat_model_is_refused_before_it_runs(ollama, monkeypatch):
    _no_run(monkeypatch)
    ollama.models = []
    result, events = _screen_turn(_brain(), monkeypatch, display_up=True)
    assert result["code"] == "model_missing" and events[-1][0] == "chat:error"


def test_a_screen_turn_without_the_display_packages_offers_the_install(ollama, monkeypatch):
    _no_run(monkeypatch)
    need = {"success": False, "code": "display_packages_missing", "error": "needs xvfb",
            "missing_apt_packages": ["xvfb"], "missing_pip_packages": [], "install_method": "pkexec",
            "can_auto_install": True, "manual_command": None}
    result, events = _screen_turn(_brain(), monkeypatch, display_up=False, need=need)
    assert result["success"] is False and result["code"] == "display_packages_missing"
    name, payload = events[-1]
    assert name == "chat:error" and payload["missing_apt_packages"] == ["xvfb"]
    assert payload["install_method"] == "pkexec" and payload["session_id"] == "s1"


def test_a_display_that_does_not_start_is_refused_with_the_step(ollama, monkeypatch):
    _no_run(monkeypatch)
    result, _ = _screen_turn(_brain(), monkeypatch, display_up=False, need=None)
    assert result["code"] == "display_down" and "Agent Display" in result["error"]


# ── the same message sent again ────────────────────────────────────────────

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
    with chat_turn._ARRIVED_LOCK:
        chat_turn._ARRIVED.pop("s1", None)


def _rows():
    return [(m.role, m.content) for m in LLMMessage.query.filter_by(session_id="s1").order_by(LLMMessage.id)]


def test_a_resend_adopts_the_unanswered_row(app):
    first = chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=1, message="hello")
    chat_turn.forget_arrived_question("s1", 1)
    again = chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=2, message="hello",
                                               options={"resend": True})
    assert again == first and _rows() == [("user", "hello")]
    assert chat_turn.arrived_question("s1", "hello") == first


def test_a_resend_after_a_reply_is_a_new_message(app):
    chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=1, message="hello")
    chat_turn.forget_arrived_question("s1", 1)
    db.session.add(LLMMessage(session_id="s1", role="assistant", content="hi"))
    db.session.commit()
    chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=2, message="hello",
                                       options={"resend": True})
    assert _rows() == [("user", "hello"), ("assistant", "hi"), ("user", "hello")]


def test_without_resend_the_same_text_is_saved_twice(app):
    chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=1, message="hello")
    chat_turn.forget_arrived_question("s1", 1)
    chat_turn.save_question_on_arrival(app, session_id="s1", turn_mark=2, message="hello")
    assert _rows() == [("user", "hello"), ("user", "hello")]
