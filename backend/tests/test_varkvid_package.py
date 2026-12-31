"""Video packages: what is refused, what is kept word for word, and the round trip."""

import io
import json
import stat
import zipfile

import pytest
from PIL import Image

from backend.services.varkvid import package, plan, render, service, voice


def _picture(colour="red", size=(64, 36), **save):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG", **save)
    return out.getvalue()


def _doc(**changes):
    return {"format": "video-package", "version": 1, "title": "Sharpen the blade", "shapes": ["wide", "tall"], "style": "motivation",
            "voice": {"prefer": ["kokoro:af_heart"]}, "banner": {"left": "THE SHOP", "right": "example.com"},
            "say_as": {"Nguyen": "win"},
            "shots": [
                {"layout": "picture", "heading": "Brown tips", "say": "Show: the tips.  Nguyen says 11 of 12 are dull!", "hold": 2,
                 "picture": {"wide": "assets/a.jpg", "tall": "assets/b.jpg"}},
                {"layout": "list", "heading": "First", "items": ["Pull the wire", "Block the blade"], "say": "Do these first."},
                {"layout": "compare", "left": {"title": "Dull", "items": ["Tears"]}, "right": {"title": "Sharp", "items": ["Cuts"]},
                 "say": "Dull tears. Sharp cuts."},
                {"layout": "closing", "heading": "Done", "say": "That is it.", "action": "example.com"}], **changes}


def _zip(doc, files=None, **extra):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("video.json", doc if isinstance(doc, (str, bytes)) else json.dumps(doc))
        for name, data in (files if files is not None else {"assets/a.jpg": _picture(), "assets/b.jpg": _picture("blue")}).items():
            z.writestr(name, data)
        for name, data in extra.items():
            z.writestr(name, data)
    out.seek(0)
    return out


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "data_root", lambda: tmp_path / "data")
    monkeypatch.setattr(service, "outputs_root", lambda: tmp_path / "out")
    monkeypatch.setattr(voice, "engines", lambda: {"kokoro": True, "piper": False})
    monkeypatch.setattr(voice, "piper_models", lambda: [])
    monkeypatch.setattr(service, "_kokoro_groups", lambda: [
        {"label": "American Female", "voices": [{"id": "af_heart", "label": "Heart"}]},
        {"label": "American Male", "voices": [{"id": "am_adam", "label": "Adam"}]},
        {"label": "British Female", "voices": [{"id": "bf_emma", "label": "Emma"}]}])
    return tmp_path


def test_a_script_package_is_kept_word_for_word(home):
    opened = service.open_package(_zip(_doc()))
    planned = opened["plan"]
    assert opened["problems"] == [] and planned["notes"] == [] and opened["voice"] == "af_heart"
    assert [s["template"] for s in planned["shots"]] == ["still", "list", "compare", "closing"]
    # Words a planner's repair would cut or question come through as written.
    assert planned["shots"][0]["narration"] == "Show: the tips.  Nguyen says 11 of 12 are dull!"
    assert planned["shots"][0]["hold"] == 2 and planned["shots"][0]["media"] != planned["shots"][0]["media_tall"]
    assert service.media_path(planned["shots"][0]["media_tall"]).is_file()
    assert planned["banner"] == {"left": "THE SHOP", "right": "example.com"} and planned["say_as"] == {"Nguyen": "win"}
    assert list((home / "data" / "tmp").iterdir()) == []


def test_a_saved_package_opens_as_the_same_video(home, tmp_path):
    first = service.open_package(_zip(_doc()))
    target = tmp_path / "again.zip"
    assert service.write_package(first["plan"], target, shapes=["wide", "tall"], voice_id="af_heart") == "sharpen-the-blade.video.zip"
    second = service.open_package(str(target))
    stored = ("media", "media_tall", "media_url")
    bare = lambda p: [{k: v for k, v in s.items() if k not in stored} for s in p["shots"]]  # noqa: E731
    assert bare(second["plan"]) == bare(first["plan"])
    for key in ("title", "look", "banner", "say_as"):
        assert second["plan"][key] == first["plan"][key]
    for a, b in zip(first["plan"]["shots"], second["plan"]["shots"]):
        for name in ("media", "media_tall"):
            if a.get(name):
                assert service.media_path(a[name]).read_bytes() == service.media_path(b[name]).read_bytes()


