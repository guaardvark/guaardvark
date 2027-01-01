"""The Director's scene form: one brief to a row of shots, and the one call every planner makes."""
from __future__ import annotations

import json

import pytest

from backend.services import director_service as director
from backend.utils import ollama_resource_manager as orm

RANGER = {"id": "P1", "called": "the ranger", "looks": "a lean woman in her fifties with a gray braid",
          "wears": "an olive shirt and dusty boots"}
BOY = {"id": "P2", "called": "the boy", "looks": "a freckled boy of ten", "wears": "wearing a red cap"}


def _shot(action="P1 walks toward us with her head down.", who=("P1",), **more):
    return {"who": list(who), "framing": "wide shot", "action": action, "around": "pines on both sides",
            "detail": "a torn map in her pocket", **more}


def _plan(*shots, people=(RANGER,), **more):
    return {"title": "t", "people": list(people), "look": "dusk", "shots": list(shots), **more}


@pytest.fixture
def replies(monkeypatch):
    """Queue the model's replies; what it was asked is kept."""
    queue, asked = [], []

    def ask(messages, schema, **kw):
        asked.append((messages, schema, kw))
        return json.loads(json.dumps(queue.pop(0))), {"seconds": 1.0}

    monkeypatch.setattr(director, "ask", ask)
    monkeypatch.setattr(director, "scene_model", lambda preferred=None: preferred or "gemma4:12b")
    return queue, asked


def _brief(shots=1, **more):
    return director.DirectorBrief(mode=director.DirectorMode.SCENE, concept="a heartbroken ranger", num_shots=shots, **more)


def test_every_picture_describes_the_same_person_in_the_same_clothes(replies):
    queue, _ = replies
    queue.append(_plan(_shot(), _shot("The path bends past a stump.")))
    first, second = director.plan(_brief(2)).shots
    whole = "a lean woman in her fifties with a gray braid, wearing an olive shirt and dusty boots"
    assert first.prompt == (f"Wide shot. The ranger, {whole}, walks toward us with her head down. Pines on both sides. "
                            "A torn map in her pocket.")
    # Listed in the shot and not named by its action: the picture still shows her.
    assert second.prompt.startswith(f"Wide shot. The ranger, {whole}. The path bends past a stump.")


DEPOT = {"called": "the bus depot", "looks": "a long brick hall with a wet concrete floor", "holds": ["a green ticket booth by the door", "two parked buses"]}


def test_every_picture_describes_the_same_place_and_a_close_one_only_names_it(replies):
    queue, _ = replies
    queue.append(_plan(_shot(), _shot(framing="full shot"), _shot(framing="close-up"), place=DEPOT))
    wide, full, close = (s.prompt for s in director.plan(_brief(3)).shots)
    whole = ("The place is the bus depot, a long brick hall with a wet concrete floor, with a green ticket booth by the door and "
             "two parked buses.")
    assert whole in wide and whole in full
    assert whole not in close and "In the bus depot." in close


def test_a_close_picture_keeps_the_words_of_the_fixed_things_it_shows():
    room = {"called": "motel room", "looks": "a small room with beige wallpaper", "holds": ["a wooden dresser against the far wall", "a brass lamp in the corner"]}
    text = director.picture_text(_shot("Light crosses the dresser.", who=(), framing="close-up"), [], room)
    assert "In the motel room, with a wooden dresser." in text and "lamp" not in text


def test_someone_seen_from_behind_has_no_face_in_the_words():
    ranger = {**RANGER, "face": "a crooked nose"}
    back = [{"id": "P1", "seen": "back"}]
    front = director.picture_text(_shot(who=[{"id": "P1", "seen": "face"}]), [ranger])
    behind = director.picture_text(_shot("P1 walks on.", who=back), [ranger])
    assert "a crooked nose" in front and "behind" not in front
    assert behind.startswith("Wide shot from behind, the ranger's back to us. The ranger, seen from behind,") and "nose" not in behind
    assert "an olive shirt" in behind
    both = director.picture_text(_shot("P1 and P2 walk on.", who=[*back, {"id": "P2", "seen": "back"}]), [ranger, BOY])
    assert both.startswith("Wide shot from behind, their backs to us.")
    # One turned away from us and one facing us: only the first is without a face.
    boy = {**BOY, "face": "a gap in his teeth"}
    one = director.picture_text(_shot("P1 listens to P2.", who=[*back, {"id": "P2", "seen": "face"}]), [ranger, boy])
    assert one.startswith("Wide shot. The ranger, seen from behind,") and "nose" not in one and "a gap in his teeth" in one


