"""A take's mouth shapes: painted once, checked, reseeded, kept. The painter and the face reader are
stand-ins (an image model and a face model); choosing the key frame, the cache, the reseeding, the
fallback and the record are real."""
import contextlib
import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

from backend.services import gpu_resource_policy, lip_sync_score, long_shot, mouth_pass as mp
from backend.tests import mouth_fixtures as fx

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg writes the test clips")
GOOD = {"EH": (0.06, 1.0), "AH": (0.10, 1.0), "OH": (0.06, 0.85), "OO": (0.02, 0.8), "SH": (0.02, 0.9), "EE": (0.03, 1.08)}


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    picture = tmp_path / "p.png"
    Image.new("RGB", (64, 64), (40, 90, 160)).save(picture)
    take = long_shot.create(title="Walk", pictures=[str(picture), str(picture)])
    video = fx.write(fx.walk(12, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * 12, 95, 832, 480, box_h=128.6)
    seen = {"painted": [], "round": [], "leases": 0, "bad": {}, "scenes": set()}

    def paint(key_png, mask_png, shape, out, seed, *, scene="", settings):
        seen["painted"].append((shape, seed))
        seen["scenes"].add(scene)
        seen["round"].append(shape)
        shutil.copyfile(key_png, out)
        return out

    def track_faces(strip, out_path, *, pad=0):
        """The strip is the key crop, then the shapes painted since the last reading, in painting order."""
        faces = [fx.crop_face()]
        for shape in seen["round"]:
            tries = sum(1 for s, _ in seen["painted"] if s == shape)
            wrong = seen["bad"].get(shape, 0) >= tries
            opening, width = GOOD.get(shape, (0.0, 1.0))
            faces.append(None if wrong and shape == "AH" else fx.crop_face(opening, 1.0 if wrong else width))
        seen["round"].clear()
        got = fx.strip_track(faces)
        Path(out_path).write_text(json.dumps(got))
        return got

    @contextlib.contextmanager
    def lease(*a, **k):
        seen["leases"] += 1
        yield True

    monkeypatch.setattr(long_shot, "paint_mouth_shape", paint)
    monkeypatch.setattr(long_shot, "mouth_painter_problem", lambda: None)
    monkeypatch.setattr(lip_sync_score, "track_faces", track_faces)
    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", lease)
    return {"id": take["id"], "video": video, "track": track, "plan": mp.crop_plan(track, anchor="mouth"), "seen": seen}


def _shapes(lab, **kw):
    return long_shot.mouth_shapes(lab["id"], lab["video"], lab["track"], lab["plan"], 0, 12, **kw)


def test_nine_shapes_are_painted_once_under_one_lease_and_the_closure_is_the_footage(lab):
    first = _shapes(lab)
    folder = Path(first["folder"])
    assert first["passed"] == 9 == first["of"] and first["table"]["AH"] == "AH" and first["table"]["MBP"] == "REST"
    assert first["shapes"]["MBP"]["from"] == "footage" and first["painter"] == long_shot.MOUTH_PAINTER
    assert folder.parent == long_shot.project_dir(lab["id"]) / "mouth" and folder.name == f"shapes_{first['key']}"
    assert all((folder / f"{s}.png").is_file() and (folder / f"{s}_area.png").is_file() for s in mp.PAINTED if s != "MBP")
    assert (folder / "shapes.png").is_file() and first["shapes"]["OO"]["mask"] == "tight" and first["shapes"]["AH"]["mask"] == "wide"
    assert first["shapes"]["TEETH"]["mask"] == "tight" and first["shapes"]["EE"]["mask"] == "medium"
    assert all((folder / f"mask_{kind}.png").is_file() for kind in ("wide", "medium", "tight"))
    assert Image.open(folder / "key.png").size == (mp.PAINT_PX, mp.PAINT_PX)
    assert len(lab["seen"]["painted"]) == 9 and lab["seen"]["leases"] == 1
    again = _shapes(lab)
    assert again["key"] == first["key"] and len(lab["seen"]["painted"]) == 9 and lab["seen"]["leases"] == 1


def test_the_painter_is_never_told_what_the_takes_keyframe_shows(lab):
    """The crop is a face close up; the wide picture's words made the painter paint clothing into it."""
    p = long_shot.load(lab["id"])
    for key in p["plan"]["keyframes"]:
        key["seen"] = {"path": key["path"], "text": "A hiker in a gray hood at dusk in falling snow"}
    p["plan"]["look"] = "soft cold light, film grain"
    long_shot.save(p)
    _shapes(lab)
    assert lab["seen"]["scenes"] == {""}


def test_a_shape_that_fails_is_painted_on_the_next_seed_and_the_first_pass_is_kept(lab):
    lab["seen"]["bad"] = {"OO": 1}                       # the first seed paints it too wide; the second is right
    got = _shapes(lab, seed=42)
    seeds = [seed for s, seed in lab["seen"]["painted"] if s == "OO"]
    assert seeds == [42, 43] and got["shapes"]["OO"]["ok"] and got["shapes"]["OO"]["seed"] == 43
    assert got["shapes"]["OO"]["tries"] == [{"seed": 42, "why": "the mouth is not rounded"}, {"seed": 43, "why": None}]
    assert [seed for s, seed in lab["seen"]["painted"] if s == "EE"] == [42]


def test_a_shape_that_never_passes_is_left_out_and_its_cues_fall_back(lab):
    lab["seen"]["bad"] = {"AH": 99, "OH": 99}            # AH is never found; OH is never rounded
    got = _shapes(lab)
    count = lambda shape: sum(1 for s, _ in lab["seen"]["painted"] if s == shape)
    assert count("AH") == count("OH") == long_shot.SHAPE_TRIES and count("EH") == 1
    assert got["shapes"]["AH"]["ok"] is False and got["shapes"]["AH"]["why"] == "the face was not found"
    assert got["shapes"]["OH"]["why"] == "the mouth is not rounded" and got["passed"] == 7
    assert (got["table"]["AH"], got["table"]["OH"]) == ("EH", "OO")


def test_a_missing_painter_is_said_before_any_gpu_work(lab, monkeypatch):
    monkeypatch.setattr(long_shot, "mouth_painter_problem", lambda: "Install it under Models.")
    with pytest.raises(long_shot.LongShotError, match="Install it under Models"):
        _shapes(lab)
    assert lab["seen"]["leases"] == 0 and lab["seen"]["painted"] == []
