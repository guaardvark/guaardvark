import copy

import pytest

from cane.edit import EditError, check_edit, prepare_edit
from cane.timeline import Timeline


def errors(problems):
    return [p for p in problems if p.severity == "error"]


def test_sample_edit_checks_clean_against_its_style(sample_edit, car_wash):
    assert errors(check_edit(sample_edit, car_wash)) == []


def test_overlay_that_ends_before_it_starts(edit_for, car_wash):
    edit = edit_for(2.0, overlays=[{"preset": "title", "text": "X", "at": 1.0, "until": 0.5}])
    assert any("before it starts" in p.message for p in check_edit(edit, car_wash))


def test_unknown_preset_and_cue(edit_for, car_wash):
    edit = edit_for(2.0, overlays=[{"preset": "nope", "text": "X", "at": 0.1, "until": 0.5}],
                    audio={"stings": [{"cue": "kazoo", "at": 0.2}]})
    messages = " ".join(p.message for p in errors(check_edit(edit, car_wash)))
    assert "'nope'" in messages and "'kazoo'" in messages


def test_events_after_the_end_warn(edit_for, car_wash):
    problems = check_edit(edit_for(1.0, flashes=[1.5]), car_wash)
    assert [p.severity for p in problems if "after the video ends" in p.message] == ["warning"]


def test_prepare_makes_paths_absolute(edit_for, tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"")
    edit, style, _ = prepare_edit(edit_for(1.0), base=tmp_path)
    assert edit["shots"][0]["src"] == str((tmp_path / "a.mp4").resolve())
    assert style["gx_style"]["id"] == "car-wash-infomercial"


def test_prepare_refuses_footage_outside_the_allowed_folders(edit_for, tmp_path):
    with pytest.raises(EditError, match="outside the folders"):
        prepare_edit(edit_for(1.0), base=tmp_path, media=False, allowed=lambda p: False)


@pytest.mark.parametrize("style_id", ["no-such-style", "../styles/car-wash-infomercial"])
def test_prepare_refuses_unknown_or_path_like_styles(edit_for, tmp_path, style_id):
    with pytest.raises(EditError, match="no style"):
        prepare_edit(edit_for(1.0), base=tmp_path, style_id=style_id, media=False)


def test_prepare_lists_missing_footage(edit_for, tmp_path):
    with pytest.raises(EditError, match="does not exist"):
        prepare_edit(edit_for(1.0), base=tmp_path)


def test_timeline_places_shots_end_to_end(edit_for, car_wash):
    tl = Timeline(car_wash, edit_for(1.5, 1.0, 0.5))
    assert [s.start for s in tl.shots] == [0, 45, 75]
    assert tl.total_frames == 90
    assert tl.total_s == pytest.approx(3.0)


def test_timeline_rounds_durations_to_whole_frames(edit_for, car_wash):
    tl = Timeline(car_wash, edit_for(0.51))
    assert tl.shots[0].frames == 15


def test_source_time_follows_in_point_and_speed(sample_edit, car_wash):
    tl = Timeline(car_wash, sample_edit)
    fast = tl.shots[1]
    assert tl.source_time(fast, 0) == pytest.approx(0.5)
    assert tl.source_time(fast, 30) == pytest.approx(0.5 + 1.0 * 2.0)
    still = tl.shots[2]
    assert tl.source_time(still, 10) == 0.0


def test_fast_forward_spans_are_in_source_seconds(sample_edit, car_wash):
    tl = Timeline(car_wash, sample_edit)
    fast = tl.shots[1]
    assert tl.fast_forward(fast, 0)
    assert not tl.fast_forward(tl.shots[0], 0)


def test_timeline_refuses_an_export_the_style_lacks(edit_for, car_wash):
    with pytest.raises(ValueError, match="not one of"):
        Timeline(car_wash, edit_for(1.0), export="cinema-8k")


def test_export_sets_the_output_scale(edit_for, car_wash):
    tl = Timeline(car_wash, edit_for(1.0), export="short-4k60")
    assert (tl.W, tl.fps) == (2160, 60)
    assert tl.k == pytest.approx(2.0)
    assert tl.shots[0].frames == 60


def test_export_may_be_a_frame_of_its_own(edit_for, car_wash):
    """{"like", "w", "h", "fps"}: the size and rate given, the codec settings of the preset named."""
    own = {"like": "short-1080p30", "w": 832, "h": 480, "fps": 16}
    edit = edit_for(1.0, 0.5, export=own, layout=[832, 480])
    assert check_edit(edit, car_wash) == []
    tl = Timeline(car_wash, edit)
    assert (tl.W, tl.H, tl.fps, tl.export_name) == (832, 480, 16, "short-1080p30")
    assert tl.k == pytest.approx(1.0) and [s.frames for s in tl.shots] == [16, 8]
    preset = car_wash["gx_style"]["export"]["presets"]["short-1080p30"]
    assert tl.enc == {**preset, "w": 832, "h": 480, "fps": 16}
    assert (preset["w"], preset["fps"]) == (1080, 30)                      # the style's own preset is untouched
    # Without "like" the style's default preset gives the codec settings.
    plain = Timeline(car_wash, edit_for(1.0, export={"w": 640, "h": 352, "fps": 32}))
    assert (plain.W, plain.fps, plain.export_name) == (640, 32, car_wash["gx_style"]["export"]["default"])
    # An export passed by the caller wins over the edit's, as a preset name does.
    assert Timeline(car_wash, edit, export="short-4k60").fps == 60


@pytest.mark.parametrize("export, where", [
    ({"like": "cinema-8k", "w": 832, "h": 480, "fps": 16}, "export/like"),
    ({"w": 831, "h": 480, "fps": 16}, "export"),          # the encoder needs even sizes
    ({"w": 832, "h": 480}, "export"),
    ({"w": 832, "h": 480, "fps": 23.976}, "export"),
    ({"w": 832, "h": 480, "fps": 16, "crf": 1}, "export"),
    (7, "export"),
])
def test_a_bad_frame_of_its_own_is_refused_by_name(edit_for, car_wash, export, where):
    problems = check_edit(edit_for(1.0, export=export), car_wash)
    assert problems and all(p.severity == "error" for p in problems)
    assert any(p.where.split(":", 1)[1].startswith(where) for p in problems)


def test_a_style_whose_default_names_no_preset_is_a_problem_not_a_missing_key(edit_for, car_wash):
    """An edit may leave `export` out; then the name that is wrong is the style's own default."""
    broken = copy.deepcopy(car_wash)
    broken["gx_style"]["export"]["default"] = "cinema-8k"
    edit = edit_for(1.0)
    del edit["export"]
    for e in (edit, {**edit, "export": {"w": 832, "h": 480, "fps": 16}}):
        problems = check_edit(e, broken)
        assert [(p.where, p.severity) for p in problems] == [("edit:export", "error")]
        assert "'cinema-8k' is not one of the style's presets" in problems[0].message


def test_crop_box_stays_inside_the_source_through_a_shake(sample_edit, car_wash):
    tl = Timeline(car_wash, sample_edit)
    for shot in tl.shots:
        for i in range(shot.frames):
            x0, y0, x1, y1 = tl.box(shot, i, 1920, 1080)
            assert 0 <= x0 < x1 <= 1920 + 1e-6 and 0 <= y0 < y1 <= 1080 + 1e-6
