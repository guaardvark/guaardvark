"""VarkVid's plan repair, timing and project writing. No model, GPU or melt needed."""

from pathlib import Path

import numpy as np
import pytest
import soundfile

from backend.services.varkvid import captions, design, mlt, music, plan
from backend.services.varkvid.render import SHAPES
from backend.services.varkvid.scene import FPS, Frame, Layer, Scene, SceneContext, format_number, parse_number
from backend.services.varkvid.templates import BUILDERS, FIELDS, Overflow

BRIEF = "Why local flour matters. Sales rose 40 percent."


def _reply(*middle):
    return {
        "title": "Local flour",
        "summary": "Why it matters.",
        "mood": "warm",
        "open": {"show": "Why local flour matters", "say": "Good bread starts close to home. Here is why it matters."},
        "middle": list(middle),
        "close": {"show": "Buy from your mill", "say": "Find the mill nearest you. Start with one bag."},
    }


def test_any_reply_gives_a_plan_that_opens_and_closes():
    for reply in (None, "garbage", {}, {"shots": []}, {"shots": [{"kind": "nope"}]}):
        result = plan.normalise(reply, BRIEF, seconds=30)
        assert result["shots"][0]["template"] == "title"
        assert result["shots"][-1]["template"] == "closing"


def test_a_failed_planner_is_reported_to_the_person():
    result = plan.normalise(None, BRIEF, seconds=30)
    assert any(n["code"] == "planner_fallback" and n["level"] == "check" for n in result["notes"])


def test_a_stat_the_brief_never_gave_is_removed():
    reply = _reply({"kind": "stat", "number": "73%", "show": "of bakers agree", "say": "Most bakers agree on this."})
    result = plan.normalise(reply, BRIEF, seconds=30)
    assert "stat" not in [s["template"] for s in result["shots"]]
    assert any(n["code"] == "stat_number_not_given" for n in result["notes"])


def test_a_stat_from_the_brief_stays():
    reply = _reply({"kind": "stat", "number": "40%", "show": "rise in sales", "say": "Sales went up by 40 percent."})
    result = plan.normalise(reply, BRIEF, seconds=30)
    assert [s for s in result["shots"] if s["template"] == "stat"][0]["value"] == "40%"


def test_a_chart_of_invented_numbers_is_removed():
    reply = _reply({"kind": "chart", "show": "Sales", "say": "Sales grew.",
                    "bars": [{"label": "Before", "value": "100"}, {"label": "After", "value": "140"}]})
    result = plan.normalise(reply, BRIEF, seconds=30)
    assert "chart" not in [s["template"] for s in result["shots"]]


def test_an_invented_number_in_narration_is_flagged_not_hidden():
    reply = _reply({"kind": "statement", "show": "A long tradition", "say": "Bakers here have milled flour for 300 years."})
    result = plan.normalise(reply, BRIEF, seconds=30)
    assert any(n["code"] == "number_not_in_brief" and n["value"] == "300" for n in result["notes"])


def test_list_items_the_voice_skips_are_read_out():
    reply = _reply({"kind": "list", "show": "Three reasons", "items": ["Fresher taste", "Shorter trucks"],
                    "say": "There are good reasons to change."})
    result = plan.normalise(reply, BRIEF, seconds=30)
    shot = [s for s in result["shots"] if s["template"] == "list"][0]
    assert "Fresher taste" in shot["narration"]


def test_markup_and_stage_directions_are_cleaned():
    assert plan.clean_text("**Bold** [music swells] Narrator: hello") == "Bold  hello".replace("  ", " ")


def test_shorten_never_cuts_a_word():
    assert plan.shorten("one two three four", 9) == "one two"


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("look", list(design.LOOKS))
def test_every_planned_shot_fits_every_look_and_shape(shape, look):
    reply = _reply(
        {"kind": "statement", "show": "Flour does the quiet work in every loaf", "say": "Flour matters most."},
        {"kind": "list", "show": "Why it helps", "items": ["Fresher taste", "Shorter trucks", "A local job"], "say": "Fresher taste. Shorter trucks. A local job."},
        {"kind": "steps", "show": "How to switch", "items": ["Find a mill", "Order a sack", "Bake a test loaf"], "say": "Find a mill. Order a sack. Bake a test loaf."},
    )
    result = plan.normalise(reply, BRIEF, seconds=60, shapes=(shape,), look=look)
    for shot in result["shots"]:
        ok, reason = plan.fits(shot, SHAPES[shape], design.get_look(look))
        assert ok, reason


