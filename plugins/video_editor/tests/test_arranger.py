"""Tests for the arranger — section-by-section clip selection."""

from __future__ import annotations

import pytest

from mlt.arranger import arrange_from_analysis
from service.crew_interface import ClipAnalysis, SongAnalysis


def _song(duration: float = 12.0) -> SongAnalysis:
    return SongAnalysis(
        tempo_bpm=120.0,
        duration_seconds=duration,
        beat_times=[i * 0.5 for i in range(int(duration / 0.5))],
        sections=[
            {"label": "intro", "start": 0.0, "end": 3.0},
            {"label": "build", "start": 3.0, "end": 6.0},
            {"label": "drop", "start": 6.0, "end": 9.0},
            {"label": "outro", "start": 9.0, "end": 12.0},
        ],
    )


def _analysis(clip_id: str, **fields) -> ClipAnalysis:
    return ClipAnalysis(clip_id=clip_id, source_path=f"/x/{clip_id}.mp4", **fields)


def test_arrange_produces_one_clip_per_section():
    analyses = [_analysis(f"c{i}") for i in range(4)]
    kept = {f"c{i}": [(0.0, 60.0)] for i in range(4)}
    arr = arrange_from_analysis(analyses, _song(), kept, seed=1)
    assert len(arr.clips) == 4
    section_labels = [c.section_label for c in arr.clips]
    assert section_labels == ["intro", "build", "drop", "outro"]


def test_arrange_skips_clips_with_no_kept_ranges():
    analyses = [_analysis("c0"), _analysis("c1_empty")]
    kept = {"c0": [(0.0, 60.0)]}  # c1_empty has no entry
    arr = arrange_from_analysis(analyses, _song(), kept, seed=1)
    assert all(c.clip_id == "c0" for c in arr.clips)


def test_arrange_returns_empty_when_no_eligible_clips():
    analyses = [_analysis("c0")]
    kept = {}  # No kept ranges at all
    arr = arrange_from_analysis(analyses, _song(), kept, seed=1)
    assert arr.clips == []


def test_arrange_is_reproducible_with_seed():
    analyses = [_analysis(f"c{i}") for i in range(4)]
    kept = {f"c{i}": [(0.0, 60.0)] for i in range(4)}
    a1 = arrange_from_analysis(analyses, _song(), kept, seed=42)
    a2 = arrange_from_analysis(analyses, _song(), kept, seed=42)
    assert [c.clip_id for c in a1.clips] == [c.clip_id for c in a2.clips]


def test_arrange_respects_kept_range_bounds():
    """source_in / source_out must fall within the picked kept range."""
    analyses = [_analysis("c0")]
    kept = {"c0": [(5.0, 10.0)]}  # only 5-10s of source available
    arr = arrange_from_analysis(analyses, _song(duration=2.0), kept, seed=1)
    assert len(arr.clips) > 0
    for c in arr.clips:
        assert c.source_in >= 5.0
        assert c.source_out <= 10.001  # tiny float slop


def test_recipe_filter_palette_constrains_clip_filter():
    """A clip whose recommended_filter isn't in the palette falls back to palette[0]."""
    analyses = [_analysis("c0", recommended_filter="sepia")]
    kept = {"c0": [(0.0, 60.0)]}
    recipe = {"name": "Grunge", "filter_palette": ["oldfilm", "high-contrast-bw"]}
    arr = arrange_from_analysis(analyses, _song(), kept, recipe=recipe, seed=1)
    assert all(c.filter_preset == "oldfilm" for c in arr.clips)


def test_recipe_filter_palette_keeps_in_palette_recommendation():
    analyses = [_analysis("c0", recommended_filter="oldfilm")]
    kept = {"c0": [(0.0, 60.0)]}
    recipe = {"name": "Grunge", "filter_palette": ["oldfilm", "high-contrast-bw"]}
    arr = arrange_from_analysis(analyses, _song(), kept, recipe=recipe, seed=1)
    assert all(c.filter_preset == "oldfilm" for c in arr.clips)


def test_no_recipe_means_no_filter_constraint():
    analyses = [_analysis("c0", recommended_filter="sepia")]
    kept = {"c0": [(0.0, 60.0)]}
    arr = arrange_from_analysis(analyses, _song(), kept, recipe=None, seed=1)
    assert all(c.filter_preset == "sepia" for c in arr.clips)


def test_no_clip_repeats_while_an_equally_suited_one_is_unused():
    # Three clips for four sections: each is shown once before one comes back.
    analyses = [_analysis(f"c{i}") for i in range(3)]
    kept = {f"c{i}": [(0.0, 60.0)] for i in range(3)}
    for seed in range(25):
        placed = [c.clip_id for c in arrange_from_analysis(analyses, _song(), kept, seed=seed).clips]
        assert set(placed[:3]) == {"c0", "c1", "c2"}, (seed, placed)


