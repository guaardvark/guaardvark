"""ACE-Step 1.5's planned caption keeps to the request.

The planner is stubbed at the subprocess boundary (``_send``); no GPU, no model.
The drifted caption is the one a grunge request came back with on 2026-11-28.
"""
from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends.music_caption_check import keep_caption_to_request, sentence_problems  # noqa: E402

GRUNGE = "gritty 90s grunge rock, distorted guitars, heavy drums, raspy male vocals"
LYRICS = (
    "[verse]\nStatic on the window, rain on the wire\n"
    "I keep the porch light burning like a slow fire\n"
    "[chorus]\nHold on, hold on, the night is not done\n"
    "We will wake up loud in the morning sun"
)
KEPT = (
    "The track opens with an explosive, raw alternative rock sound, driven by heavily "
    "distorted, chugging electric guitars and a powerful, crashing drum beat. A strained, "
    "high-energy male vocal delivers the lyrics with intense emotion."
)
SWITCH = (
    "The arrangement abruptly cuts at the halfway point, transitioning into a starkly "
    "contrasting section featuring a clean, arpeggiated acoustic guitar and a softer, more "
    "melodic and reflective vocal performance, creating a dramatic dynamic shift from "
    "aggressive rock to contemplative folk."
)
DRIFTED = f"{KEPT} {SWITCH}"
FAITHFUL = (
    "A raw, gritty 90s grunge rock track with sludgy, heavily distorted guitars and "
    "pounding drums. A raspy male vocal snarls through the verse before the chorus "
    "explodes with a wall of feedback and crashing cymbals."
)


def test_the_drifted_caption_loses_the_folk_switch_and_keeps_the_rest():
    caption, report = keep_caption_to_request(DRIFTED, GRUNGE)

    assert caption == KEPT
    assert report["fell_back_to_request"] is False
    assert report["planner_caption"] == DRIFTED
    [removed] = report["removed"]
    assert removed["sentence"] == SWITCH
    assert "genre not asked for: folk" in removed["reasons"]
    assert any(r.startswith("section change not asked for") for r in removed["reasons"])


def test_a_faithful_caption_passes_unchanged():
    assert keep_caption_to_request(FAITHFUL, GRUNGE) == (FAITHFUL, None)


def test_detail_in_the_requested_style_passes():
    for caption in (
        "A grunge anthem with bluesy, folk-tinged guitar licks and a raspy male vocal.",
        "Crunchy grunge rock with a wall of fuzz. Funk bass grooves under the verse.",
        "A heavy alternative rock track, with hints of punk energy and a rock-solid beat.",
    ):
        assert keep_caption_to_request(caption, GRUNGE) == (caption, None), caption


def test_a_caption_in_another_genre_becomes_the_request():
    caption, report = keep_caption_to_request(
        "A smooth jazz piano ballad with brushed drums. A soft female vocal floats over it.", GRUNGE,
    )
    assert caption == GRUNGE
    assert report["fell_back_to_request"] is True
    reasons = [r for item in report["removed"] for r in item["reasons"]]
    assert "genre not asked for: smooth jazz" in reasons
    assert "vocal not asked for: female" in reasons


def test_a_change_the_request_asked_for_is_kept():
    request = "grunge rock that switches to a quiet folk section halfway"
    assert keep_caption_to_request(DRIFTED, request) == (DRIFTED, None)


def test_a_request_with_no_genre_only_checks_for_switches():
    request = "a song about rain on a window"
    assert sentence_problems("A gentle indie folk song with soft piano.", request) == []
    assert sentence_problems(SWITCH, request)


def _planner_backend(tmp_path, monkeypatch, caption):
    from backends import music_gen_acestep15 as m

    backend = m.ACEStep15Backend(output_root=tmp_path / "out")
    sent = []

    def send(cmd, timeout_s=None):
        sent.append(cmd)
        if cmd["op"] == "plan":
            return {"ok": True, "arrangement": {
                "caption": caption, "lyrics": LYRICS, "bpm": 75, "keyscale": "E minor",
                "timesignature": "4", "vocal_language": "en", "duration_s": 30.0,
                "instrumental_only": False, "genres": "alternative rock", "query": GRUNGE,
            }}
        return {"ok": True, "duration_s": 30.0, "sample_rate": 48000, "seed": 7, "planner_filled": {}}

    monkeypatch.setattr(m.ACEStep15Backend, "is_loaded", property(lambda self: True))
    monkeypatch.setattr(backend, "_send", send)
    monkeypatch.setattr(backend, "post_process", lambda path, output_format="wav": path)
    return backend, sent


def test_arrange_returns_the_checked_caption(tmp_path, monkeypatch):
    backend, _sent = _planner_backend(tmp_path, monkeypatch, DRIFTED)
    arrangement = backend.plan(style_prompt=GRUNGE, lyrics=LYRICS, duration_s=30.0)

    assert arrangement["caption"] == KEPT
    assert arrangement["caption_check"]["planner_caption"] == DRIFTED
    assert arrangement["bpm"] == 75 and arrangement["keyscale"] == "E minor"


def test_an_unarranged_render_sends_the_checked_caption_to_the_dit(tmp_path, monkeypatch):
    # The live request: no arrangement accepted, Verbatim Prompts off.
    backend, sent = _planner_backend(tmp_path, monkeypatch, DRIFTED)
    result = backend.generate(
        style_prompt=GRUNGE, lyrics=LYRICS, duration_s=30.0,
        arrangement_accepted=False, direct=False,
    )

    assert [c["op"] for c in sent] == ["plan", "generate"]
    assert sent[0]["params"]["query"] == GRUNGE
    assert sent[1]["params"]["style_prompt"] == KEPT
    assert "folk" not in sent[1]["params"]["style_prompt"]
    assert result.meta["arrangement"]["caption_check"]["removed"][0]["sentence"] == SWITCH


def test_a_faithful_plan_is_untouched(tmp_path, monkeypatch):
    backend, sent = _planner_backend(tmp_path, monkeypatch, FAITHFUL)
    result = backend.generate(style_prompt=GRUNGE, lyrics=LYRICS, duration_s=30.0)

    assert sent[1]["params"]["style_prompt"] == FAITHFUL
    assert "caption_check" not in result.meta["arrangement"]


def test_direct_and_accepted_renders_never_reach_the_check(tmp_path, monkeypatch):
    for flags in ({"direct": True}, {"arrangement_accepted": True}):
        backend, sent = _planner_backend(tmp_path, monkeypatch, DRIFTED)
        backend.generate(style_prompt=DRIFTED, lyrics=LYRICS, duration_s=30.0, **flags)
        assert [c["op"] for c in sent] == ["generate"]
        assert sent[0]["params"]["style_prompt"] == DRIFTED
