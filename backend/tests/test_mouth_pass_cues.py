"""The cue track on made-up words: letter times, phonemes and a loudness curve are written by hand,
so each rule is checked against the one thing it is meant to do."""
import numpy as np
import pytest

from backend.services import mouth_pass as mp


def _db(sung, total_s=8.0):
    """Loudness per 10 ms: -20 dB inside each (start, end) of ``sung``, -70 dB elsewhere."""
    db = np.full(int(total_s * 100), -70.0)
    for a, b in sung:
        db[int(a * 100):int(b * 100)] = -20.0
    return db


def _line(span, text, letters):
    from backend.services.music_video_lyrics import words_from_letters
    rows, out = [], []
    for word in letters:
        rows += [[c, t, round(t + 0.02, 2), s] for c, t, s in word] + [["|", 0.0, 0.0, 0.0]]
        out += [[c, t, round(t + 0.02, 2), s] for c, t, s in word]
    return {"span": span, "text": text, "words": words_from_letters(rows[:-1]), "letters": out}


ME_DAY = _line([0.7, 5.3], "me day", [[("m", 1.00, 1.0), ("e", 1.20, 1.0)],
                                      [("d", 3.00, 1.0), ("a", 3.10, 1.0), ("y", 3.30, 1.0)]])
PHONES = [{"line": "me day", "words": [["me", ["m", "i"]], ["day", ["d", "A"]]]}]


def test_the_shape_table():
    assert [mp.shape_of(p) for p in "mfvwɹsi"] == ["MBP", "FV", "FV", "OO", "SH", "TEETH", "EE"]
    assert mp.shape_of("A") == ("EH", "EE") and mp.shape_of("O") == ("OH", "OO") and mp.shape_of("?") == "TEETH"
    assert set(mp.VOWEL_SHAPES.values()) | {s for pair in mp.DIPHTHONGS.values() for s in pair} == set(mp.VOWELS)


def test_letters_and_phonemes_become_events():
    db = _db([(1.0, 2.0), (3.0, 5.0)])
    got = mp.raw_events([ME_DAY], PHONES, db, mp.voice_gate(db), t0=0.0, t1=8.0)
    shapes = [(e[2], e[3], e[4]) for e in got["events"]]
    assert shapes == [("REST", "", ""), ("BREATH", "", ""), ("MBP", "m", "me"), ("EE", "i", "me"),
                      ("REST", "", ""), ("BREATH", "", ""), ("TEETH", "d", "day"), ("EH", "A", "day"),
                      ("EE", "A-glide", "day")]
    by = {(e[2], e[4]): e for e in got["events"]}
    assert by[("MBP", "me")][:2] == [1.0, 1.2] and by[("EE", "me")][0] == 1.2 and abs(by[("EE", "me")][1] - 2.0) < 0.03
    assert abs(by[("EH", "day")][1] - 4.82) < 0.03 and abs(by[("EE", "day")][1] - 5.0) < 0.03
    breath = got["events"][1]
    assert abs(breath[1] - breath[0] - 0.3) < 1e-6 and breath[1] == 1.0
    assert got["words"][0]["first"] and not got["words"][1]["first"] and got["words"][1]["events"] == [6, 8]


def test_a_sound_with_no_letter_of_its_own_sits_between_its_neighbors():
    line = _line([0.7, 3.0], "see", [[("s", 1.00, 1.0), ("e", 1.40, 1.0), ("e", 1.50, 1.0)]])
    phones = [{"line": "see", "words": [["see", ["s", "t", "i"]]]}]
    db = _db([(1.0, 2.5)])
    events = [e for e in mp.raw_events([line], phones, db, mp.voice_gate(db), t0=0.0, t1=3.0)["events"] if e[4] == "see"]
    assert [e[3] for e in events] == ["s", "t", "i"] and events[1][0] == pytest.approx(1.2) and events[2][0] == 1.4


def test_loose_timing_shares_a_word_among_its_sounds():
    line = {"span": [0.7, 2.5], "text": "me", "words": [["me", 1.0, 2.0]], "letters": []}
    db = _db([(1.0, 2.0)])
    events = [e for e in mp.raw_events([line], [{"line": "me", "words": [["me", ["m", "i"]]]}], db, mp.voice_gate(db), t0=0.0, t1=3.0)["events"] if e[4] == "me"]
    assert [(e[0], e[1], e[2]) for e in events] == [(1.0, 1.5, "MBP"), (1.5, 2.0, "EE")]