def test_people_keep_their_side_of_the_picture(replies):
    queue, asked = replies
    ranger, boy = {**RANGER, "at": "left"}, {**BOY, "at": "right"}
    both = [{"id": "P1", "seen": "side"}, {"id": "P2", "seen": "side"}]
    queue.append(_plan(_shot("P1 talks to P2.", who=both), _shot("P2 answers P1.", who=both), _shot(who=both[:1]), people=(ranger, boy)))
    first, second, alone = (s.prompt for s in director.plan(_brief(3)).shots)
    for text in (first, second):
        assert "The ranger, on the left of the picture, a lean" in text.replace("the ranger, on", "The ranger, on")
        assert "the boy, on the right of the picture, a freckled" in text.replace("The boy, on", "the boy, on")
    assert "of the picture" not in alone
    assert "of the picture" not in director.picture_text(_shot("P1 talks to P2.", who=both), [ranger, boy], keep_sides=False)
    # Both at one side goes back, and is not written when it stays.
    same = _plan(_shot("P1 talks to P2.", who=both), people=(ranger, {**boy, "at": "left"}))
    queue += [same, same]
    result = director.plan(_brief())
    assert "own side of the picture" in asked[-1][0][-1]["content"] and "of the picture" not in result.shots[0].prompt


def test_a_single_picture_is_asked_for_neither_place_nor_side():
    staged, single = (director.scene_schema(1, director.SceneForm(staged=x))["properties"] for x in (True, False))
    assert "place" in staged and "place" not in single
    who = [x["shots"]["items"]["properties"]["who"]["items"] for x in (staged, single)]
    assert who[0]["properties"]["seen"]["enum"] == ["face", "side", "back"] and who[1]["type"] == "string"
    assert "at" in staged["people"]["items"]["properties"] and "at" not in single["people"]["items"]["properties"]
    assert director._scene_system(director.SceneForm(staged=False)) == director._SCENE_SYSTEM
    text = director._scene_system(director.SceneForm())
    assert all(new in text for _, new in director._STAGED_LINES) and "hair and face" not in text


def test_a_film_that_moves_writes_each_shot_in_its_own_place(replies):
    queue, asked = replies
    dock = {"id": "L2", "called": "the dock", "looks": "gray planks over still water", "holds": ["a rope coil by a post", "a red buoy"]}
    queue.append(_plan(_shot(where="L1"), _shot("P1 sits down.", where="L2"), places=[{"id": "L1", **DEPOT}, dock]))
    first, second = (s.prompt for s in director.plan(_brief(2, scene=director.SceneForm(max_places=3))).shots)
    assert "the bus depot" in first and "the dock" not in first and "gray planks" in second and "brick" not in second
    system, schema = asked[0][0][0]["content"], asked[0][1]["properties"]
    assert '"places" are where it happens' in system and '"place" is the one place' not in system and '"where": the id' in system
    assert schema["places"]["maxItems"] == 3 and "place" not in schema
    assert list(schema).index("closes_at") < list(schema).index("places") and "opens_at" not in director.scene_schema(1, director.SceneForm())["properties"]
    assert schema["shots"]["items"]["properties"]["where"]["enum"] == ["L1", "L2", "L3"]


@pytest.mark.parametrize("opens, closes, where, says", [
    ("the burned trail", "the ground under the shoot", ("L1", "L1"), None),
    ("the workshop", "the farm", ("L1", "L2", "L1"), "tell the brief to its end"),
    ("the workshop", "the farm", ("L1", "L2"), None),
    ("the diner booth", "the diner door", ("L1", "L1"), None),
    ("her kitchen", "her kitchen", ("L1", "L1"), None),
])
def test_a_film_that_closes_elsewhere_gets_there(opens, closes, where, says):
    places = [{"id": x, **DEPOT} for x in sorted(set(where))]
    data = _plan(*(_shot(f"P1 does step {i}.", where=x) for i, x in enumerate(where)), places=places, opens_at=opens, closes_at=closes)
    problems = director._scene_problems(data, len(where), _brief(len(where)), director.SceneForm(max_places=4))
    assert (says in problems[0]) if says else problems == []


