"""A shared picture in chat: the chat model's answer decides what runs, and the tool gets the
request the model wrote, never the person's sentence. The model and the tools are stubbed."""
import json

import pytest

from backend.services import chat_decisions as cd
from backend.services import unified_chat_engine as uce
from backend.services.agent_tools import ToolResult
from backend.services.infographic_generator import InfographicGenerator, InfographicSpec, nearest_aspect
from backend.services.prompt_token_budget import estimate_prompt_tokens

ALL = list(cd.PICTURE_ACTION_TOOLS)
PNG = "iVBORw0KGgo="
FACTS = ["Launch: July 16, 1969", "Saturn V height: 363 feet"]
PLAN = {
    "facts": FACTS, "skip": [], "improve": ["The grey text is hard to read; the new page uses white on navy."],
    "title": "Apollo 11", "labels": FACTS, "footer": "", "scene": "A rocket over the Moon, navy sky.",
    "style": "flat_vector", "aspect": "4:5",
}


class _LLM:
    model = "sees:4b"


class _Registry:
    def __init__(self, missing=()):
        self.missing, self.ran = set(missing), []

    def execute_tool(self, name, **params):
        self.ran.append((name, params))
        return ToolResult(success=True, output="made")

    def get_tool(self, name):
        return None if name in self.missing else object()

    def list_tools(self):
        return [t for t in cd.PICTURE_ACTION_TOOLS.values() if t and t not in self.missing]


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """An engine whose model answers from ``replies`` and whose tools record their calls."""
    picture = tmp_path / "shared.png"
    picture.write_bytes(b"png")
    sees = {"yes": True}
    engine = object.__new__(uce.UnifiedChatEngine)
    engine.registry, engine.llm, engine._prov = _Registry(), _LLM(), {}
    engine.replies, engine.asked, engine.ran, engine.sees = [], [], engine.registry.ran, sees

    def ask(messages, schema, session_id, emit_fn, max_tokens):
        engine.asked.append(messages)
        return engine.replies.pop(0)

    def run(tool, params, session_id, emit_fn, request_id, message, options=None):
        engine.ran.append((tool, params))
        return {"response": "made"}

    class Generator:
        def fact_page_model(self):
            return "krea2-turbo"

        def label_limit(self, model_id):
            return 5

    monkeypatch.setattr(engine, "_ask_about_picture", ask, raising=False)
    monkeypatch.setattr(engine, "_save_message", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(engine, "_run_direct_tool_execution", run, raising=False)
    monkeypatch.setattr(engine, "_materialize_attached_image",
                        lambda: str(picture) if engine._image_data else None, raising=False)
    monkeypatch.setattr(engine, "_use_render_time_model", lambda emit: None, raising=False)
    monkeypatch.setattr(engine, "_chat_model_blocker", lambda emit: None, raising=False)
    monkeypatch.setattr(engine, "_load_history", lambda *a, **k: [], raising=False)
    monkeypatch.setattr(engine, "_describe_attached_images",
                        lambda images, message, session_id: ["A poster about Apollo 11."], raising=False)
    monkeypatch.setattr("backend.utils.chat_utils.is_vision_model", lambda model: sees["yes"])
    monkeypatch.setattr("backend.utils.chat_utils.vision_model_need", lambda: None)
    monkeypatch.setattr("backend.services.infographic_generator.get_infographic_generator", lambda: Generator())
    monkeypatch.setattr("backend.services.media_director.verbatim_prompts_enabled", lambda: False)
    monkeypatch.setattr(uce, "_media_requires_explicit_command", lambda: False)
    monkeypatch.setattr(uce, "resolve_chat_image_model", lambda: "auto")
    monkeypatch.setattr(uce, "_SESSION_PICTURE_TALK", {})
    monkeypatch.setattr(uce, "_SESSION_LAST_EDIT", {})
    monkeypatch.setattr(uce, "_SESSION_IMAGE_FOCUS", set())
    monkeypatch.delenv("GUAARDVARK_INSTALL_SET", raising=False)

    def say(message, *replies, picture=True, **options):
        engine._image_data, engine._image_url = (PNG if picture else None), None
        engine._picture_action = engine._picture_descriptions = None
        engine.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        engine.ran.clear()
        engine.asked.clear()
        return engine._run_shortcut(message, "s1", options, lambda *a, **k: None, "r1")

    engine.say, engine.picture = say, str(picture)
    return engine


def _decided(action, request=""):
    return {"why": "because", "action": action, "request": request}


@pytest.mark.parametrize("message, action, request_text, tool, expected", [
    ("make the sky purple", "edit", "Recolor the sky purple; keep the tower.", "edit_image",
     {"instruction": "Recolor the sky purple; keep the tower."}),
    ("turn this into a video", "video", "A rocket on its pad, slow push in.", "generate_video",
     {"prompt": "A rocket on its pad, slow push in."}),
    ("make a 3D model of this", "model_3d", "", "generate_3d_model", {}),
    ("one like this, but a teapot", "new_picture", "A white teapot on a wooden table.", "generate_image",
     {"prompt": "A white teapot on a wooden table."}),
    ("just the cup", "cut_out", "", "remove_background", {}),
])
def test_the_decided_action_runs_with_the_written_request(chat, message, action, request_text, tool, expected):
    assert chat.say(message, _decided(action, request_text))["response"]
    (ran, params), = chat.ran
    assert ran == tool
    assert {k: params.get(k) for k in expected} == expected
    assert message not in params.values()
    assert chat._prov["picture_turn"]["why"] == "because"


def test_a_better_infographic_carries_the_facts(chat):
    chat.say("make a better infographic than this", _decided("infographic", "A clearer Apollo 11 page."), PLAN)
    (tool, params), = chat.ran
    assert tool == "generate_infographic"
    assert params["labels"] == FACTS and params["improve"] and params["left_out"] == []
    assert "make a better infographic than this" not in json.dumps(params)
    assert all(m[-1]["images"] == [PNG] for m in chat.asked)


def test_another_version_takes_its_facts_from_the_shared_picture(chat, tmp_path):
    chat.say("make a better infographic than this", _decided("infographic", "x"), PLAN)
    made = tmp_path / "made.png"
    made.write_bytes(b"made")
    uce._remember_session_image("s1", str(made))
    chat.say("try again", _decided("infographic", "Another version."), PLAN, picture=False)
    decided, planned = (m[-1]["images"] for m in chat.asked)
    assert decided == [uce._picture_base64(str(made))] and planned == [uce._picture_base64(chat.picture)]


def test_no_plan_leaves_the_turn_to_the_chat_model(chat):
    assert chat.say("make a better infographic than this", _decided("infographic", "x"), "not json") is None
    assert chat.ran == []


@pytest.mark.parametrize("reply", [_decided("answer"), "", "{}", _decided("edit"), _decided("dance", "x")])
def test_a_question_or_no_usable_answer_goes_to_the_chat_model(chat, reply):
    assert chat.say("make sense of the blue part for me", reply) is None
    assert chat.ran == []


def test_a_message_about_something_else_is_not_taken_for_an_edit(chat):
    assert chat.say("add 15 and 20", _decided("other")) is None
    assert chat.ran == []


def test_the_next_message_is_decided_with_the_same_picture(chat):
    chat.say("nice", _decided("answer"))
    chat.say("make it warmer", _decided("edit", "Warm the light."), picture=False)
    assert chat.ran == [("edit_image", {**chat.ran[0][1], "instruction": "Warm the light."})]
    assert chat.ran[0][1]["image"] == chat.picture


def test_the_talk_ends_when_the_message_moves_on(chat):
    chat.say("nice", _decided("answer"))
    chat.say("what is 15% of 80", _decided("other"), picture=False)
    chat.say("and of 90", picture=False)
    assert chat.asked == []


def test_a_message_without_a_picture_asks_nothing(chat):
    chat.say("what is the capital of Australia?", picture=False)
    assert chat.asked == []


def test_a_command_and_a_wordless_picture_ask_nothing(chat):
    chat.say("Describe this image.")
    chat.say("/vision what is this")
    assert chat.asked == []


def test_a_model_that_cannot_see_reads_a_description(chat):
    chat.sees["yes"] = False
    chat.say("make a better infographic than this", _decided("infographic", "x"), PLAN)
    for messages in chat.asked:
        assert "images" not in messages[-1]
        assert "A poster about Apollo 11." in messages[-1]["content"]
    assert chat.ran[0][0] == "generate_infographic"


def test_only_what_can_run_is_offered():
    registry = _Registry(missing=["generate_3d_model"])
    assert "model_3d" not in cd.picture_actions(registry.get_tool)
    kept = cd.picture_actions(registry.get_tool, commands_only=True)
    assert set(kept) == {"answer", "other", "edit", "cut_out", "extend"}


def _plan(max_labels=8, **changes):
    return cd.read_infographic_answer(json.dumps({**PLAN, **changes}), max_labels=max_labels)


def test_a_forgotten_fact_goes_on_the_page_or_is_named():
    assert _plan(labels=["Launch Date"], facts=FACTS + FACTS)["labels"] == FACTS
    crowded = _plan(labels=["Launch Date", "Height"], max_labels=1)
    assert crowded["labels"] == FACTS[:1] and crowded["left_out"] == FACTS[1:]


def test_a_fact_the_person_asked_to_drop_stays_off():
    plan = _plan(labels=FACTS[:1], skip=FACTS[1:])
    assert plan["labels"] == FACTS[:1] and plan["left_out"] == []


def test_a_fact_in_other_words_stays_and_a_changed_number_is_put_right():
    facts = ["Crew: Neil Armstrong, Buzz Aldrin, Michael Collins", "Time walking on the Moon: 2 h 31 min",
             "Saturn V height: 363 feet"]
    labels = ["Crew: Armstrong, Aldrin, Collins", "On the Moon: 2h 31m", "Saturn V: 336 feet"]
    plan = _plan(facts=facts, labels=labels, max_labels=3)
    assert plan["labels"] == [*labels[:2], facts[2]] and plan["left_out"] == []


@pytest.mark.parametrize("facts, message, footer", [
    ([], "make an infographic from this", ""),
    ([], "make a flyer from this, call 555-0142", "Call 555-0142"),
])
def test_a_source_nobody_gave_is_dropped(facts, message, footer):
    reply = json.dumps({**PLAN, "facts": facts, "footer": "Call 555-0142"})
    assert cd.read_infographic_answer(reply, max_labels=8, message=message)["footer"] == footer


def test_words_the_picture_did_not_have_are_the_models_own():
    assert _plan(facts=[])["own_words"] is True
    assert _plan()["own_words"] is False


@pytest.mark.parametrize("size, aspect", [((900, 1200), "4:5"), ((1920, 1080), "16:9"), ((1080, 2400), "9:16"),
                                          ((1000, 980), "1:1"), ((600, 400), "3:2")])
def test_the_page_takes_the_shape_of_the_shared_picture(size, aspect):
    assert nearest_aspect(*size) == aspect


def test_a_page_is_planned_with_no_more_labels_than_were_measured():
    generator = InfographicGenerator()
    assert generator.label_limit("krea2-turbo") == 5 and generator.label_limit("zimage-turbo") == 4


@pytest.mark.parametrize("installed, chosen", [
    (["krea2-turbo", "moss-image", "zimage-turbo"], "moss-image"), (["krea2-turbo", "zimage-turbo"], "krea2-turbo"),
    (["zimage-turbo"], "zimage-turbo"),
])
def test_a_page_of_facts_goes_to_the_model_that_spelled_them(monkeypatch, installed, chosen):
    generator = InfographicGenerator()
    monkeypatch.setattr(generator, "models", lambda: [
        {"id": i, "name": i, "default": True, "installed": i in installed, "commercial_blocked": False}
        for i in ("krea2-turbo", "moss-image", "zimage-turbo")])
    assert generator.fact_page_model() == chosen
    assert generator.default_model() == installed[0]


def test_facts_split_by_a_small_model_are_put_together():
    plan = _plan(
        facts=["Apollo 11 facts", "Launch:", "July 16, 1969", "Crew:", "Neil Armstrong,", "Buzz Aldrin",
               "Moon rock brought back:", "47.5 pounds"],
        labels=["Apollo 11 Launch & Landing Dates", "Crew Members: Armstrong, Aldrin", "Moon Rock Sample Weight:"],
        title="Apollo 11 Facts")
    assert plan["labels"] == ["Launch: July 16, 1969", "Crew Members: Armstrong, Aldrin",
                              "Moon rock brought back: 47.5 pounds"]


def test_labels_split_by_a_small_model_are_put_together():
    plan = _plan(labels=["Launch Date:", "July 16, 1969", "Crew Members:"], max_labels=3)
    assert plan["labels"] == ["Launch Date: July 16, 1969", FACTS[1]] and plan["left_out"] == []


def test_a_lone_word_is_not_a_fact():
    plan = _plan(facts=["title", "label", *FACTS])
    assert plan["labels"] == FACTS and plan["left_out"] == []


@pytest.fixture
def press(monkeypatch, tmp_path):
    """InfographicGenerator with the render, the card and the reader stubbed."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    generator, drawn = InfographicGenerator(), []

    def render(prompt, *, seed, output_dir, **kwargs):
        path = tmp_path / f"raw_{seed}.png"
        path.write_bytes(b"png")
        drawn.append(seed)
        return SimpleNamespace(image_path=str(path))

    generator.render_still = render
    generator.models = lambda: [{"id": "zimage-turbo", "name": "Z", "installed": True, "default": True,
                                 "commercial_blocked": False}]
    generator.canvas = lambda aspect, model: (64, 64)
    monkeypatch.setattr("backend.services.infographic_generator._output_dir", lambda: tmp_path)
    monkeypatch.setattr("backend.services.gpu_resource_policy.gpu_session_when_free", lambda *a, **k: nullcontext())
    monkeypatch.setattr("backend.services.gpu_resource_policy.compositor_vram_reserve_mb", lambda: 0)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", lambda: SimpleNamespace(
        _vram_estimate_mb=lambda *a: 1, _ram_estimate_gb=lambda *a: 1))
    monkeypatch.setattr("backend.services.output_registration.register_file", lambda *a, **k: None)
    generator.drawn, generator.folder = drawn, tmp_path
    return generator


@pytest.mark.parametrize("errors, drawn, kept, wrong", [
    ([[]], [7], 7, []), ([["a"], []], [7, 8], 8, []), ([["a"], ["a", "b"]], [7, 8], 7, ["a"]),
])
def test_a_page_with_a_wrong_text_is_drawn_once_more(press, errors, drawn, kept, wrong):
    readings = iter(errors)
    press.misdrawn = lambda path, spec: next(readings)
    made = press.generate(InfographicSpec(title="T", scene="S"), seed=7, attempts=2)
    assert press.drawn == drawn and made["seed"] == kept and made["misdrawn"] == wrong
    assert [p.name for p in press.folder.glob("*.png")] == [made["filename"]]


def test_one_attempt_is_not_read_back(press):
    press.misdrawn = lambda path, spec: pytest.fail("read")
    assert press.generate(InfographicSpec(title="T", scene="S"), seed=7)["misdrawn"] == []


@pytest.mark.parametrize("page, wrong", [
    ('{"texts": ["Launch:\\nJuly 16, 1969", "Saturn V", "height: 363 feet"]}', []),
    ('{"texts": ["Launch: July 20, 1969", "Saturn V height: 363 feet"]}', FACTS[:1]),
])
def test_the_page_is_compared_letter_by_letter(monkeypatch, tmp_path, page, wrong):
    from PIL import Image
    from backend.utils.vision_analyzer import VisionAnalyzer, VisionResult
    monkeypatch.setattr("backend.utils.chat_utils.vision_model_need", lambda: None)
    monkeypatch.setattr(VisionAnalyzer, "__init__", lambda self: None)
    monkeypatch.setattr(VisionAnalyzer, "analyze_images",
                        lambda self, *a, **k: VisionResult(description=page, success=True, model_used="m"))
    Image.new("RGB", (8, 8)).save(tmp_path / "p.png")
    assert InfographicGenerator.misdrawn(tmp_path / "p.png", InfographicSpec(callouts=FACTS)) == wrong


def test_a_long_scene_gives_way_to_the_words_on_the_page():
    spec = InfographicSpec(title="Apollo 11", scene="a wide navy sky " * 200, callouts=FACTS, footer="nasa.gov")
    text = spec.prompt_for("krea2-turbo")
    assert estimate_prompt_tokens(text) <= 512
    assert all(words in text for words in [*FACTS, "nasa.gov", "Apollo 11"])
    short = InfographicSpec(title="Apollo 11", scene="A rocket.")
    assert short.prompt_for("krea2-turbo") == short.compose_prompt()
