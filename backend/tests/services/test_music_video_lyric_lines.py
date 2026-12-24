from backend.services import music_video_lyrics as mvl

LYRICS = "[Verse]\nWalk with me down to the river\nCount every stone we find\n[Chorus]\nSing it again for me\n"


def _heard(start, words, step=0.4):
    return [[round(start + i * step, 2), round(start + (i + 1) * step, 2), w] for i, w in enumerate(words)]


HEARD = (_heard(10.1, "Walk with me down to the reefer".split())
         + _heard(20.0, "Count every stone we find".split())
         + _heard(30.0, "Thank you".split())
         + _heard(40.0, "Sing it again for me".split())
         + _heard(50.0, "Sing it again for me".split()))
SPANS = [[10.0, 13.0], [19.9, 22.1], [29.9, 30.9], [39.9, 42.1], [49.9, 52.1], [60.0, 62.0]]


def test_each_sung_span_gets_its_written_line():
    rows = mvl.lines_in_spans(LYRICS, HEARD, SPANS)
    assert [r["text"] for r in rows] == ["Walk with me down to the river", "Count every stone we find", "Thank you",
                                         "Sing it again for me", "Sing it again for me"]
    assert [r["source"] for r in rows] == ["lyrics", "lyrics", "heard", "lyrics", "lyrics"]
    assert rows[0]["span"] == [9.7, 13.3] and rows[0]["match"] > 0.8 and rows[2]["match"] < 0.5


def test_one_breath_can_hold_two_lines():
    heard = _heard(10.0, "Walk with me down to the river count every stone we find".split(), step=0.3)
    rows = mvl.lines_in_spans(LYRICS, heard, [[10.0, 13.4]])
    assert rows[0]["text"] == "Walk with me down to the river Count every stone we find" and rows[0]["source"] == "lyrics"


def test_without_lyrics_the_heard_words_are_the_words():
    rows = mvl.lines_in_spans(None, HEARD, SPANS)
    assert rows[1] == {"span": [19.6, 22.4], "text": "Count every stone we find", "source": "heard", "match": 0.0}
    assert len(rows) == 5 and mvl.lines_in_spans(LYRICS, [], SPANS) == []


def test_a_line_written_twice_can_open_a_two_line_span_and_a_malformed_span_is_skipped():
    lyrics = "Sing it again for me\nWalk with me down to the river\nSing it again for me\nCount every stone we find\n"
    heard = (_heard(10.0, "Walk with me down to the river".split())
             + _heard(20.0, "Sing it again for me count every stone we find".split(), step=0.3))
    rows = mvl.lines_in_spans(lyrics, heard, [[10.0, 12.8], [20.0, 23.0], ["x", 1.0]])
    assert [r["text"] for r in rows] == ["Walk with me down to the river", "Sing it again for me Count every stone we find"]