def test_text_too_long_for_a_layout_is_refused_by_the_layout():
    frame = Frame(1920, 1080)
    scene = Scene(0, "statement", 0.0, 5.0)
    ctx = plan._Dry(scene, frame, design.get_look("midnight"), Path("."), [], 0.4, 4.0)
    with pytest.raises(Overflow):
        BUILDERS["statement"](ctx, {"heading": " ".join(["word"] * 400)})


def test_every_template_has_a_builder():
    assert set(FIELDS) == set(BUILDERS)


def test_numbers_count_up_in_their_own_format():
    info = parse_number("$2.4M")
    assert format_number(info, 1.25) == "$1.2M" or format_number(info, 1.25) == "$1.3M"
    assert parse_number("no number") is None


def test_word_times_fill_the_sentence():
    words = captions.word_times("One two three.", 1.0, 2.0)
    assert words[0][1] == 1.0
    assert words[-1][2] == pytest.approx(2.0)


def test_captions_stay_short_and_keep_no_lone_word():
    timed = captions.word_times("Backing up your photos takes less time than you might think today.", 0.0, 5.0)
    cues = captions.phrases(timed, captions.MAX_CHARS_TALL)
    assert all(len(c.text) <= captions.MAX_CHARS_TALL + 12 for c in cues)
    assert all(len(c.text.split()) > 1 for c in cues)


def test_srt_times(tmp_path):
    path = tmp_path / "c.srt"
    captions.write_srt([captions.Cue("Hello there", 1.5, 2.25)], path)
    assert "00:00:01,500 --> 00:00:02,250" in path.read_text()


def test_the_bed_ducks_under_speech():
    level = music.duck_level([(1.0, 3.0)], 6.0)
    pairs = dict((int(a), float(b)) for a, b in (p.split("=") for p in level.split(";")))
    assert pairs[0] == music.BED_OPEN_DB
    assert pairs[mlt.frames(2.0) if mlt.frames(2.0) in pairs else mlt.frames(1.0)] == music.BED_UNDER_VOICE_DB


def test_short_gaps_keep_the_bed_down():
    level = music.duck_level([(1.0, 2.0), (2.5, 3.0)], 6.0)
    assert level.count(str(int(music.BED_OPEN_DB))) <= 4


def _tone(path: Path, seconds: float) -> None:
    t = np.linspace(0, seconds, int(seconds * 48000), dtype=np.float32)
    soundfile.write(str(path), np.stack([np.sin(t * 440 * 6.28)] * 2, axis=1) * 0.3, 48000)


def test_a_track_is_fitted_to_the_exact_length(tmp_path):
    source = tmp_path / "t.wav"
    _tone(source, 30.0)
    track = music.Track(path=str(source), bpm=120.0, loop_start=4.0, loop_end=26.0)
    for seconds in (12.0, 30.0, 75.0):
        assert music.fit(track, seconds).shape[0] == int(seconds * music.SAMPLE_RATE)


def test_a_person_s_own_track_is_cut_and_faded(tmp_path):
    source = tmp_path / "t.wav"
    _tone(source, 5.0)
    audio = music.fit(music.Track(path=str(source)), 12.0)
    assert audio.shape[0] == int(12.0 * music.SAMPLE_RATE)
    assert abs(float(audio[-1, 0])) < 0.01


def test_project_uses_relative_paths_and_shotcut_marks(tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"x")
    frame = Frame(1920, 1080)
    clip = mlt.Clip(Layer(str(picture), 0, 2, "rise"), 0, 60, "element")
    project = mlt.Project(frame, 60, [("V1", [clip])], [])
    text = mlt.write_project(project, tmp_path / "project.mlt").read_text()
    assert str(tmp_path) not in text
    assert 'name="shotcut">1' in text
    assert "qtblend" in text


def test_text_arrives_quickly_and_then_holds_still():
    frame = Frame(1920, 1080)
    rect, distort = mlt.layer_rect(Layer("x", 0, 4, "rise", 0.5, "fade"), frame, 120)
    assert not distort
    assert rect.startswith("0q=")
    keys = rect.split(";")
    assert keys[1].split("=")[1] == keys[2].split("=")[1]


def test_a_preview_is_a_picture():
    from backend.services.varkvid import render
    shot = {"template": "statement", "heading": "Small steps add up", "narration": "Small steps add up over a year."}
    image = render.preview(shot, "midnight", "wide", 1, 3)
    assert image[:2] == b"\xff\xd8"