@pytest.mark.parametrize("color, hair, says", [
    ("dark brown", "dark hair tied in a tight bun", "dark brown hair tied in a tight bun"),
    ("gray", "cropped hair", "cropped gray hair"),
    ("black", "black hair in a low bun", "black hair in a low bun"),
    ("red", "two long braids", "red hair, two long braids"),
    ("bald", "a bare head", "bald"),
    ("brown", "hair under a straw hat", "brown hair under a straw hat"),
])
def test_every_picture_says_the_color_of_someones_hair(color, hair, says):
    person = {**RANGER, "looks": "a lean woman in her fifties", "hair_color": color, "hair": hair, "face": "a crooked nose"}
    front = director.picture_text(_shot(), [person])
    behind = director.picture_text(_shot("P1 walks on.", who=[{"id": "P1", "seen": "back"}]), [person])
    assert f"fifties, {says}, a crooked nose, wearing" in front and f"fifties, {says}, wearing" in behind


def test_the_color_of_hair_is_a_choice_the_form_makes():
    people = [director.scene_schema(1, director.SceneForm(staged=x))["properties"]["people"]["items"] for x in (True, False)]
    assert "hair_color" in people[0]["required"] and "hair_color" not in people[1]["properties"]
    colors = people[0]["properties"]["hair_color"]["enum"]
    assert "bald" in colors and not {"dark", "covered"} & set(colors)


@pytest.mark.parametrize("action, says", [
    ("The ranger P1 waits.", "The ranger, a lean woman in her fifties with a gray braid, wearing an olive shirt and dusty boots, waits."),
    ("P1 holds the boy's P2 hand.", "holds the boy's hand."),
    ("P1 kneels and P1's hand shakes.", "kneels and the ranger's hand shakes."),
    ("P3 waves.", "Someone waves."),
])
def test_ids_become_words(action, says):
    assert says in director.picture_text(_shot(action, who=("P1", "P2")), [RANGER, BOY])


def test_the_form_holds_the_count_and_the_product_adds_its_fields():
    form = director.SceneForm(plan_fields={"move": {"type": "string"}}, shot_fields={"line": {"type": "string"}},
                              after_fields={"segments": {"type": "array"}}, max_people=2)
    schema = director.scene_schema(4, form)
    shots = schema["properties"]["shots"]
    assert (shots["minItems"], shots["maxItems"]) == (4, 4) and "line" in shots["items"]["required"]
    assert list(schema["properties"]) == ["title", "people", "place", "look", "move", "shots", "segments"]
    assert schema["properties"]["people"]["items"]["properties"]["id"]["enum"] == ["P1", "P2"]


def test_a_stock_subject_goes_back_once_unless_the_brief_asks_for_it(replies):
    queue, asked = replies
    queue += [_plan(_shot(around="a lighthouse on the cliff")), _plan(_shot())]
    result = director.plan(_brief())
    assert len(asked) == 2 and "lighthouse" in asked[1][0][-1]["content"]
    assert "lighthouse" not in result.shots[0].prompt and "problems" not in result.diagnostics
    assert director.stock_subjects("a fox by the lighthouse", "the keeper of a lighthouse") == ["fox"]


def test_a_reply_that_stays_wrong_is_used_and_says_so(replies):
    queue, _ = replies
    queue += [_plan(_shot("P2 runs.")), _plan(_shot("P2 runs."))]
    result = director.plan(_brief())
    assert result.shots and "P2" in result.diagnostics["problems"][0]


def test_an_unusable_reply_and_a_stopped_ollama_are_answers_not_exceptions(replies, monkeypatch):
    queue, _ = replies
    queue += [None, None]
    assert director.plan(_brief()).diagnostics["reason"] == "unusable"

    def down(*a, **k):
        raise ConnectionError("no Ollama")
    monkeypatch.setattr(director, "ask", down)
    assert director.plan(_brief()).diagnostics == {"reason": "plan_error", "error": "no Ollama"}