def test_a_better_suited_clip_still_wins_over_an_unused_one():
    analyses = [_analysis("fits", best_section_fit=["intro", "build", "drop", "outro"]), _analysis("other", best_section_fit=["none"])]
    kept = {"fits": [(0.0, 60.0)], "other": [(0.0, 60.0)]}
    placed = [c.clip_id for c in arrange_from_analysis(analyses, _song(), kept, seed=3).clips]
    assert placed == ["fits"] * 4


def _one_part(label: str, **extra) -> SongAnalysis:
    return SongAnalysis(tempo_bpm=120.0, duration_seconds=3.0, beat_times=[0.0, 0.5, 1.0],
                        sections=[{"label": label, "start": 0.0, "end": 3.0, **extra}])


def _two_parts() -> SongAnalysis:
    return SongAnalysis(tempo_bpm=120.0, duration_seconds=6.0, beat_times=[0.0, 0.5, 1.0],
                        sections=[{"label": "build", "start": 0.0, "end": 3.0, "mean_energy": 0.5},
                                  {"label": "verse", "start": 3.0, "end": 6.0, "mean_energy": 0.5}])


@pytest.mark.parametrize("field,loud,quiet", [
    ("energy", "frenetic", "calm"),
    ("motion", "fast", "static"),
    ("mood", "aggressive", "nostalgic"),
])
def test_a_note_on_energy_motion_or_mood_moves_a_clip_to_the_loud_or_quiet_part(field, loud, quiet):
    analyses = [_analysis("a", **{field: loud}), _analysis("b", **{field: quiet})]
    kept = {"a": [(0.0, 60.0)], "b": [(0.0, 60.0)]}
    for seed in range(8):
        assert arrange_from_analysis(analyses, _one_part("drop"), kept, seed=seed).clips[0].clip_id == "a"
        assert arrange_from_analysis(analyses, _one_part("intro"), kept, seed=seed).clips[0].clip_id == "b"


def test_measured_loudness_of_a_part_counts_over_its_label():
    analyses = [_analysis("a", energy="frenetic"), _analysis("b", energy="calm")]
    kept = {"a": [(0.0, 60.0)], "b": [(0.0, 60.0)]}
    arr = arrange_from_analysis(analyses, _one_part("unlabeled", mean_energy=0.95), kept, seed=3)
    assert arr.clips[0].clip_id == "a"


def test_the_next_clip_keeps_the_palette_and_changes_the_subject():
    first = _analysis("first", energy="medium", dominant_palette="warm", subject="crowd",
                      best_section_fit=["build"])
    kept = {cid: [(0.0, 60.0)] for cid in ("first", "same_look", "other_look", "same_shot", "other_shot")}
    for seed in range(8):
        looks = [first, _analysis("same_look", best_section_fit=["verse"], dominant_palette="warm", subject="crowd"),
                 _analysis("other_look", best_section_fit=["verse"], dominant_palette="cool", subject="crowd")]
        arr = arrange_from_analysis(looks, _two_parts(), {k: kept[k] for k in ("first", "same_look", "other_look")}, seed=seed)
        assert [c.clip_id for c in arr.clips][1] == "same_look"
        shots = [first, _analysis("same_shot", best_section_fit=["verse"], dominant_palette="warm", subject="crowd"),
                 _analysis("other_shot", best_section_fit=["verse"], dominant_palette="warm", subject="object-detail")]
        arr = arrange_from_analysis(shots, _two_parts(), {k: kept[k] for k in ("first", "same_shot", "other_shot")}, seed=seed)
        assert [c.clip_id for c in arr.clips][1] == "other_shot"


def test_raw_onset_strength_is_spread_between_the_quietest_and_loudest_part():
    from mlt.arranger import _loudness_by_section
    parts = [{"label": "intro", "mean_energy": 1.17}, {"label": "drop", "mean_energy": 1.0},
             {"label": "outro", "mean_energy": 1.37}]
    assert _loudness_by_section(parts) == pytest.approx([0.459, 0.0, 1.0], abs=0.01)
    flat = [{"label": "intro", "mean_energy": 2.0}, {"label": "drop", "mean_energy": 2.1}]
    assert _loudness_by_section(flat) == [0.25, 0.9]
    scaled = [{"label": "verse", "mean_energy": 0.4}, {"label": "drop", "mean_energy": 0.8}]
    assert _loudness_by_section(scaled) == [0.4, 0.8]
    assert _loudness_by_section([{"label": "drop"}, {"label": "intro"}]) == [0.9, 0.25]
