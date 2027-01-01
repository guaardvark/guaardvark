"""The shot book and the shot writer's checks. compose() needs no LLM; the token counts use the target
models' own tokenizers from the Guaardvark checkout, so these run under its backend Python."""
import pytest

from cane.shots import book, writer
from conftest import need_tokenizer

# Hey Babe (music video 16), cut 5 as planned, and the same cut after the 2026-11-20 review.
SIDEWAYS_CAR = ("Sage alone in her red 1960s convertible roadster with the top down, seen from outside the car beside "
                "the driver's door, she sits low behind a cream steering wheel, singing, hair whipping in the wind, "
                "the empty desert highway at dusk behind her")
FIXED = SIDEWAYS_CAR.replace("the empty desert highway at dusk behind her",
                             "open desert scrub and distant mountains at dusk behind her")


def test_book_checks_clean():
    assert book.check_book() == []


def test_public_recipe_drops_the_sources_note():
    r = {**book.recipes()[0], "sources": "a note only the pack's owner reads"}
    public = book.public_recipe(r)
    assert "sources" not in public and public["id"] == r["id"]


def check(prompt, model_id):
    need_tokenizer(book.model(model_id)["tokenizer"])
    return writer.check(prompt, model_id)


def book_with_notes():
    """The book with a sources note on every recipe. The public copy has none, so it gets made-up ones."""
    whole = book.load_book()
    if "refuses" not in whole:
        return whole
    note = "Harrow Tidewell, The Copper Orchard; lit by Nell Quarrington"
    return {**{k: v for k, v in whole.items() if k != "refuses"}, "recipes": [{**r, "sources": note} for r in whole["recipes"]]}


@pytest.fixture
def clean_copy(monkeypatch):
    """The book as the public copy has it: no notes, the names kept as digests."""
    whole = book_with_notes()
    names = book.names_in(whole)
    copy = {**whole, "recipes": [book.public_recipe(r) for r in whole["recipes"]], "refuses": book.seal(names)}
    for cached in (book.load_book, book.leak_terms, book._refused):
        cached.cache_clear()
    monkeypatch.setattr(book, "load_book", lambda: copy)
    yield names
    monkeypatch.undo()
    for cached in (book.load_book, book.leak_terms, book._refused):
        cached.cache_clear()


def test_road_behind_a_side_on_driver_is_a_problem():
    assert writer.road_behind_side_on(SIDEWAYS_CAR) == ["highway at dusk behind her"]
    _, problems, _ = check(SIDEWAYS_CAR, "wan22-i2v")
    assert any("across the road" in p for p in problems)


def test_open_land_behind_a_side_on_driver_passes():
    assert writer.road_behind_side_on(FIXED) == []
    _, problems, _ = check(FIXED, "wan22-i2v")
    assert not any("across the road" in p for p in problems)


@pytest.mark.parametrize("prompt", [
    "A wide street receding to a vanishing point behind them, two people facing the lens",
    "Low angle at the roadside as the red roadster speeds along the highway",
    "Seen from the back seat, the driver watches the road stretching away through the windshield",
])
def test_roads_are_fine_when_the_driver_is_not_side_on(prompt):
    assert writer.road_behind_side_on(prompt) == []


def test_sentence_repair_drops_only_the_road_sentence():
    text = "She sits behind the wheel, seen from beside the car. The highway runs on behind her. Her hair whips."
    assert writer.repair(text, "wan22-i2v") == "She sits behind the wheel, seen from beside the car. Her hair whips."


def test_negations_are_refused_on_zimage():
    _, problems, _ = check("A woman at a bar with no one else around", "zimage-turbo")
    assert any("negation" in p for p in problems)


def test_parentheses_are_refused_on_umt5():
    _, problems, _ = check("A slow push-in (dolly) on a face", "wan22-i2v")
    assert any("parentheses" in p for p in problems)


def test_source_names_are_refused():
    names = book.leak_terms()
    if not names:
        pytest.skip("this copy keeps its source names as digests only, so no test here can spell one")
    for term in (names[0], names[-1]):
        _, problems, _ = check(f"A close-up of a face, lit like {term}", "zimage-turbo")
        assert f"names a source: '{term}'" in problems


def test_every_source_name_is_found_as_whole_words_in_any_case():
    names = book.leak_terms()
    if not names:
        pytest.skip("this copy keeps its source names as digests only, so no test here can spell one")
    for term in names:
        assert term in book.named_sources(f"lit like {term.upper()}, at dusk"), term
        assert term not in book.named_sources(f"lit like x{term}x at dusk"), term
    assert book.named_sources("a woman at a bar, hands on the counter, eyes on the door") == []