@pytest.mark.parametrize("shape", ["wide", "tall"])
def test_the_shade_behind_a_photo_heading_runs_to_the_foot_of_the_frame(shape):
    from backend.services.varkvid import templates
    frame = SHAPES[shape]
    drawn = []

    class Kept(SceneContext):
        dry = True

        def add(self, picture, name, start=0.0, **kwargs):
            drawn.append((name, picture))
            return Layer("", start, 1.0)

    ctx = Kept(Scene(0, "still", 0.0, 8.0), frame, design.get_look("midnight"), Path("."), [], 0.4, 7.4)
    templates.still(ctx, {"template": "still", "heading": "The part"})
    shade = np.asarray(dict(drawn)["scrim"])[:, frame.width // 2, 3].astype(int)
    assert shade[-1] == shade.max() > 150
    assert (np.diff(shade) >= 0).all()
    assert np.diff(shade).max() <= 4


def test_the_push_in_on_a_photo_never_cuts_its_top_edge():
    frame = SHAPES["wide"]
    rect, _ = mlt.layer_rect(Layer("x", 0, 4, "fade", 0.3, "none", anchor=(0.5, 0.0), drift=(1.0, 1.07)), frame, 120)
    tops = [float(key.split("=")[1].split()[1]) for key in rect.split(";")]
    assert tops == [0.0] * len(tops)


def test_a_photo_shot_previews_with_its_photo(tmp_path, monkeypatch):
    import io

    from PIL import Image

    from backend.services.varkvid import service
    monkeypatch.setattr(service, "data_root", lambda: tmp_path)
    (tmp_path / "media").mkdir()
    Image.new("RGB", (800, 450), (250, 10, 10)).save(tmp_path / "media" / "kept.png")
    outside = tmp_path / "outside.png"
    Image.new("RGB", (800, 450), (10, 250, 10)).save(outside)
    shot = {"template": "still", "heading": "The part", "narration": "This is the part."}

    def top(sent):
        picture = Image.open(io.BytesIO(service.preview(sent, "midnight", "wide", 1, 3)))
        return picture.getpixel((picture.width // 2, 20))

    assert top({**shot, "media": "kept.png"})[0] > 200
    assert top({**shot, "media": "gone.png", "image": str(outside)})[1] < 200


def test_a_percent_inside_a_line_becomes_a_counting_figure():
    reply = _reply({"kind": "statement", "show": "Sales rose 40 percent", "say": "Sales went up by 40 percent this year."})
    result = plan.normalise(reply, BRIEF, seconds=30)
    shot = [s for s in result["shots"] if s["template"] == "stat"][0]
    assert shot["value"] == "40%"
    assert shot["label"] == "Sales rose"


def test_field_names_typed_into_a_sentence_are_cut():
    assert plan.clean_text("We bake every day. show: Fresh bread items: [") == "We bake every day."


def test_every_layout_commits_the_model_to_its_fields():
    from backend.services.varkvid import writer
    branches = writer.schema(4)["properties"]["middle"]["items"]["anyOf"]
    required = {b["properties"]["kind"]["enum"][0]: b["required"] for b in branches}
    assert "items" in required["list"]
    assert "left_items" in required["compare"]
    assert "stat" not in required
    assert "stat" in {b["properties"]["kind"]["enum"][0] for b in writer.schema(4, True)["properties"]["middle"]["items"]["anyOf"]}


def test_word_times_line_up_with_punctuation_split_off():
    from backend.services.varkvid import voice
    tokens = [{"text": "Hello", "start": 0.0, "end": 0.4}, {"text": ",", "start": 0.4, "end": 0.4},
              {"text": "world", "start": 0.5, "end": 0.9}, {"text": ".", "start": 0.9, "end": 0.9}]
    assert voice.match_words("Hello, world.", tokens) == [("Hello,", 0.0, 0.4), ("world.", 0.5, 0.9)]
    assert voice.match_words("Something else", tokens) is None


class _FoundryReply:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


def test_a_saved_voice_is_sent_to_chatterbox_and_gets_estimated_word_times(monkeypatch, tmp_path):
    from backend.services.varkvid import voice
    source = tmp_path / "plugin.wav"
    source.write_bytes(b"RIFF")
    sent = []

    def post(url, json=None, timeout=None):
        sent.append(json)
        return _FoundryReply(200, {"path": str(source), "meta": {"backend": "chatterbox"}})

    monkeypatch.setattr(voice.requests, "post", post)
    out = tmp_path / "line.wav"
    assert voice.foundry_voice("Hello there.", "clone:anna.wav", out) == []
    assert sent[0]["voice_id"] == "clone:anna.wav" and sent[0]["backend"] == "chatterbox"
    assert out.exists()
    # No timings from Chatterbox: the sentence is not lined up, and the render estimates.
    assert voice.match_words("Hello there.", []) is None
    assert [w for w, _, _ in captions.word_times("Hello there.", 0.0, 1.0)] == ["Hello", "there."]
    # A built-in voice still goes to Kokoro.
    voice.foundry_voice("Hello there.", "af_heart", tmp_path / "other.wav")
    assert sent[1]["backend"] == "kokoro"


@pytest.mark.parametrize("engine", ["auto", "kokoro", "piper"])
def test_a_refused_saved_voice_stops_the_render_and_piper_never_reads_the_line(monkeypatch, tmp_path, engine):
    from backend.services.varkvid import voice
    refusal = "Consent for 'anna.wav' was withdrawn."
    monkeypatch.setattr(voice.requests, "post",
                        lambda url, json=None, timeout=None: _FoundryReply(403, {"detail": refusal}))
    piper = []
    monkeypatch.setattr(voice, "piper_voice", lambda *a: piper.append(a) or [])
    monkeypatch.setattr(voice, "piper_models", lambda: [Path("en_US-ryan-high.onnx")])
    with pytest.raises(voice.VoiceUnavailable) as raised:
        voice.speak(["One line."], tmp_path / "voice", voice="clone:anna.wav", engine=engine)
    assert refusal in str(raised.value)
    assert piper == []


def test_a_speakers_saved_voice_is_not_replaced_by_the_narrator(monkeypatch, tmp_path):
    from backend.services.varkvid import voice
    asked = []

    def refuse(text, who, output):
        asked.append(who)
        raise voice.VoiceUnavailable("stop here")

    monkeypatch.setattr(voice, "foundry_voice", refuse)
    with pytest.raises(voice.VoiceUnavailable):
        voice.speak(["A: Hello."], tmp_path / "voice", voice="af_heart", engine="kokoro",
                    cast={"A": "clone:anna.wav"})
    assert asked == ["clone:anna.wav"]


def test_a_render_names_the_saved_voices_that_are_gone(monkeypatch):
    from backend.services.varkvid import service
    monkeypatch.setattr(service, "_saved_voices", lambda: [{"id": "clone:anna.wav", "label": "Anna"}])
    planned = {"cast": {"A": "clone:anna.wav", "B": "clone:old.wav", "C": "af_heart"}}
    assert service.missing_saved_voices(planned, "clone:gone.wav") == ["clone:gone.wav", "clone:old.wav"]
    assert service.missing_saved_voices(planned | {"cast": {"A": "clone:anna.wav"}}, "af_heart") == []
    assert service.missing_saved_voices({}, None) == []


def test_a_cast_splits_narration_between_its_voices():
    from backend.services.varkvid import voice
    cast = {"A": "af_heart", "B": "am_michael"}
    assert voice.parts("A: How much? B: One card. It fits. A: One.", cast) == [
        ("How much?", "af_heart"), ("One card. It fits.", "am_michael"), ("One.", "af_heart")]
    assert voice.parts("Before anyone is named. B: Then him.", cast) == [
        ("Before anyone is named.", None), ("Then him.", "am_michael")]
    # Without a cast a name and colon are ordinary words, and so is a name inside a word.
    assert voice.parts("A: stays as written.", None) == [("A: stays as written.", None)]
    assert voice.parts("B: Vitamin A: good.", {"B": "am_michael"}) == [("Vitamin A: good.", "am_michael")]
    assert voice.spoken_text("A: Hello. B: Hi.", cast) == "Hello. Hi."


def test_every_style_names_painters_that_exist():
    from backend.services.varkvid import captions, style
    for look in design.LOOKS.values():
        assert look.ground in style.GROUNDS, look.id
        assert look.decor in style.DECOR, look.id
        assert look.cut in {"swipe", "wipe", "slash", "chevron", "glitch", "flash", "dip", "iris", "none"}, look.id
        assert look.caption in {"pill", "block", "soft", "line", "bold"}, look.id
        cue = captions.Cue("Two words", 0.0, 1.0, [("Two", 0.0, 0.5), ("words", 0.5, 1.0)])
        assert captions.draw_cue(cue, Frame(960, 540), 0, captions.lit_colour(look), look).getbbox()


def test_a_look_from_before_styles_opens_in_a_style():
    assert design.look_id("midnight") == "cool"
    assert design.look_id("High-Tech") == "high-tech"
    assert design.look_id("no such style") is None
    result = plan.normalise(_reply(), BRIEF, look="paper")
    assert result["look"] == "calm"


def test_energy_follows_the_real_route_between_parts():
    from backend.services.varkvid import machine
    kind, points = machine.wire("ssd", "ram")
    processor = machine.PARTS["cpu"].at
    assert kind == "data" and min(abs(p - processor).max() for p in points) < 0.2
    assert machine.wire("gpu", "gpu") is None and machine.wire("ssd", "case") is None


def test_boxes_are_painted_back_to_front():
    import numpy as np
    from backend.services.varkvid import machine
    lo = np.array([[0, 0, 5], [0, 0, 0], [0, 0, 2.5]], float)
    for eye, wanted in (((0.5, 0.5, 50.0), [1, 2, 0]), ((0.5, 0.5, -50.0), [0, 2, 1])):
        order = []
        machine._back_to_front(lo, lo + 1, np.array(eye), np.arange(3), order)
        assert order == wanted


def _machine(**shot):
    from backend.services.varkvid import machine
    words = [("Then", 0.4, 0.6), ("the", 0.6, 0.8), ("SSD", 2.0, 2.4), ("fills", 3.0, 3.3), ("memory.", 4.0, 4.5)]
    return machine.direct(shot, width=480, height=270, duration=6.0, voice=(0.4, 5.0), words=words, font="", base=(4, 8, 15))


def test_a_machine_part_lights_on_the_word_that_names_it():
    timed = _machine(parts=["ssd", "ram"], flow=["ssd>ram", "nowhere>ram"], view=["whole", "ssd"])
    assert dict(timed.lights) == pytest.approx({"ssd": 1.92, "ram": 3.92})
    assert [(a, b) for a, b, *_ in timed.flows] == [("ssd", "ram")]
    assert timed.flows[0][3] > 1.92
    assert len(timed.cameras) == 2


def test_a_lit_part_changes_the_picture():
    from backend.services.varkvid import machine
    from PIL import ImageChops
    painter = machine.Painter(_machine(parts=["ram"], view=["board"]))
    assert painter.frame(5.0).size == (480, 270)
    assert ImageChops.difference(painter.frame(3.8), painter.frame(4.1)).getbbox()


def test_the_monitor_cable_ends_on_one_of_the_cards_own_sockets():
    from backend.services.varkvid import machine
    _, points = machine.wire("gpu", "monitor")
    bracket = next(solid for solid in machine.build() if solid.part == "card_ports")
    assert points[0][0] < bracket.lo[0] and all(bracket.lo[i] <= points[0][i] <= bracket.hi[i] for i in (1, 2))
    assert all(p[0] < bracket.lo[0] for p in points), "the cable runs back through the case"


def test_the_power_button_reaches_its_pins():
    from backend.services.varkvid import machine
    kind, points = machine.wire("button", "front_panel")
    pins = next(solid for solid in machine.build() if solid.part == "front_panel")
    assert kind == "power" and np.all(points[-1][:2] >= pins.lo[:2] - 0.3) and np.all(points[-1][:2] <= pins.hi[:2] + 0.3)


def test_a_machine_shot_is_checked_before_it_renders():
    from backend.services.varkvid import service
    good = {"template": "machine", "heading": "Inside", "narration": "The memory.", "parts": ["ram"], "view": ["board"]}
    assert service.review({"shots": [good], "look": "high-tech"}, ["wide", "tall"]) == []
    for wrong in ({"parts": ["flux"]}, {"flow": ["ram>case"]}, {"view": ["moon"]}):
        assert [p["code"] for p in service.review({"shots": [{**good, **wrong}]}, ["wide"])] == ["unknown_part"]


def test_a_machine_clip_is_written_by_workers_of_its_own(tmp_path):
    import shutil
    from dataclasses import replace
    from backend.services.varkvid import machine
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    machine.write(replace(_machine(parts=["ram"]), duration=0.3), tmp_path / "m.mp4", 30)
    assert (tmp_path / "m.mp4").stat().st_size > 1000


def test_a_voice_sample_is_the_first_line_that_speaker_has():
    from backend.services.varkvid import service
    lines = ["A: Why bake at home? B: It costs less than you think, and it tastes better than anything you can buy. Try it.",
             "A: What do I need?"]
    assert service.sample_line(lines, ["A", "B"], "A") == "Why bake at home?"
    assert service.sample_line(lines, ["A", "B"], "B").startswith("It costs less")
    assert "Try it" not in service.sample_line(lines, ["A", "B"], "B")
    assert service.sample_line(lines, ["A", "B"], None) == ""
    assert service.sample_line(["Good bread starts at home."], [], None) == "Good bread starts at home."


def _hear_client(monkeypatch, asked):
    from flask import Flask

    from backend.api.varkvid_api import varkvid_bp
    from backend.services.varkvid import service, voice

    def speak(lines, folder, *, voice=None, engine="auto", cast=None, **_):
        folder.mkdir(parents=True, exist_ok=True)
        asked.append((lines, voice, engine, cast))
        row = []
        for i, (said, who) in enumerate(parts(lines[0], cast)):
            path = folder / f"{i}.wav"
            soundfile.write(str(path), np.full((4800, 2), 0.1), 48000)
            row.append(Spoken(said, str(path), 0.1, voice=who or voice))
        return [row]

    Spoken, parts = voice.Spoken, voice.parts
    monkeypatch.setattr(voice, "speak", speak)
    monkeypatch.setattr(voice, "piper_models", lambda: [])
    monkeypatch.setattr(service, "_saved_voices", lambda: [])
    app = Flask(__name__)
    app.register_blueprint(varkvid_bp)
    return app.test_client()


def test_listening_to_a_shot_reads_it_in_its_voices(monkeypatch):
    import io

    from backend.services.varkvid.render import SPEAKER_GAP_S
    asked = []
    client = _hear_client(monkeypatch, asked)
    cast = {"A": "af_heart", "B": "am_michael"}
    reply = client.post("/api/varkvid/hear", json={"voice": "bf_emma", "cast": cast, "narration": "A: Ready? B: Yes."})
    assert reply.status_code == 200 and reply.mimetype == "audio/wav"
    assert asked == [(["A: Ready? B: Yes."], "bf_emma", "kokoro", cast)]
    assert soundfile.info(io.BytesIO(reply.data)).duration == pytest.approx(0.2 + SPEAKER_GAP_S, abs=0.001)


def test_listening_to_a_voice_uses_the_plan_then_the_stock_line(monkeypatch):
    asked = []
    client = _hear_client(monkeypatch, asked)
    ask = lambda **body: client.post("/api/varkvid/hear", json=body).status_code  # noqa: E731
    assert ask(voice="af_heart", narrations=["B: Good bread."], names=["B"], speaker="B", sample="Stock.") == 200
    assert ask(voice="af_heart", narrations=["B: Good bread."], names=["B"], speaker=None, sample="Stock.") == 200
    assert [lines[0] for lines, *_ in asked] == ["Good bread.", "Stock."]
    assert ask(voice="af_heart") == 400
    assert ask(voice="clone:gone.wav", sample="Stock.") == 400


def test_listening_says_why_no_voice_can_read(monkeypatch):
    from backend.services.varkvid import voice
    client = _hear_client(monkeypatch, [])

    def refuse(*_, **__):
        raise voice.VoiceUnavailable("No voice is available.")

    monkeypatch.setattr(voice, "speak", refuse)
    reply = client.post("/api/varkvid/hear", json={"sample": "Stock."})
    assert reply.status_code == 503 and "No voice is available." in reply.get_data(as_text=True)


# ------------------------------------------------------------------ banner, a picture per shape, and names as they sound


def _strip(path: Path, size, box, colour=(10, 10, 10, 255)) -> str:
    from PIL import Image
    picture = Image.new("RGBA", size, (0, 0, 0, 0))
    picture.paste(colour, box)
    picture.save(path)
    return str(path)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """VarkVid's media folder in a scratch place, with a wide red and a tall blue picture in it."""
    from PIL import Image

    from backend.services.varkvid import service
    monkeypatch.setattr(service, "data_root", lambda: tmp_path)
    folder = tmp_path / "media"
    folder.mkdir()
    Image.new("RGB", (1920, 1080), (220, 20, 20)).save(folder / "wide.png")
    Image.new("RGB", (1080, 1920), (20, 20, 220)).save(folder / "tall.png")
    return folder


@pytest.mark.parametrize("shape", list(SHAPES))
def test_a_banner_keeps_its_place_clear_of_words(tmp_path, shape):
    from backend.services.varkvid import style
    plain, look = SHAPES[shape], design.get_look("badass")
    w, h = plain.width, plain.height
    assert style.with_banner(plain, None, look) == (plain, None)
    assert style.with_banner(plain, {"left": " ", "right": ""}, look) == (plain, None)

    head = {"image": _strip(tmp_path / "head.png", (w, h), (0, 0, w, 240))}
    frame, picture = style.with_banner(plain, head, look)
    assert picture.size == (w, h) and frame.clear_top == 240
    assert frame.top > 240 and frame.bottom == plain.bottom

    foot = {"image": _strip(tmp_path / "foot.png", (w, h), (0, int(h * 0.75), w, h))}
    frame, _ = style.with_banner(plain, foot, look)
    long = captions.Cue("Longer words that need a second line to be read at all", 0.0, 1.0)
    for name in design.LOOKS:
        caption = captions.draw_cue(long, frame, look=design.get_look(name))
        assert caption.getchannel("A").getbbox()[3] <= h - frame.clear_bottom, name
    assert frame.bottom < plain.bottom


def test_a_banner_that_would_hide_the_video_is_refused(tmp_path):
    from backend.services.varkvid import style
    look = design.get_look("badass")
    cases = {"banner_covers": {"image": _strip(tmp_path / "full.png", (1920, 1080), (0, 0, 1920, 1080))},
             "banner_empty": {"image": _strip(tmp_path / "none.png", (1920, 1080), (0, 0, 0, 0))},
             "banner_missing": {"image": str(tmp_path / "gone.png")},
             "banner_too_long": {"left": "A very long name for a shop " * 5, "right": "example.com"}}
    for code, banner in cases.items():
        with pytest.raises(style.BannerProblem) as raised:
            style.with_banner(SHAPES["tall"], banner, look)
        assert raised.value.code == code


@pytest.mark.parametrize("look", list(design.LOOKS))
def test_a_banner_of_words_fits_every_style_and_shape(look):
    from backend.services.varkvid import style
    for frame in SHAPES.values():
        clear, picture = style.with_banner(frame, {"left": "Example Garden Supply", "right": "example-garden-supply.com"},
                                           design.get_look(look))
        left, top, right, bottom = picture.getbbox()
        assert (left, top, right) == (0, 0, frame.width) and bottom == clear.clear_top < frame.height * 0.1


def test_every_preview_draws_the_banner(store):
    import io

    from PIL import Image

    from backend.services.varkvid import service
    _strip(store / "bar.png", (1920, 1080), (0, 0, 1920, 100), (0, 255, 0, 255))
    for shot in ({"template": "statement", "heading": "Small steps add up", "narration": "Small steps."},
                 {"template": "still", "heading": "The part", "narration": "This part.", "media": "wide.png"}):
        without = Image.open(io.BytesIO(service.preview(shot, "badass", "wide", 1, 3)))
        drawn = Image.open(io.BytesIO(service.preview(shot, "badass", "wide", 1, 3, {"media": "bar.png"})))
        assert drawn.getpixel((480, 20))[1] > 230 > without.getpixel((480, 20))[1]
        assert drawn.getpixel((480, 100))[1] < 230


def test_a_shot_shows_the_picture_made_for_its_shape(store):
    import io

    from PIL import Image

    from backend.services.varkvid import service

    def seen(shot, shape):
        r, _, b = Image.open(io.BytesIO(service.preview(shot, "cool", shape, 1, 3))).getpixel((200, 20))
        return "wide" if r > b else "tall"

    shot = {"template": "still", "heading": "The part", "narration": "This part."}
    both = {**shot, "media": "wide.png", "media_tall": "tall.png"}
    assert [seen(both, "wide"), seen(both, "tall")] == ["wide", "tall"]
    assert seen({**shot, "media": "wide.png"}, "tall") == "wide"
    assert seen({**shot, "media_tall": "tall.png"}, "wide") == "tall"
    assert service._with_media({"shots": [both]}, "tall")["shots"][0]["image"].endswith("tall.png")

    def codes(changed, shapes):
        return [p["code"] for p in service.review({"shots": [{**both, **changed}]}, shapes)]

    assert codes({}, ["wide", "tall"]) == []
    assert codes({"media_tall": "gone.png"}, ["wide", "tall"]) == ["no_media"]
    assert codes({"media_tall": "gone.png"}, ["wide"]) == []
    assert codes({"media": None, "media_tall": None}, ["wide"]) == ["missing"]


def test_a_banner_that_cannot_be_drawn_is_found_before_a_render(store):
    from backend.services.varkvid import service
    shot = {"template": "statement", "heading": "Small steps", "narration": "Small steps."}
    found = service.review({"shots": [shot], "banner": {"media": "gone.png"}}, ["wide", "tall"])
    assert found == [{"shot": None, "code": "banner_missing"}]
    assert "banner" in service._cannot_render(found, "r") and "shot(s)" not in service._cannot_render(found, "r")
    # A path sent with a plan is never opened.
    assert service._banner({"banner": {"image": "/etc/hostname"}}, "wide") == {"left": None, "right": None}


def test_a_name_is_spoken_one_way_and_shown_another():
    from backend.services.varkvid.voice import Said
    names = {"Nguyen": "win", "Example.com": "Example dot com", "US": "U.S.", "Bad Boy": "bad-boy"}
    said = Said("Ask Nguyen's team, or nguyen, to call us in the US.", names)
    assert said.spoken == "Ask win's team, or win, to call us in the U.S.."
    said = Said("Go to Example.com today.", names)
    assert said.spoken == "Go to Example dot com today."
    timed = said.shown_times([(w, float(i), i + 0.9) for i, w in enumerate(said.spoken.split())])
    assert timed == [("Go", 0.0, 0.9), ("to", 1.0, 1.9), ("Example.com", 2.0, 4.9), ("today.", 5.0, 5.9)]
    # Two written words inside one spoken one share its time.
    pair = Said("A Bad Boy mower", names)
    assert pair.spoken == "A bad-boy mower"
    timed = pair.shown_times([("A", 0.0, 0.2), ("bad-boy", 0.2, 0.9), ("mower", 1.0, 1.4)])
    assert [w for w, _, _ in timed] == ["A", "Bad", "Boy", "mower"]
    assert timed[1][1] == pytest.approx(0.2) and timed[2][2] == pytest.approx(0.9) and timed[3][1:] == (1.0, 1.4)
    plain = Said("Nothing to change here.", names)
    assert plain.spoken == plain.shown and not plain.changed


@pytest.mark.parametrize("timed", [True, False])
def test_captions_keep_the_written_name_in_step_with_the_spoken_one(monkeypatch, tmp_path, timed):
    from backend.services.varkvid import voice
    heard = []

    def engine(text, who, output):
        heard.append(text)
        _tone(output, 2.0)
        return [{"text": w, "start": i * 0.4, "end": i * 0.4 + 0.3} for i, w in enumerate(text.split())] if timed else []

    monkeypatch.setattr(voice, "foundry_voice", engine)
    [[line], [other]] = voice.speak(["Ask Ngo Nguyen now.", "No names here."], tmp_path / "voice", engine="kokoro",
                                    say_as={"Ngo Nguyen": "no win"})
    assert heard == ["Ask no win now.", "No names here."]
    assert line.text == "Ask Ngo Nguyen now." and [w for w, _, _ in line.words] == ["Ask", "Ngo", "Nguyen", "now."]
    assert (other.words is not None) == timed
    if timed:
        assert line.words[1][1:] == pytest.approx((0.4, 0.8), abs=0.15) and line.words[3][1] == pytest.approx(1.2, abs=0.05)
    else:
        assert line.words[0][1] == 0.0 and line.words[-1][2] == pytest.approx(line.duration)


def test_a_revised_plan_keeps_its_banner_and_names(monkeypatch, tmp_path):
    from backend.services.agent_tools import ToolResult
    from backend.services.varkvid import service
    monkeypatch.setattr(service, "_write_plan", lambda *a, **k: ToolResult(True, output={
        "title": "T", "shots": [{"template": "statement", "heading": "H", "narration": "N."}], "estimated_seconds": 5}))
    previous = {"banner": {"left": "Example", "right": "example.com"}, "say_as": {"Nguyen": "win"}, "shots": []}
    made = service._plan_then("k", None, {"brief": "b", "facts": "", "seconds": 30, "shapes": ["wide"]}, tmp_path,
                              review=True, notes="shorter", previous=previous)
    assert {k: made.metadata["plan"][k] for k in ("banner", "say_as")} == {k: previous[k] for k in ("banner", "say_as")}


def test_the_planner_call_goes_through_the_director_and_a_stock_subject_goes_back(monkeypatch):
    from backend.services import director_service
    from backend.services.varkvid import writer
    asked = []

    def ask(messages, schema, **kw):
        asked.append((messages, kw))
        where = "the old lighthouse" if len(asked) == 1 else "the harbor"
        shot = {"show": f"Meet at {where}", "say": f"Everyone meets at {where} at noon. Bring a friend and a warm coat."}
        return {"title": "t", "summary": "s", "mood": "calm", "open": shot, "close": {**shot, "say": "Come along. We will wait for you there."},
                "middle": [{"kind": "statement", "show": "Bring a friend", "say": "It is better with two. Ask someone you like."}]}, {"seconds": 1.0}

    monkeypatch.setattr(director_service, "ask", ask)
    plan = writer.write_plan("Our walking club meets at noon.", model="m", seconds=30)
    assert len(asked) == 2 and "lighthouse" in asked[1][0][-1]["content"] and asked[0][1]["model"] == "m"
    assert "lighthouse" not in str(plan["shots"]) and plan["planner"]["sent_back"] == ["lighthouse"]
    asked.clear()
    plan = writer.write_plan("Our walking club meets at the lighthouse at noon.", model="m", seconds=30)
    assert len(asked) == 1 and "lighthouse" in str(plan["shots"])


def test_varkvid_plans_on_the_directors_model(monkeypatch):
    from backend.services.varkvid import service
    monkeypatch.delenv("GUAARDVARK_VARKVID_MODEL", raising=False)
    monkeypatch.setattr("backend.services.plan_mode.active_chat_model", lambda: "the chat model")
    monkeypatch.setattr("backend.services.director_service.own_model", lambda: "gemma4:12b")
    assert service.planner_model() == "gemma4:12b"
    monkeypatch.setattr("backend.services.director_service.own_model", lambda: None)
    assert service.planner_model() == "the chat model"