def _frames(events, words=(), sung=((0.0, 8.0),), fps=16.0, t1=4.0, **kw):
    db = _db(sung)
    return mp.apply_rules([list(e) for e in events], list(words), db, mp.voice_gate(db), t0=0.0, t1=t1, fps=fps, **kw)


def _runs(frames):
    out = []
    for s in frames:
        if out and out[-1][0] == s:
            out[-1][1] += 1
        else:
            out.append([s, 1])
    return [(s, n) for s, n in out]


def test_a_closure_is_two_frames_at_any_rate():
    events = [[0.0, 1.0, "EH", "ɛ", "a", 1.0], [1.0, 1.03, "MBP", "m", "a", 1.0], [1.03, 2.0, "EE", "i", "a", 1.0],
              [2.0, 4.0, "REST", "", "", 1.0]]
    assert ("MBP", 2) in _runs(_frames(events, fps=16.0)["frames"])
    assert ("MBP", 2) in _runs(_frames(events, fps=25.0)["frames"])


def test_a_closure_is_two_frames_when_a_frame_middle_sits_on_its_edge():
    """At 25 fps frame 23 is read at 0.94 s, where this closure's cue starts once it leads its sound;
    the frame goes to the vowel before it, so the closure has one frame of its own and is widened."""
    events = [[0.0, 1.02, "EH", "ɛ", "a", 1.0], [1.02, 1.06, "MBP", "m", "a", 1.0], [1.06, 2.06, "EE", "i", "a", 1.0],
              [2.06, 5.0, "REST", "", "", 1.0]]
    got = _frames(events, fps=25.0, t1=5.0)["frames"]
    assert got[20:28] == ["EH", "EH", "EH", "MBP", "MBP", "EE", "EE", "EE"]


@pytest.mark.parametrize("fps", [16.0, 24.0, 25.0, 30.0, 50.0])
def test_no_short_closure_lands_on_one_frame(fps):
    for hundredths in range(100, 200):
        start = hundredths / 100
        end = round(start + 0.04, 2)
        events = [[0.0, start, "EH", "ɛ", "a", 1.0], [start, end, "MBP", "m", "a", 1.0], [end, end + 1.0, "EE", "i", "a", 1.0],
                  [end + 1.0, 4.0, "REST", "", "", 1.0]]
        closures = [n for s, n in _runs(_frames(events, fps=fps)["frames"]) if s == "MBP"]
        assert len(closures) == 1 and closures[0] >= mp.MIN_FRAMES, (fps, start, closures)


def test_a_closure_still_held_at_the_end_of_the_track_is_not_widened():
    got = _frames([[0.0, 4.03, "EH", "ɛ", "a", 1.0], [4.03, 4.5, "MBP", "m", "a", 1.0]])["frames"]
    assert got[-2:] == ["EH", "MBP"]


def test_a_long_closure_before_a_silence_keeps_its_start():
    got = _frames([[0.0, 1.0, "EH", "ɛ", "a", 1.0], [1.0, 1.8, "MBP", "m", "a", 1.0], [1.8, 4.0, "REST", "", "", 1.0]])
    closure = [c for c in got["cues"] if c[2] == "MBP"][0]
    assert closure[:2] == [0.92, 1.16]


def test_loudness_hops_are_counted_as_the_reference_tracks_counted_them():
    assert [mp._hop(t) for t in (0.29, 0.57, 0.58, 1.13)] == [29, 57, 58, 113]


def test_a_one_frame_vowel_is_absorbed_and_a_closure_is_not():
    events = [[0.0, 1.0, "EE", "i", "a", 1.0], [1.0, 1.05, "EH", "ɛ", "a", 1.0], [1.05, 2.0, "AH", "ɑ", "a", 1.0],
              [2.0, 4.0, "REST", "", "", 1.0]]
    got = _frames(events)["frames"]
    assert "EH" not in got and got[15] == "EE" and got[16] == "AH"


def test_shapes_lead_their_sound_and_rounded_lips_lead_more():
    got = _frames([[0.0, 2.0, "REST", "", "", 1.0], [2.0, 3.0, "OH", "ɔ", "a", 1.0], [3.0, 4.0, "EE", "i", "a", 1.0]])
    assert got["cues"][1][:3] == [1.85, 2.92, "OH"] and got["cues"][2][:3] == [2.92, 4.0, "EE"]
    assert got["frames"][29] == "REST" and got["frames"][30] == "OH" and got["frames"][47] == "EE"