def test_a_clean_copy_refuses_the_same_names_without_holding_them(clean_copy):
    names = clean_copy
    assert names and book.leak_terms() == [] and book.sealed() == len({n.lower() for n in names})
    assert book.check_book() == []
    kept = book.load_book()["refuses"]
    assert set(kept) == {"sha256", "longest"} and all(len(d) == 64 and int(d, 16) >= 0 for d in kept["sha256"])
    for term in names:
        assert term.lower() in book.named_sources(f"lit like {term.upper()}, at dusk"), term
        assert term.lower() not in book.named_sources(f"lit like x{term}x at dusk"), term
    _, problems, _ = check(f"A close-up of a face, lit like {names[0]}", "zimage-turbo")
    assert f"names a source: '{names[0].lower()}'" in problems
    assert book.named_sources("a woman at a bar, hands on the counter, eyes on the door") == []


def test_a_book_with_its_notes_must_have_one_on_every_recipe(monkeypatch):
    whole = book_with_notes()
    short = {**whole, "recipes": [book.public_recipe(whole["recipes"][0]), *whole["recipes"][1:]]}
    monkeypatch.setattr(book, "load_book", lambda: short)
    assert book.check_book() == [f"{whole['recipes'][0]['id']}: missing 'sources'"]


@pytest.mark.parametrize("phrase", ["in the style of", "inspired by"])
def test_borrowed_style_phrases_are_refused(phrase):
    _, problems, _ = check(f"A street at night {phrase} a thriller", "zimage-turbo")
    assert any("borrowed style" in p for p in problems)


def test_branding_words_are_refused():
    _, problems, _ = check("A neon sign with the brand logo over the door", "zimage-turbo")
    assert any("text or branding" in p for p in problems)


@pytest.mark.parametrize("model_id", ["zimage-turbo", "wan22-i2v"])
@pytest.mark.parametrize("recipe_id", [r["id"] for r in book.recipes()])
def test_every_recipe_composes_without_problems(recipe_id, model_id):
    r = book.recipe(recipe_id)
    use = "motion" if book.model(model_id)["kind"] == "motion" else "still"
    if use not in r["use"]:
        pytest.skip(f"{recipe_id} is not a {use} recipe")
    need_tokenizer(book.model(model_id)["tokenizer"])
    shot = writer.write("", recipe_id, model_id, use_llm=False)
    assert shot.problems == []


# --- planning through Guaardvark's Director ----------------------------------------------------------

class _Director:
    """What writer.py uses of backend.services.director_service, answering with one plan."""
    class DirectorMode:
        SCENE = "scene"

    def __init__(self, plan):
        self.raw, self.asked, self.said = plan, [], []
        self.SceneForm = self.DirectorBrief = lambda **kw: kw

    def plan(self, brief):
        self.asked.append(brief)
        return type("Result", (), {"raw": self.raw, "shots": [1] if self.raw else []})()

    def named_text(self, text, people):
        return (text or "").replace("P1", people[0]["called"])

    def ask(self, messages, schema, **kw):
        self.said.append(messages[-1]["content"])
        return {"prompt": "A prompt."}, {}


def test_the_slots_come_from_a_one_shot_plan(monkeypatch):
    people = [{"id": "P1", "called": "the cook", "looks": "a broad man", "wears": "a white apron"},
              {"id": "P2", "called": "the waiter", "looks": "a thin woman", "wears": "a black vest"}]
    director = _Director({"people": people, "shots": [{"action": "P1 leans on the counter", "around": "a diner at night",
                                                      "detail": "a chipped cup"}]})
    monkeypatch.setattr(writer, "_director", lambda: director)
    slots = writer.fill_slots(book.recipe("diner-window-night"), "two people in a diner", "m")
    assert slots == {"subject": "the cook: a broad man; the waiter: a thin woman",
                     "wardrobe": "the cook: a white apron; the waiter: a black vest", "setting": "a diner at night",
                     "action": "the cook leans on the counter", "detail": "a chipped cup"}
    assert (director.asked[0]["concept"], director.asked[0]["num_shots"], director.asked[0]["model"]) == ("two people in a diner", 1, "m")
    assert writer._prose("m", "s", "u") == "A prompt." and director.said == ["u"]


def test_a_plan_that_failed_leaves_the_recipe_its_own_cast(monkeypatch):
    monkeypatch.setattr(writer, "_director", lambda: _Director(None))
    recipe = book.recipe("diner-window-night")
    assert writer.fill_slots(recipe, "two people", "m") == {k: recipe["defaults"][k] for k in book.SLOTS}


def test_a_pack_on_its_own_asks_ollama_itself(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ROOT", raising=False)
    assert writer._director() is None
    monkeypatch.setattr(writer, "ollama_chat", lambda llm, system, user, **kw: '"Its own prompt."')
    assert writer._prose("m", "s", "u") == "Its own prompt."


def test_a_recast_recipe_does_not_bring_its_own_people():
    recipe = book.recipe("diner-window-night")
    assert "Story of the frame: " + book.public_recipe(recipe)["story"] in writer._brief(recipe, recipe["defaults"], "landscape", False)
    recast = writer._brief(recipe, {**recipe["defaults"], "subject": "the cook: a broad man; the waiter: a thin woman"}, "landscape", False)
    assert "strangers" not in recast and "the waiter: a thin woman" in recast
