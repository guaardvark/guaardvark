"""Shape checks on rows written by hand: what a mouth that follows its cues reads, and one that does not."""
from backend.services import lip_sync_score as score

CODES = ["REST"] * 8 + ["MBP"] * 2 + ["AH"] * 6 + ["MBP"] * 2 + ["EH"] * 6 + ["REST"] * 8


def _rows(codes, openings, widths=None, teeth=None):
    return [{"frame": i, "cue": c, "opening": o, "width": (widths or [0.36] * len(codes))[i],
             "teeth_frac": (teeth or [None] * len(codes))[i]} for i, (c, o) in enumerate(zip(codes, openings))]


def test_a_mouth_that_follows_its_cues_hits_and_the_shifted_cues_miss_the_vowels():
    openings = [0.004] * 8 + [0.003] * 2 + [0.09] * 6 + [0.004] * 2 + [0.06] * 6 + [0.004] * 8
    got = score.shape_checks(_rows(CODES, openings), 16.0)
    assert got["closure_hit"] == 1.0 and got["closure_runs"] == 2 and got["closures_missed"] == []
    assert got["open_vowel_hit"] == 1.0 and got["shifted"]["open_vowel_hit"] == 0.0
    assert got["margins"]["open_vowel"] <= 1.0 and set(got["shuffled"]) == set(got["shifted"])
    assert got["closed_line"] < got["open_line"] < 0.09 and got["provisional"] is True
    assert got["flags"] == {"shut": [], "fv": [], "flat": []} and got["counts"]["MBP"] == 4


def test_a_mouth_that_opens_with_loudness_fails_its_closures():
    openings = [0.004] * 8 + [0.07] * 2 + [0.09] * 6 + [0.08] * 2 + [0.06] * 6 + [0.004] * 8
    got = score.shape_checks(_rows(CODES, openings), 16.0)
    assert got["closure_hit"] == 0.0 and got["closures_missed"] == [8, 16]
    assert got["flags"]["shut"] == [8, 9, 16, 17]


def test_an_untouched_take_shuts_on_every_closure_and_its_margin_says_that_means_nothing():
    got = score.shape_checks(_rows(CODES, [0.004] * len(CODES)), 16.0)
    assert got["closure_hit"] == 1.0 and got["closure_hit_null"] == 1.0 and got["margins"]["closure"] == 0.0
    assert got["open_vowel_hit"] == 0.0 and got["flags"]["flat"] == list(range(10, 16)) + list(range(18, 24))


def test_teeth_on_lip_counts_only_the_frames_that_were_read():
    codes = ["REST"] * 4 + ["FV"] * 4 + ["EH"] * 4
    openings = [0.004] * 4 + [0.01] * 4 + [0.06] * 4
    teeth = [None] * 4 + [0.2, None, 0.0, 0.1] + [0.0] * 4
    got = score.shape_checks(_rows(codes, openings, teeth=teeth), 16.0)
    assert got["fv_read"] == 3 and abs(got["fv_hit"] - 2 / 3) < 1e-9 and got["flags"]["fv"] == [6]
    assert score.shape_checks(_rows(codes, openings), 16.0)["fv_hit"] is None


def test_rounded_shapes_are_narrower_than_the_takes_mouth():
    codes = ["EH"] * 6 + ["OO"] * 4 + ["REST"] * 4
    openings = [0.06] * 6 + [0.03] * 4 + [0.004] * 4
    widths = [0.36] * 6 + [0.26, 0.26, 0.26, 0.40] + [0.36] * 4
    assert score.shape_checks(_rows(codes, openings, widths), 16.0)["rounding_hit"] == 0.75


def test_a_pause_is_300_ms_at_any_rate():
    codes = ["EH"] * 4 + ["REST"] * 6 + ["EH"] * 4          # 6 frames: 375 ms at 16 fps, 250 ms at 24 fps
    openings = [0.06] * 4 + [0.004, 0.006, 0.004, 0.006, 0.004, 0.006] + [0.06] * 4
    assert score.shape_checks(_rows(codes, openings), 16.0)["silence_mad"] is not None
    assert score.shape_checks(_rows(codes, openings), 24.0)["silence_mad"] is None


def test_no_cues_or_no_openings_is_no_reading():
    assert score.shape_checks(_rows([None] * 4, [0.01] * 4), 16.0) is None
    assert score.shape_checks(_rows(CODES, [None] * len(CODES)), 16.0) is None
    assert score.cue_runs(["REST", "REST", "AH", None]) == [("REST", 0, 2), ("AH", 2, 3), (None, 3, 4)]