def test_a_long_closure_gives_its_time_back_to_the_vowel():
    got = _frames([[0.0, 1.0, "EH", "ɛ", "a", 1.0], [1.0, 1.5, "MBP", "m", "a", 1.0], [1.5, 2.5, "EE", "i", "b", 1.0],
                   [2.5, 4.0, "REST", "", "", 1.0]])
    closure = [c for c in got["cues"] if c[2] == "MBP"][0]
    assert closure[0] == pytest.approx(1.5 - 0.16 - 0.08) and closure[1] == pytest.approx(1.5 - 0.08)


def test_a_tongue_consonant_takes_the_vowels_lips_narrower():
    got = _frames([[0.0, 1.0, "EH", "ɛ", "tell", 1.0], [1.0, 1.5, "TEETH", "l", "tell", 1.0], [1.5, 4.0, "REST", "", "", 1.0]])
    assert "TEETH" not in got["frames"] and got["frames"][20] == "EH" and got["narrow"][20] and not got["narrow"][4]


def test_a_held_vowel_breathes_with_the_voice_and_consonants_do_not():
    db = _db([(0.0, 1.0)])
    db[100:200] = -44.0   # the note fades by 24 dB in its second half
    got = mp.apply_rules([[0.0, 2.0, "EE", "i", "a", 1.0], [2.0, 2.16, "MBP", "m", "a", 1.0], [2.16, 4.0, "REST", "", "", 1.0]],
                         [], db, mp.voice_gate(db), t0=0.0, t1=4.0, fps=16.0)
    assert got["open"][4] == 1.0 and got["open"][20] == 0.6 and all(0.6 <= v <= 1.0 for v in got["open"])
    assert got["open"][got["frames"].index("MBP")] == 1.0 and len(got["frames"]) == 64


def test_a_weak_word_inside_a_line_keeps_its_closure_only_where_the_voice_dips():
    events = [[0.0, 1.0, "EE", "i", "me", 1.0], [1.0, 1.4, "EH", "ʌ", "of", 0.1], [1.4, 1.56, "FV", "v", "of", 0.1],
              [1.56, 2.5, "EE", "ɪ", "this", 1.0], [2.5, 4.0, "REST", "", "", 1.0]]
    words = [{"word": "me", "start": 0.0, "voice_end": 1.0, "score": 1.0, "line": 0, "first": True, "events": [0, 0]},
             {"word": "of", "start": 1.0, "voice_end": 1.56, "score": 0.12, "line": 0, "first": False, "events": [1, 2]},
             {"word": "this", "start": 1.56, "voice_end": 2.5, "score": 1.0, "line": 0, "first": False, "events": [3, 3]}]
    assert "FV" in _frames(events, words, inline_low_score=False)["frames"]
    assert "FV" not in _frames(events, words)["frames"]
    assert "FV" in _frames(events, words, sung=((0.0, 1.38), (1.58, 8.0)))["frames"]


def test_cue_track_names_its_sources():
    db_s = np.zeros(8 * 16000, np.float32)
    db_s[16000:32000] = 0.1
    db_s[48000:80000] = 0.1
    got = mp.cue_track(db_s, [dict(ME_DAY, source="lyrics")], {"source": "letters", "lines": PHONES}, t0=0.0, t1=8.0, fps=16.0)
    assert got["schema"] == "mouth_cues/1" and got["frames_total"] == 128 == len(got["frames"]) == len(got["open"]) == len(got["narrow"])
    assert got["words"] == {"source": "lyrics", "timing": "aligner", "phonemes": "letters", "low_score_words": []}
    assert all(len(c) == 6 for c in got["cues"]) and {"MBP", "EE", "EH", "BREATH", "REST"} <= set(got["frames"])


def test_the_port_gives_the_prototypes_frames_on_a_synthetic_line():
    """The expected track was produced by the research prototype this module was ported from, on
    made-up letter times for a made-up line; the port must reproduce it frame for frame."""
    import json
    from pathlib import Path
    folder = Path(__file__).parent / "fixtures" / "mouth_cues"
    lines, phones = json.loads((folder / "letters.json").read_text(encoding="utf-8")), json.loads((folder / "phonemes.json").read_text(encoding="utf-8"))
    db = np.asarray(json.loads((folder / "loudness_db.json").read_text(encoding="utf-8")))
    want = json.loads((folder / "expected_16fps.json").read_text(encoding="utf-8"))
    raw = mp.raw_events(lines, phones, db, mp.voice_gate(db), t0=want["t0"], t1=want["t1"])
    got = mp.apply_rules(raw["events"], raw["words"], db, mp.voice_gate(db), t0=want["t0"], t1=want["t1"], fps=16.0,
                         inline_low_score=False)
    assert got["frames"] == want["frames"]
    assert max(abs(a - b) for a, b in zip(got["open"], want["open"])) <= 0.01
