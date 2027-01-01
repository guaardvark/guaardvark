"""A take that starts from what was dropped on it: pictures and finished
videos in one row, a video as a clip of its own with its first and last frames
as the pictures on either side. Local takes with real files made by ffmpeg;
nothing renders."""
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    monkeypatch.setattr(long_shot, "describe_character", lambda path: None)
    monkeypatch.setattr(long_shot, "face_check_problem", lambda settings=None: "off in this test")
    return root


def png(folder, name, color=(40, 90, 160)):
    path = Path(folder) / f"{name}.png"
    Image.new("RGB", (64, 64), color).save(path)
    return str(path)


def mp4(folder, seconds, name, size="96x54", rate=24):
    path = Path(folder) / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-shortest",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return out.stdout.split()


def test_a_take_starts_from_one_video(takes, tmp_path):
    p = long_shot.create(title="Harbor walk", media=[{"video": mp4(tmp_path, 2, "harbor")}])
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    assert p["title"] == "Harbor walk" and p["status"] == "keyframes_ready"
    # The video is the take's only clip, opening on its own first frame: nothing is left to generate.
    assert len(segs) == 1 and segs[0]["own"]["name"] == "harbor.mp4"
    assert keys[0]["path"] == segs[0]["own"]["first"]
    assert all(Path(k["path"]).is_file() and str(takes) in k["path"] for k in keys)
    assert long_shot.clip_state(p, 0) == "ready"
    assert long_shot.load(p["id"])["plan"]["segments"][0]["own"]["frames"] == 2 * long_shot._take_fps(p)


def test_the_take_has_the_shape_nearest_its_first_video(takes, tmp_path):
    offered = long_shot.canvases()
    if "9:16" not in offered:
        pytest.skip("the take's model offers no upright shape")
    p = long_shot.create(media=[{"video": mp4(tmp_path, 1, "upright", size="54x96")}])
    assert long_shot._canvas_names(p["settings"])[0] == "9:16"
    seen = long_shot._probe(p["plan"]["segments"][0]["path"])
    assert (seen["width"], seen["height"]) == (p["settings"]["width"], p["settings"]["height"])
    # A shape that was asked for is kept.
    wide = long_shot.create(media=[{"video": mp4(tmp_path, 1, "upright2", size="54x96")}], settings={"aspect_ratio": "16:9"})
    assert long_shot._canvas_names(wide["settings"])[0] == "16:9"


def test_pictures_and_videos_land_in_the_order_given(takes, tmp_path):
    p = long_shot.create(media=[{"picture": png(tmp_path, "opening")}, {"video": mp4(tmp_path, 1, "first")},
                                {"video": mp4(tmp_path, 1.5, "second", size="64x64", rate=30)}])
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    # The two videos sit next to each other with nothing generated between them.
    assert [(s.get("own") or {}).get("name") for s in segs] == [None, "first.mp4", "second.mp4"]
    assert [k["index"] for k in keys] == [0, 1, 2] and len({r["id"] for r in keys + segs}) == 6
    # The picture's clip lands on the first video's first frame.
    assert long_shot.clip_inputs(p, 0)["end"] == segs[1]["own"]["first"]
    assert [long_shot.clip_state(p, i) for i in (1, 2)] == ["ready", "ready"]
    fps = long_shot._take_fps(p)
    assert segs[2]["own"]["frames"] == round(1.5 * fps)


def test_a_clip_between_two_videos_is_added_only_when_asked_for(takes, tmp_path):
    p = long_shot.create(media=[{"video": mp4(tmp_path, 1, "first")}, {"video": mp4(tmp_path, 1, "second")}])
    assert len(p["plan"]["segments"]) == 2
    p = long_shot.edit_keyframes(p["id"], insert={"at": 1, "carry": True})
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    assert [(s.get("own") or {}).get("name") for s in segs] == ["first.mp4", None, "second.mp4"]
    # It opens on the last frame of the video before it and lands on the first frame of the video after.
    assert keys[1]["source"] == "carry" and long_shot.clip_state(p, 1) != "ready"
    assert long_shot.clip_inputs(p, 1)["end"] == segs[2]["own"]["first"]


def test_media_of_pictures_alone_is_a_take_from_pictures(takes, tmp_path):
    p = long_shot.create(media=[{"picture": png(tmp_path, "a")}, {"picture": png(tmp_path, "b")}])
    assert len(p["plan"]["segments"]) == 2 and not long_shot._has_own(p) and p["duration_s"] == 10.0


def test_a_file_that_is_no_video_leaves_no_take(takes, tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    with pytest.raises(long_shot.LongShotError):
        long_shot.create(media=[{"video": mp4(tmp_path, 1, "good")}, {"video": str(broken)}], settings={"aspect_ratio": "16:9"})
    assert list(takes.iterdir()) == []
    with pytest.raises(long_shot.LongShotError, match="could not read broken.mp4"):
        long_shot.create(media=[{"video": str(broken)}])
    with pytest.raises(long_shot.LongShotError, match="not a video file"):
        long_shot.create(media=[{"video": png(tmp_path, "picture")}])
    assert list(takes.iterdir()) == []


def test_videos_of_other_sizes_and_rates_are_joined_at_the_takes(takes, tmp_path):
    p = long_shot.create(media=[{"video": mp4(tmp_path, 1, "wide")}], settings={"aspect_ratio": "16:9"})
    # Straight after it, with no picture between: the two play back to back.
    p = long_shot.edit_keyframes(p["id"], insert={"at": 1, "video": mp4(tmp_path, 1, "square", size="64x64", rate=30)})
    assert [long_shot.clip_state(p, i) for i in range(2)] == ["ready", "ready"]
    p = long_shot.finish_clips(p["id"], gpu=False)
    fps = long_shot._take_fps(p)
    seen = long_shot._probe(p["final_path"])
    assert (seen["width"], seen["height"]) == (p["settings"]["width"], p["settings"]["height"])
    assert round(seen["fps"]) in (fps, fps * long_shot.CLIP_INTERPOLATION) and p["finish"]["clips"] == 2
    assert seen["frames"] >= 2 * fps
    # A brought-in video comes in without its sound; the joined take carries only the take's own song.
    assert streams(p["plan"]["segments"][0]["path"]) == ["video"]


def test_a_video_goes_back_to_the_editor_as_it_was_given(takes, tmp_path):
    given = mp4(tmp_path, 1, "large", size="1920x1080", rate=30)
    p = long_shot.create(media=[{"video": given}])
    asked = []

    def register(path, name, folder):
        asked.append(str(path))
        return {"id": len(asked), "filename": name}

    long_shot.library_clips(p["id"], register=register)
    # The take holds a copy at its own size; the cut is made from the original.
    assert asked == [given]
