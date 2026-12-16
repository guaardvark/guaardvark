"""The rules the bridge writer holds in code (backend/services/bridge_writer.py).
No model is called: each rule is a pure function over the written prompt, and
``_one`` is driven with stand-in answers to show the retry and quick-turn path."""

from backend.services import bridge_writer as w

B_CAPTION = "A white duck stands beside a frosted window at night. Snow falls outside."


def test_jargon_becomes_plain_camera_words():
    assert w.plain_words("The camera whip pans to the right.") == "The camera turns quickly to the right."
    assert w.plain_words("A whip pan reveals the window.") == "A quick turn reveals the window."
    assert w.plain_words("The camera crash zooms into the eye.") == "The camera rushes closer to the eye."
    assert w.plain_words("A slow dolly in on the door.") == "A slow move forward on the door."
    assert w.plain_words("The camera dollies out.") == "The camera moves back."
    assert w.plain_words("The duck walks to the door.") == "The duck walks to the door."


def test_sentences_that_narrate_a_fade_are_dropped():
    text = "The duck walks through a doorway. The scene transitions into a room. The duck stays the same throughout."
    assert w.drop_fade_sentences(text) == "The duck walks through a doorway. The duck stays the same throughout."
    # Nothing would be left: the prompt stands.
    assert w.drop_fade_sentences("The hallway fades into the kitchen.") == "The hallway fades into the kitchen."


def test_characters_are_said_to_stay_the_same_once():
    assert w.stays_the_same("The duck walks.", ["the white duck"]) == "The duck walks. The white duck stays the same throughout."
    assert w.stays_the_same("The duck walks.", ["the duck", "the elf"]) == \
        "The duck walks. The duck and the elf each stay the same throughout."
    said = "The white duck remains the same as it walks."
    assert w.stays_the_same(said, ["the white duck"]) == said
    assert w.stays_the_same("The camera moves.", []) == "The camera moves."


def test_two_places_need_a_way_between_them():
    assert w.finish({"same_place": False, "prompt": "The camera moves forward over the floor."}, B_CAPTION) == (None, [])
    prompt, applied = w.finish({"same_place": False, "prompt": "The duck walks through the doorway.",
                                "characters": ["the duck"]}, B_CAPTION)
    assert prompt == "The duck walks through the doorway. The duck stays the same throughout."
    assert applied == ["stays_the_same"]
    prompt, _ = w.finish({"same_place": True, "prompt": "The camera moves closer to the duck."}, B_CAPTION)
    assert prompt == "The camera moves closer to the duck."


def test_a_prompt_with_no_way_after_the_retry_gets_a_quick_turn(monkeypatch):
    answers = iter([
        {"same_place": False, "prompt": "The camera moves forward.", "characters": ["the duck"]},
        {"same_place": False, "prompt": "The camera glides on.", "characters": ["the duck"]},
    ])
    sent = []
    monkeypatch.setattr(w, "_ask", lambda route, messages, t, seed: (sent.append(list(messages)), next(answers))[1])
    prompt, applied = w._one({"model": "m"}, "user", B_CAPTION, 0.3, None)
    assert applied == ["quick_turn"]
    assert prompt == ("The camera glides on. The camera then turns quickly to the right and lands on the next view: "
                      "A white duck stands beside a frosted window at night. The duck stays the same throughout.")
    # The second ask said what was missing.
    assert "different places" in sent[1][-1]["content"]


def test_a_retry_that_gives_a_way_is_kept(monkeypatch):
    answers = iter([
        {"same_place": False, "prompt": "The camera moves forward."},
        {"same_place": False, "prompt": "The duck walks out through the door to the window."},
    ])
    monkeypatch.setattr(w, "_ask", lambda route, messages, t, seed: next(answers))
    prompt, applied = w._one({"model": "m"}, "user", B_CAPTION, 0.3, None)
    assert prompt == "The duck walks out through the door to the window."
    assert applied == ["asked_again"]
