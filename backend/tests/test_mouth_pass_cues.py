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