@pytest.fixture
def machine(monkeypatch):
    state = {"tags": ["gemma4:12b", "qwen3.5:4b", "other:1b"], "gpu_total_mb": 16000.0, "gpu_free_mb": 15000.0, "loaded": []}
    monkeypatch.setattr(orm, "ollama_tags_if_up", lambda *a, **k: [{"name": n} for n in state["tags"]])
    monkeypatch.setattr(orm, "installed_name_for", lambda name, tags=None: name if name in state["tags"] else None)
    monkeypatch.setattr(orm, "get_system_resources", lambda: {k: state[k] for k in ("gpu_total_mb", "gpu_free_mb")})
    monkeypatch.setattr(orm, "resident_models", lambda ttl_s=0: [{"name": n} for n in state["loaded"]])
    monkeypatch.setattr(orm, "resident_entry", lambda name, tags=None: {"name": name} if name in state["loaded"] else None)
    monkeypatch.setattr(orm, "get_model_info", lambda name: {"size_mb": 7600.0})
    monkeypatch.setattr(orm, "kv_cost", lambda name, info: orm.KvCost(0.0, 1000.0, "layout"))
    monkeypatch.setattr(director, "_resolve_model", lambda preferred: "the chat model")
    return state


def test_the_director_has_its_own_model_and_a_small_one_for_a_small_card(machine):
    assert director.scene_model() == "gemma4:12b"
    assert director.scene_model("other:1b") == "other:1b"
    assert director.scene_model("not:installed") == "gemma4:12b"
    machine["gpu_total_mb"] = 8000.0
    assert director.scene_model() == "qwen3.5:4b"
    machine["gpu_total_mb"] = 0.0
    assert director.scene_model() == "qwen3.5:4b"
    machine["tags"] = ["other:1b"]
    assert director.scene_model() == "the chat model"


@pytest.mark.parametrize("loaded, free, evicted", [
    (["qwen3.5:4b"], 4000.0, True),    # held by Keep ready: Ollama would wait for it without end
    (["qwen3.5:4b"], 12000.0, False),  # both fit
    (["gemma4:12b"], 500.0, False),    # the Director's model is the one loaded
    ([], 4000.0, False),
])
def test_room_is_made_only_when_the_card_cannot_hold_both(machine, monkeypatch, loaded, free, evicted):
    calls = []
    monkeypatch.setattr("backend.services.gpu_resource_policy.evict_ollama_models", lambda keep=None: calls.append(keep))
    machine.update(loaded=loaded, gpu_free_mb=free)
    director.make_room("gemma4:12b", 8192)
    assert calls == ([["gemma4:12b"]] if evicted else [])


def test_the_call_sends_the_schema_and_reads_the_reply(machine, monkeypatch):
    import requests
    sent = []

    class Reply:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": 'Here: {"a": 1}'}, "eval_count": 9}

    monkeypatch.setattr(requests, "post", lambda url, json=None, timeout=None: sent.append((url, json)) or Reply())
    monkeypatch.setattr(orm, "think_payload", lambda model: {"think": False})
    data, info = director.ask([{"role": "user", "content": "x"}], {"type": "object"}, model="gemma4:12b", reply_tokens=50,
                              cpu_only=True, keep_alive="1m")
    body = sent[0][1]
    assert data == {"a": 1} and info["tokens"] == 9 and info["num_ctx"] == director.SCENE_NUM_CTX
    assert body["format"] == {"type": "object"} and body["think"] is False and body["keep_alive"] == "1m"
    assert body["options"]["num_gpu"] == 0 and body["options"]["num_predict"] == 50


@pytest.mark.parametrize("codes, asked, works", [([500, 200], 2, True), ([500, 500], 2, False), ([404], 1, False)])
def test_a_reply_ollama_dropped_is_asked_for_once_more(machine, monkeypatch, codes, asked, works):
    import requests
    sent = []

    def post(url, json=None, timeout=None):
        reply = requests.Response()
        reply.status_code, reply._content = codes[len(sent)], b'{"message": {"content": "{}"}}'
        sent.append(json)
        return reply

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(orm, "think_payload", lambda model: {})
    call = lambda: director.ask([], {"type": "object"}, model="gemma4:12b", reply_tokens=50, cpu_only=True)  # noqa: E731
    if works:
        assert call()[0] == {}
    else:
        with pytest.raises(requests.HTTPError):
            call()
    assert len(sent) == asked