def test_saving_takes_out_what_a_camera_and_this_machine_know(home, tmp_path):
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    opened = service.open_package(_zip(_doc(), {"assets/a.jpg": _picture(exif=exif), "assets/b.jpg": _picture()}))
    target = tmp_path / "p.zip"
    service.write_package({**opened["plan"], "asked": {"brief": "private words", "voice": "clone:my-name.wav"}}, target)
    packed = target.read_bytes()
    with zipfile.ZipFile(target) as z:
        text = z.read("video.json").decode()
        for name in z.namelist():
            assert b"SecretCamera" not in z.read(name)
    for private in ("private words", "my-name", str(home), "/api/varkvid"):
        assert private not in text and private.encode() not in packed


def test_a_conversation_and_a_missing_voice(home):
    doc = _doc(voice={"like": "deep male narrator"}, cast={"Ann": {"prefer": ["bf_emma"]}, "Ben": {}})
    doc["shots"][1]["say"] = "Ann: Ready? Ben: Yes."
    opened = service.open_package(_zip(doc))
    assert opened["voice"] == "am_adam" and opened["plan"]["cast"]["Ann"] == "bf_emma"
    assert opened["plan"]["cast"]["Ben"] not in ("", "bf_emma")
    assert [n["code"] for n in opened["plan"]["notes"]] == ["package_voice"]


def test_a_prompt_package_fills_the_brief(home):
    doc = {"format": "video-package", "version": 1, "title": "T", "prompt": "A minute on sharpening a mower blade.", "seconds": 90}
    opened = service.open_package(_zip(doc, {}))
    assert "plan" not in opened and opened["brief"]["brief"] == doc["prompt"] and opened["brief"]["seconds"] == 90


def _linked():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("video.json", json.dumps(_doc()))
        link = zipfile.ZipInfo("assets/a.jpg")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "/etc/passwd")
    out.seek(0)
    return out


def _with(shot, **changes):
    doc = _doc()
    doc["shots"][shot].update(changes)
    return doc


@pytest.mark.parametrize("made, said", [
    (lambda: io.BytesIO(b"not a zip"), "not a zip"),
    (lambda: _zip(_doc(), **{"../out.txt": "x"}), "points outside"),
    (lambda: _zip(_doc(), **{"/abs.txt": "x"}), "points outside"),
    (_linked, "is a link"),
    (lambda: _zip(_doc(), **{"assets/run.py": "x"}), "cannot carry"),
    (lambda: _zip(_doc(), **{"assets/x.svg": "<svg/>"}), "cannot carry"),
    (lambda: _zip("{nope"), "could not be read"),
    (lambda: _zip({"title": "T"}), "not a video package"),
    (lambda: _zip(_doc(version=2)), "version 2"),
    (lambda: _zip(_doc(), {"assets/a.jpg": _picture()}), 'Shot 1 asks for "assets/b.jpg"'),
    (lambda: _zip(_doc(), {"assets/a.jpg": b"no picture", "assets/b.jpg": _picture()}), "damaged"),
    (lambda: _zip(_with(0, picture="https://example.com/a.jpg")), "Shot 1"),
    (lambda: _zip(_with(0, picture="assets/../../x.jpg")), "Shot 1"),
    (lambda: _zip(_with(1, items=[])), "Shot 2"),
])
def test_a_bad_package_is_refused_with_a_reason_and_leaves_nothing(home, made, said):
    with pytest.raises(package.PackageRefused) as refused:
        service.open_package(made())
    assert said in str(refused.value)
    assert not (home / "data" / "media").exists() and not (home / "out").exists()


def test_a_package_that_unpacks_too_large_is_refused(home, monkeypatch):
    monkeypatch.setattr(package, "MAX_FILE_BYTES", 1000)
    with pytest.raises(package.PackageRefused, match="unpacks to more"):
        service.open_package(_zip(_doc(), **{"notes.txt": "0" * 5000}))


def test_the_routes_open_keep_and_save(home):
    from flask import Flask

    from backend.api.varkvid_api import varkvid_bp
    app = Flask(__name__)
    app.register_blueprint(varkvid_bp)
    client = app.test_client()
    opened = client.post("/api/varkvid/packages", data={"file": (_zip(_doc()), "a.zip"), "keep": "1"})
    assert opened.status_code == 201
    run = opened.get_json()["data"]
    saved = client.get(f"/api/varkvid/runs/{run['id']}/package")
    assert saved.status_code == 200 and "sharpen-the-blade.video.zip" in saved.headers["Content-Disposition"]
    assert service.open_package(io.BytesIO(saved.data))["title"] == "Sharpen the blade"
    assert client.post("/api/varkvid/package", json={"plan": run["plan"], "shapes": ["wide"]}).status_code == 200
    refused = client.post("/api/varkvid/packages", data={"file": (io.BytesIO(b"x"), "a.zip")})
    assert refused.status_code == 400 and "not a zip" in refused.get_data(as_text=True)


def test_music_is_kept_under_the_videos_name(home):
    import numpy as np
    import soundfile
    sounds = []
    for level in (0.1, 0.2):
        out = io.BytesIO()
        soundfile.write(out, np.full(4800, level), 48000, format="WAV")
        sounds.append(out.getvalue())
    files = {"assets/a.jpg": _picture(), "assets/b.jpg": _picture()}
    tracks = [service.open_package(_zip(_doc(music="assets/music.wav"), {**files, "assets/music.wav": s}))["track"]
              for s in (sounds[0], sounds[0], sounds[1])]
    assert tracks == ["own:Sharpen the blade.wav", "own:Sharpen the blade.wav", "own:Sharpen the blade 2.wav"]


def test_a_heading_of_several_sentences_breaks_between_them():
    from backend.services.varkvid import design, templates
    font = design.get_look("badass").heading
    text = "Side guards. Fan guards. Steps."
    block = templates._block(text, font, 860, 700, 112, 54)
    broken = templates._by_sentence(text, block, 860, 700, 54)
    assert all(line.endswith(".") for line in broken.lines) and " ".join(broken.lines) == text.upper()
    single = templates._block("Shipping is included", font, 860, 700, 112, 54)
    assert templates._by_sentence("Shipping is included", single, 860, 700, 54) is single


# ---------------------------------------------------------------- pace


def _said(seconds):
    return [voice.Spoken("Words.", "x.wav", seconds)]


def test_a_short_line_over_a_list_stays_until_the_list_can_be_read():
    shots = [{"template": "title", "heading": "Hi"},
             {"template": "list", "heading": "Pick your pattern", "items": ["Diamonds", "Slots", "Coyote faces"]},
             {"template": "statement", "heading": "Long"}, {"template": "closing", "heading": "End"}]
    placed = render._voice_layout([_said(5), _said(2), _said(12), _said(5)], shots)
    assert placed[1]["duration"] == pytest.approx(plan.shortest_seconds(shots[1])) and placed[1]["duration"] > 5
    # A shot its voice already fills is not stretched.
    assert placed[2]["duration"] == pytest.approx(render.LEAD_S + 12 + render.TAIL_S)
    assert placed[2]["start"] == pytest.approx(placed[1]["start"] + placed[1]["duration"])


def test_hold_adds_to_a_shot_and_to_the_estimate():
    shot = {"template": "statement", "heading": "Look", "narration": "word " * 20}
    held = {**shot, "hold": 3}
    a, b = (render._voice_layout([_said(6), _said(2)], [s, shot])[0]["duration"] for s in (shot, held))
    assert b - a == pytest.approx(3) and plan.estimated_seconds([held]) - plan.estimated_seconds([shot]) == pytest.approx(3)
    assert plan.held_seconds({"hold": "nonsense"}) == 0 and plan.held_seconds({"hold": 999}) == plan.MAX_HOLD_S


def test_a_clip_is_shown_long_enough_to_see(monkeypatch):
    shots = [{"template": "clip", "heading": "Watch", "video": "c.mp4"}] * 2
    for length, least in ((30.0, render.CLIP_SHOWN_S), (5.0, 5.0)):
        monkeypatch.setattr(render, "_clip_seconds", lambda path, length=length: length)
        assert render._voice_layout([_said(1), _said(1)], shots)[0]["duration"] == pytest.approx(least)
