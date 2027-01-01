"""Project templates: saving a Music Video, Long Take or Film Crew project as a
file, reading one back, and what a file may never carry. No model, worker or
plugin is reached."""
import copy
import json

import pytest

try:
    from flask import Flask
    from backend.models import db, Document, MusicVideo, Production
    from backend.api.music_video_api import bp as music_video_bp
    from backend.api.production_api import bp as production_bp
    from backend.api import long_shot_api
    from backend.services import long_shot as shot, long_take_timeline as timeline
    from backend.services import music_video_service as mvs
    from backend.services import video_project_registry as reg
    from backend.services.music_video_service import MusicVideoService
    from backend.services.production_service import ProductionService
    import backend.tasks.music_video_tasks as mvt
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)

HOST, USER = "zzhostbox", "zzaccount"
HOME = f"/home/{USER}"


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    for bp in (music_video_bp, production_bp, long_shot_api.bp):
        app.register_blueprint(bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _this_machine(monkeypatch):
    """A machine with known names, one video model and one keyframe model."""
    monkeypatch.setattr(reg, "_machine_names", lambda: [HOST, USER])
    monkeypatch.setattr(MusicVideoService, "dispatch_agent", lambda self, mv_id, agent: None)
    monkeypatch.setattr(ProductionService, "dispatch_agent", lambda self, prod_id, agent: None)
    monkeypatch.setattr(
        "backend.services.video_model_registry.resolve_active_video_model",
        lambda role, explicit=None, surface=None, **kw:
            (None, f"{explicit} is not installed.") if explicit == "not-here" else (explicit or "wan22-5b", None),
    )
    rows = [{"id": "flux-schnell", "name": "FLUX schnell", "installed": True, "install": {"kind": "image", "body": {}}},
            {"id": "z-image", "name": "Z-Image", "installed": False, "install": {"kind": "image", "body": {}}}]
    monkeypatch.setattr("backend.api.music_video_api.keyframe_model_rows", lambda: rows)
    monkeypatch.setattr("backend.services.music_video_service.keyframe_model_rows", lambda: rows)
    monkeypatch.setattr("backend.api.music_video_api._assembly_blocked", lambda then: None)
    monkeypatch.setattr("backend.services.plugin_bridge.job_plugin_blocker", lambda plugin_id: None)
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda context, stage, **kw: None)


def _song(tmp_path):
    f = tmp_path / "song.wav"
    f.write_bytes(b"RIFF")
    doc = Document(filename="song.wav", path=str(f), type="wav", size=4)
    db.session.add(doc)
    db.session.commit()
    return doc


def _private_settings():
    return {
        "i2v_model": "wan22-5b", "keyframe_model": "flux-schnell", "max_stretch": 2.5, "planning_mode": "narrative",
        "user_treatment": f"A walk home. Notes in {HOME}/notes/treatment.txt and on {USER}@{HOST}.",
        "subject_ids": [7, 9], "use_lora_consistency": True,
        "loras": ["hero_v2.safetensors"], "lora_paths": [f"{HOME}/models/loras/hero_v2.safetensors"],
        "image_loras": [{"id": "film-grain"}], "video_adapters": [{"id": "wan-motion"}],
        "flux_unet": "flux1-dev.safetensors", "source_photos": ["me.png"],
        "vocal_stem": f"{HOME}/data/stems/vocals.wav", "project_document_ids": [11, 12],
        "director_model": "qwen3:35b", "api_key": "sk-abcdefghijklmnopqrstuvwx",
        "song_analysis": {"duration_seconds": 12.0, "tempo_bpm": 120.0},
        "continuity": {"subjects": [{"look": "a tall courier", "wardrobe": "yellow raincoat"}],
                       "locations": [{"look": "a tram stop at night", "time_of_day": "night"}], "palette": "sodium orange"},
    }


def _finished_video(tmp_path, settings=None):
    doc = _song(tmp_path)
    svc = MusicVideoService(db.session)
    mv = svc.create(name="Night Tram", song_document_id=doc.id, song_path=doc.path,
                    style_prompt=f"rain on glass, 35mm (ref {HOME}/refs/look.png)", project_id=None,
                    settings={"i2v_model": "wan22-5b"}, check_keyframe_model=False)
    if settings is not None:
        # Written as a finished video holds them; create() would refuse a LoRA outside the library.
        mv.settings_json = settings
    mv.cut_plan = [
        {"index": 0, "start_s": 0.0, "end_s": 4.0, "energy": 0.2, "section_label": "intro"},
        {"index": 1, "start_s": 4.0, "end_s": 8.0, "energy": 0.8, "section_label": "chorus"},
        {"index": 2, "start_s": 8.0, "end_s": 12.0, "energy": 0.6, "section_label": "chorus"},
    ]
    mv.clips = [
        {"index": 0, "start": 0.0, "end": 4.0, "prompt": "the courier waits at the stop", "status": "done",
         "clip_path": f"{HOME}/data/outputs/mv/clip_000.mp4", "storyboard_path": f"{HOME}/data/outputs/mv/sb_000.png",
         "subject": ["S1"], "location": "L1", "locked": True},
        {"index": 1, "start": 4.0, "end": 8.0, "prompt": "she sings under the shelter light", "status": "pending",
         "kind": "performance", "subject_ids": [7]},
        {"index": 2, "start": 8.0, "end": 12.0, "prompt": "the tram doors close on the rain", "status": "pending"},
    ]
    mv.current_stage = mv.status = "awaiting_approval"
    db.session.commit()
    return mv, doc


# --- the file: what it holds and what it never holds --------------------------

def test_music_video_template_holds_the_cuts_and_no_private_data(client, app, tmp_path):
    mv, _ = _finished_video(tmp_path, _private_settings())
    resp = client.get(f"/api/music-video/{mv.id}/template")
    assert resp.status_code == 200
    assert resp.headers["Content-Disposition"] == 'attachment; filename="night-tram.gvtemplate.json"'
    t = resp.get_json()
    assert (t["format"], t["format_version"], t["kind"]) == (reg.TEMPLATE_FORMAT, 1, "music_video")
    assert t["name"] == "Night Tram"
    assert [(c["start_s"], c["end_s"], c["section_label"], c["sings"], c["locked"]) for c in t["cuts"]] == [
        (0.0, 4.0, "intro", False, True), (4.0, 8.0, "chorus", True, False), (8.0, 12.0, "chorus", False, False)]
    assert t["cuts"][0]["prompt"] == "the courier waits at the stop"
    assert t["settings"]["max_stretch"] == 2.5 and t["settings"]["i2v_model"] == "wan22-5b"
    assert t["continuity"]["subjects"][0]["wardrobe"] == "yellow raincoat"
    assert t["song"]["duration_s"] == 12.0

    text = resp.get_data(as_text=True)
    for private in (HOME, USER, HOST, "/home/", ".safetensors", "sk-abcdef", "subject_ids", "lora", "document_id",
                    "source_photos", "vocal_stem", "flux_unet", "video_adapters", "director_model", "clip_path",
                    "storyboard_path", "api_key"):
        assert private not in text, private
    assert reg.template_private_data(t) == []
    # The words around a removed path stay.
    assert t["style_prompt"].startswith("rain on glass, 35mm")
    assert "A walk home." in t["settings"]["user_treatment"]


def test_private_data_check_names_what_it_finds():
    dirty = {"format": reg.TEMPLATE_FORMAT, "kind": "music_video", "settings": {"subject_ids": [1], "note": "C:\\Users\\me\\x"},
             "cuts": [{"prompt": f"see {HOME}/a/b.png"}, {"prompt": f"ask {USER}@{HOST}"}, {"prompt": "http://10.0.0.5:5000/x"},
                      {"prompt": "weights hero.safetensors"}, {"prompt": f"{HOST}.local"}]}
    found = reg.template_private_data(dirty)
    assert len(found) >= 6
    assert any("subject_ids" in line for line in found)


def test_a_file_that_would_still_carry_private_data_is_not_saved(monkeypatch):
    fields = {"name": "x", "style_prompt": f"look in {HOME}/refs/a.png", "settings": {}, "cuts": []}
    assert HOME not in json.dumps(reg.build_template("music_video", fields))
    monkeypatch.setattr(reg, "_scrub", lambda value: value)
    with pytest.raises(ValueError, match="private data: style_prompt: a file path"):
        reg.build_template("music_video", fields)


@pytest.mark.parametrize("private", [
    f"../../home/{USER}/refs/a.png", f"~{USER}/notes/a.txt", f"/My Files/{USER}/shots/a.png", "$HOME/data/x.png",
    f"\\\\{HOST}\\share\\{USER}\\a.png", "//nas01/share/a.png", f"{HOST}.example.com", "192.168.1.20:8188",
    "sk_live_abcdefghijklmnop1234", "github_pat_ABCDEFGHIJKLMNOPQRSTUV12", "AIzaSyA-abcdefghijklmnopqrstu",
    "eyJhbGciOiJI.eyJzdWIiOiIx.SflKxwRJSMeKKF2QT4", "api_key=abc123", "<lora:hero_v2:0.8>",
    "C:\\Users\\Dana Smith\\Videos\\a.png", "hero_v2.safetensors",
    f"outputs/{USER}/long_shots/ls_0123456789ab/keyframe_00.png", "plates/harbor_night.png", f"\\home\\{USER}\\plates\\a.png",
    f"{HOST}/Share/plates", f"{HOST}:/srv/plates/a.png", "D:/renders/final.mp4", "someone@example.com",
    "www.example.com/private/plates", "[fe80::1ff:fe23:4567:890a]:5000", "lora:hero_v2:0.8", "ls_0123456789ab",
    "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
])
def test_private_forms_in_free_text_are_taken_out(private):
    t = reg.build_template("film", {"name": "N", "frame": "16:9", "video_model": "",
                                    "script_text": f"INT. ROOM. She waits.\nNote: {private}\nShe leaves."})
    assert t["script_text"].startswith("INT. ROOM. She waits.") and t["script_text"].endswith("She leaves.")
    assert private not in t["script_text"] and USER not in t["script_text"] and "Smith" not in t["script_text"]
    assert HOST not in t["script_text"]
    assert reg.template_private_data(t) == []


def test_ordinary_words_and_file_names_in_a_script_are_kept():
    script = ("INT. LAB. firmware.bin on the desk, black/white/grey, f/2.8, he and/or she, shot at 1/50 s, v2.1 look. "
              f"Timecode 01:02:03:04, clock 10:10:10, a {USER}/llama pair, outputs of the factory, data on a screen, "
              "left/right/left, notes.txt, deadbeef.")
    assert reg.build_template("film", {"name": "N", "frame": "16:9", "video_model": "",
                                       "script_text": script})["script_text"] == script


def test_a_template_emptied_by_cleaning_is_not_saved():
    with pytest.raises(ValueError, match="could not be saved: it is missing script_text"):
        reg.build_template("film", {"name": "N", "frame": "16:9", "video_model": "",
                                    "script_text": "/home/someone/scripts/tram.txt"})


def test_a_prompt_may_use_the_account_name_as_a_plain_word(monkeypatch):
    monkeypatch.setattr(reg, "_machine_names", lambda: ["alpaca"])
    t = reg.build_template("film", {"name": "Herd", "frame": "16:9", "video_model": "",
                                    "script_text": "EXT. FIELD. An alpaca looks up."})
    assert t["script_text"] == "EXT. FIELD. An alpaca looks up."


# --- reading a file: what is refused, in plain words --------------------------

def _good(kind="music_video"):
    base = {"format": reg.TEMPLATE_FORMAT, "format_version": 1, "kind": kind, "name": "T"}
    if kind == "music_video":
        return {**base, "style_prompt": "neon rain", "settings": {}, "cuts": [
            {"start_s": 0.0, "end_s": 4.0, "section_label": "intro", "prompt": "a", "sings": False, "locked": False}]}
    if kind == "long_take":
        return {**base, "brief": "a walk through a market", "style": "dusk", "duration_s": 10.0, "settings": {},
                "plan": {"move": "follow", "camera": "handheld", "look": "dusk", "keyframes": ["a", "b"],
                         "motion_notes": ["walks", "stops"]}}
    return {**base, "frame": "16:9", "video_model": "", "script_text": "INT. ROOM. Hi."}


@pytest.mark.parametrize("change, says", [
    (lambda t: t.update(format="something-else"), "not a Guaardvark project template"),
    (lambda t: t.update(kind="hologram"), "is for 'hologram', which this Guaardvark does not know"),
    (lambda t: t.update(format_version=2), "saved by a newer Guaardvark (template format 2; this install reads up to 1)"),
    (lambda t: t.pop("format_version"), "does not say which template format"),
    (lambda t: t.pop("cuts"), "it is missing cuts"),
    (lambda t: t.update(style_prompt="  "), "it is missing style_prompt"),
    (lambda t: t.update(settings=[]), "settings should be a group of fields"),
    (lambda t: t["cuts"][0].pop("prompt"), "it is missing cuts[0].prompt"),
    (lambda t: t["cuts"][0].update(sings="yes"), "cuts[0].sings should be true or false"),
])
def test_a_bad_file_is_refused_with_what_is_wrong(change, says):
    t = _good()
    change(t)
    template, problem = reg.check_template(t, expect="music_video")
    assert template is None and says in problem


def test_settings_and_cut_values_of_the_wrong_kind_are_refused_before_create(client, app, tmp_path):
    doc = _song(tmp_path)
    for change, says in ((lambda t: t["settings"].update(max_stretch="x"), "settings.max_stretch should be a number above zero"),
                         (lambda t: t["settings"].update(fps="abc"), "settings.fps should be a number above zero"),
                         (lambda t: t["settings"].update(director_enabled="yes"), "settings.director_enabled should be true or false"),
                         (lambda t: t["cuts"][0].update(energy="high"), "cuts[0].energy should be a number")):
        t = _good()
        change(t)
        for resp in (client.post("/api/music-video/template/check", json=t),
                     client.post("/api/music-video", json={"song_document_id": doc.id, "template": t})):
            assert resp.status_code == 400 and says in resp.get_json()["error"], resp.get_json()
    assert MusicVideo.query.count() == 0


def test_a_file_that_is_not_an_object_or_of_another_kind_is_refused():
    assert reg.check_template(["x"])[1] == "This file is not a Guaardvark project template."
    problem = reg.check_template(_good("long_take"), expect="music_video")[1]
    assert problem.startswith("This is a Long Take template.") and "Music Video projects" in problem
    t = _good("long_take")
    t["plan"].pop("camera")
    assert "it is missing plan.camera" in reg.check_template(t)[1]


def test_a_read_file_keeps_only_known_fields_and_drops_private_keys():
    t = _good()
    t.update(extra="x", settings={"max_stretch": 2.0, "subject_ids": [3], "lora_paths": ["/a/b/c.safetensors"]})
    template, problem = reg.check_template(t)
    assert problem is None and "extra" not in template
    assert template["settings"] == {"max_stretch": 2.0}


def test_nothing_is_created_from_a_bad_file(client, app, tmp_path):
    doc = _song(tmp_path)
    bad = _good()
    bad["format_version"] = 9
    resp = client.post("/api/music-video", json={"song_document_id": doc.id, "template": bad})
    assert resp.status_code == 400 and "newer Guaardvark" in resp.get_json()["error"]
    assert MusicVideo.query.count() == 0
    resp = client.post("/api/long-shot", json={"template": bad})
    assert resp.status_code == 400 and "newer Guaardvark" in resp.get_json()["error"]


# --- Music Video: load, and lay the cuts over a song --------------------------

def test_check_reports_a_model_that_is_not_installed_and_what_is_used(client):
    t = _good()
    t["settings"] = {"i2v_model": "not-here", "i2v_steps": 30, "keyframe_model": "z-image", "max_stretch": 3.0,
                     "director_model": "some-llm", "subject_ids": [4]}
    resp = client.post("/api/music-video/template/check", json=t)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["cuts"] == 1
    assert data["template"]["settings"] == {"i2v_model": "wan22-5b", "keyframe_model": "flux-schnell", "max_stretch": 3.0}
    assert len(data["notices"]) == 2
    assert "not-here, is not one this Guaardvark has" in data["notices"][0] and "will be used instead" in data["notices"][0]
    assert "Z-Image, is not installed here. FLUX schnell will draw the keyframes instead." in data["notices"][1]
    bad = client.post("/api/music-video/template/check", json={"format": "x"})
    assert bad.status_code == 400 and bad.get_json()["error"] == "This file is not a Guaardvark project template."


def test_create_from_a_template_parks_its_cuts_until_the_song_is_read(client, app, tmp_path):
    mv, doc = _finished_video(tmp_path, _private_settings())
    template = client.get(f"/api/music-video/{mv.id}/template").get_json()
    resp = client.post("/api/music-video", json={"song_document_id": doc.id, "template": template})
    assert resp.status_code == 201, resp.get_json()
    made = db.session.get(MusicVideo, resp.get_json()["id"])
    assert made.name == "Night Tram" and made.style_prompt.startswith("rain on glass")
    assert made.current_stage == "analyzing"
    s = made.settings_json
    assert s["max_stretch"] == 2.5 and "subject_ids" not in s and "loras" not in s
    assert [c["prompt"] for c in s[mvs.PENDING_TEMPLATE_KEY]["cuts"]] == [c["prompt"] for c in template["cuts"]]
    # What the form sends wins over the template.
    again = client.post("/api/music-video", json={"song_document_id": doc.id, "template": template, "name": "Mine",
                                                  "settings": {"max_stretch": 1.5}})
    assert again.get_json()["name"] == "Mine"
    assert db.session.get(MusicVideo, again.get_json()["id"]).settings_json["max_stretch"] == 1.5


def test_the_templates_own_song_keeps_its_timing_one_to_one():
    cuts = [{"start_s": 0.0, "end_s": 4.0, "section_label": "intro", "prompt": "a", "energy": 0.2},
            {"start_s": 4.0, "end_s": 12.2, "section_label": "chorus", "prompt": "b"}]
    beats = [1.0, 2.0, 3.0, 4.05, 5.0]
    plan = mvs.template_plan(cuts, 12.0, beats)
    assert [(c["index"], c["start_s"], c["end_s"], c["section_label"]) for c in plan] == [
        (0, 0.0, 4.0, "intro"), (1, 4.0, 12.0, "chorus")]
    assert mvs.template_is_one_to_one(plan, cuts)
    assert [t["prompt"] for t in mvs.map_template_cuts(plan, cuts)] == ["a", "b"]
    assert mvs.template_plan(cuts, 30.0, beats) is None
    assert mvs.template_plan([cuts[0], {**cuts[1], "start_s": 6.0}], 12.0, beats) is None


def test_another_song_of_the_same_length_keeps_its_own_cuts():
    cuts = [{"start_s": 0.0, "end_s": 4.0, "section_label": "intro", "prompt": "a"},
            {"start_s": 4.0, "end_s": 12.0, "section_label": "chorus", "prompt": "b"}]
    assert mvs.template_plan(cuts, 12.0, [0.7, 1.4, 2.1, 2.8, 3.5, 4.2, 4.9]) is None
    assert mvs.template_plan(cuts, 12.0, []) is None


def test_another_song_takes_prompts_by_section_then_order():
    cuts = [{"start_s": 0, "end_s": 4, "section_label": "intro", "prompt": "i1", "sings": False},
            {"start_s": 4, "end_s": 8, "section_label": "chorus", "prompt": "c1", "sings": False},
            {"start_s": 8, "end_s": 12, "section_label": "chorus", "prompt": "c2-sung", "sings": True},
            {"start_s": 12, "end_s": 16, "section_label": "chorus", "prompt": "c3", "sings": False}]
    plan = [{"index": i, "start_s": i * 3.0, "end_s": i * 3.0 + 3, "section_label": label, **extra}
            for i, (label, extra) in enumerate([
                ("intro", {}), ("intro", {}), ("chorus", {}), ("chorus", {"kind": "performance"}),
                ("chorus", {}), ("chorus", {}), ("chorus", {}), ("bridge", {}), ("bridge", {})])]
    got = [t["prompt"] for t in mvs.map_template_cuts(plan, cuts)]
    assert got == ["i1", "i1", "c1", "c2-sung", "c1", "c3", "c3", "i1", "c1"]
    assert mvs.map_template_cuts(plan, []) == [None] * len(plan)


def test_the_analyzer_lays_the_template_over_a_new_song_without_the_director(client, app, tmp_path, monkeypatch):
    mv, doc = _finished_video(tmp_path)
    mv.clips = [dict(c, clip_path=None, storyboard_path=None) for c in mv.clips]
    template = client.get(f"/api/music-video/{mv.id}/template").get_json()
    made_id = client.post("/api/music-video", json={"song_document_id": doc.id, "template": template}).get_json()["id"]

    structure = {"tempo_bpm": 120.0, "duration_seconds": 20.0, "beat_times": [float(i) for i in range(1, 20)],
                 "sections": [{"label": "intro", "start": 0.0, "end": 8.0, "mean_energy": 0.2},
                              {"label": "chorus", "start": 8.0, "end": 20.0, "mean_energy": 0.9}]}

    class _Resp:
        status_code, text = 200, ""

        def json(self):
            return structure

    monkeypatch.setattr(mvt.requests, "post", lambda *a, **k: _Resp(), raising=False)
    import backend.services.director_service as director_service

    def no_director(*a, **k):
        raise AssertionError("the Director was asked although the template has the prompts")

    monkeypatch.setattr(director_service, "plan", no_director)
    mvt.run_analyzer(made_id)
    made = db.session.get(MusicVideo, made_id)
    assert made.status != "failed_analyzing", made.error_blob
    assert made.current_stage == "awaiting_approval"
    assert mvs.PENDING_TEMPLATE_KEY not in made.settings_json
    by_label = {}
    for cut, clip in zip(made.cut_plan, made.clips):
        by_label.setdefault(cut["section_label"], []).append(clip)
    intro = [c["prompt"] for c in by_label["intro"]]
    assert intro and all(p.startswith("the courier waits at the stop") for p in intro)
    # A locked template cut locks one cut, and no two cuts are given the same words.
    assert [bool(c.get("locked")) for c in made.clips] == [True] + [False] * (len(made.clips) - 1)
    assert len({c["prompt"] for c in made.clips}) == len(made.clips)
    # No cut of the new song sings, so its chorus takes the chorus prompt that is not sung.
    chorus = [c["prompt"] for c in by_label["chorus"]]
    assert len(chorus) > 1 and all(p.startswith("the tram doors close on the rain") for p in chorus)
    assert made.cut_plan[-1]["end_s"] == 20.0


def test_a_section_without_its_number_takes_from_the_numbered_ones():
    cuts = [{"section_label": label, "prompt": prompt} for label, prompt in (
        ("intro", "i"), ("verse 1", "v1a"), ("verse 1", "v1b"), ("chorus 1", "c1"), ("verse 2", "v2"), ("chorus 2", "c2"))]
    plan = [{"index": i, "start_s": float(i), "end_s": i + 1.0, "section_label": label}
            for i, label in enumerate(("verse", "verse", "verse", "chorus", "chorus 3", "bridge"))]
    got = [t["prompt"] for t in mvs.map_template_cuts(plan, cuts)]
    assert got[:3] == ["v1a", "v1b", "v2"] and got[3] in ("c1", "c2") and got[4] in ("c1", "c2")
    assert got[5] in ("i", "v1a", "v1b", "c1", "v2", "c2")


def test_a_repeated_template_prompt_keeps_its_shot_when_it_shares_words_with_the_look():
    from backend.services.music_video_director import _ensure_distinct_and_energy_aware
    style = "night in a harbor city, magenta and teal neon, cinematic 35mm film look"
    shot_text = "Close-up of a red roadster at the curb, night in a harbor city, magenta and teal neon, cinematic 35mm film look, crisp"
    plan = [{"index": i, "start_s": i * 2.0, "end_s": i * 2.0 + 2.0, "energy": 0.2, "section_label": "verse"} for i in range(3)]
    out = _ensure_distinct_and_energy_aware([shot_text] * 3, plan, style, keep_text=True)
    assert len(set(out)) == 3 and all(p.startswith("Close-up of a red roadster at the curb") for p in out)
    # Without it the guard treats the repeat as an echo of the style and writes a cue in its place.
    assert not all(p.startswith("Close-up") for p in _ensure_distinct_and_energy_aware([shot_text] * 3, plan, style))


def test_a_look_changed_on_the_form_replaces_the_templates_own():
    prompts = ["a courier waits, grey rain, film grain", "a tram passes", "grey rain, film grain"]
    assert mvs.template_prompts_in_style(prompts, "grey rain, film grain", "red dusk, anamorphic") == [
        "a courier waits, red dusk, anamorphic", "a tram passes", "red dusk, anamorphic"]
    assert mvs.template_prompts_in_style(prompts, "grey rain, film grain", "grey rain, film grain") == prompts
    assert mvs.template_prompts_in_style(prompts, None, "red dusk") == prompts


def test_the_analyzer_gives_template_prompts_the_look_typed_on_the_form(client, app, tmp_path, monkeypatch):
    mv, doc = _finished_video(tmp_path)
    mv.style_prompt = "grey rain, film grain"
    mv.clips = [dict(c, prompt=f"{c['prompt']}, grey rain, film grain", locked=False) for c in mv.clips]
    db.session.commit()
    template = client.get(f"/api/music-video/{mv.id}/template").get_json()
    structure = {"tempo_bpm": 120.0, "duration_seconds": 20.0, "beat_times": [float(i) for i in range(1, 20)],
                 "sections": [{"label": "intro", "start": 0.0, "end": 8.0, "mean_energy": 0.2},
                              {"label": "chorus", "start": 8.0, "end": 20.0, "mean_energy": 0.9}]}

    class _Resp:
        status_code, text = 200, ""

        def json(self):
            return structure

    monkeypatch.setattr(mvt.requests, "post", lambda *a, **k: _Resp(), raising=False)
    made_id = client.post("/api/music-video", json={"song_document_id": doc.id, "template": template,
                                                    "style_prompt": "red dusk, anamorphic"}).get_json()["id"]
    mvt.run_analyzer(made_id)
    made = db.session.get(MusicVideo, made_id)
    assert made.current_stage == "awaiting_approval", made.error_blob
    prompts = [c["prompt"] for c in made.clips]
    assert prompts and all(p.endswith("red dusk, anamorphic") and "grey rain" not in p for p in prompts)
    assert all(p.startswith(("the courier waits", "she sings", "the tram doors")) for p in prompts)


def test_a_template_whose_cuts_cannot_be_timed_still_gives_a_video(client, app, tmp_path, monkeypatch):
    doc = _song(tmp_path)
    svc = MusicVideoService(db.session)
    mv = svc.create(name="X", song_document_id=doc.id, song_path=doc.path, style_prompt="neon rain", project_id=None,
                    settings={"director_enabled": False, mvs.PENDING_TEMPLATE_KEY: {"cuts": [
                        {"start_s": "soon", "end_s": 10.0, "section_label": "a", "prompt": "p"}]}},
                    check_keyframe_model=False)
    svc.advance_if_predecessor(mv.id, expected_predecessor="draft")
    structure = {"tempo_bpm": 120.0, "duration_seconds": 10.0, "beat_times": [float(i) for i in range(1, 10)],
                 "sections": [{"label": "a", "start": 0.0, "end": 10.0, "mean_energy": 0.5}]}

    class _Resp:
        status_code, text = 200, ""

        def json(self):
            return structure

    monkeypatch.setattr(mvt.requests, "post", lambda *a, **k: _Resp(), raising=False)
    mvt.run_analyzer(mv.id)
    db.session.refresh(mv)
    assert mv.current_stage == "awaiting_approval", mv.error_blob
    assert mv.clips and mvs.PENDING_TEMPLATE_KEY not in mv.settings_json


# --- Long Take ------------------------------------------------------------------

@pytest.fixture
def takes(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path / "takes")
    monkeypatch.setattr(shot, "installed_picture_models", lambda: [{"id": "moss-image", "label": "MOSS-Image"}])
    monkeypatch.setattr(shot, "_edit_installed", lambda: False)
    monkeypatch.setattr(shot, "_editor_installed", lambda editor: False)
    monkeypatch.setattr("backend.services.video_model_registry.is_plan_installed", lambda model: model == shot.SEGMENT_MODEL)
    return tmp_path


def _planned_take(tmp_path):
    p = shot.create("a walk through a night market", 10, settings={"seed": 42})
    assert shot.is_clips(p)
    pic = shot.project_dir(p["id"]) / "keyframes" / "k0.png"
    pic.write_bytes(b"png")
    p.update(status="planned", title="Night Market", plan={
        "title": "Night Market", "move": "follow", "camera": "handheld, shoulder height", "look": "sodium lamps, drizzle",
        "who": "the woman in the green coat",
        "keyframes": [
            {"id": "a", "index": 0, "t": 0.0, "frame": "she steps under the awning", "source": "file", "path": str(pic), "status": "done", "error": None},
            {"id": "b", "index": 1, "t": 5.0, "frame": "", "source": "carry", "path": None, "status": "pending", "error": None}],
        "segments": [shot._clip_row(0, "she walks past the noodle stall"), shot._clip_row(1, "she turns to the camera")],
        "notes": [], "motion": "", "motion_whole": False})
    p["settings"]["subject_ids"] = [5]
    return shot.save(p)


def test_long_take_round_trip(client, takes):
    source = _planned_take(takes)
    resp = client.get(f"/api/long-shot/{source['id']}/template")
    assert resp.status_code == 200
    t = resp.get_json()
    assert t["kind"] == "long_take" and t["name"] == "Night Market" and t["brief"] == "a walk through a night market"
    assert t["plan"] == {"move": "follow", "camera": "handheld, shoulder height", "look": "sodium lamps, drizzle",
                         "keyframes": ["she steps under the awning", ""], "carried": [1],
                         "motion_notes": ["she walks past the noodle stall", "she turns to the camera"],
                         "who": "the woman in the green coat"}
    text = resp.get_data(as_text=True)
    for private in (str(takes), "subject_ids", '"seed"', "k0.png", source["id"]):
        assert private not in text, private
    assert reg.template_private_data(t) == []

    checked = client.post("/api/long-shot/template/check", json=t)
    assert checked.status_code == 200 and checked.get_json()["notices"] == [] and checked.get_json()["pictures"] == 2
    made = client.post("/api/long-shot", json={"template": t})
    assert made.status_code == 201, made.get_json()
    new = shot.load(made.get_json()["id"])
    assert new["id"] != source["id"] and new["status"] == "planned" and new["title"] == "Night Market"
    plan = new["plan"]
    assert (plan["move"], plan["camera"], plan["look"], plan["who"]) == (
        "follow", "handheld, shoulder height", "sodium lamps, drizzle", "the woman in the green coat")
    assert [(k["frame"], k["source"], k["status"], k["path"]) for k in plan["keyframes"]] == [
        ("she steps under the awning", "render", "pending", None), ("", "carry", "pending", None)]
    assert [s["motion"] for s in plan["segments"]] == ["she walks past the noodle stall", "she turns to the camera"]
    assert new["settings"]["subject_ids"] == [] and new["settings"]["seed"] != 42
    assert new["layout"]["keyframes"] == 2 and not new.get("final_path")


def test_long_take_check_reports_models_that_are_not_installed(client, takes):
    t = _good("long_take")
    t["settings"] = {"segment_model": "some-other-video-model", "width": 640, "keyframe_model": "not-a-picture-model",
                     "picture_editor": "qwen-image-edit", "tone_sigma": 8, "subject_ids": [1]}
    data = client.post("/api/long-shot/template/check", json=t).get_json()
    assert data["template"]["settings"] == {"tone_sigma": 8}
    assert len(data["notices"]) == 3
    assert "some-other-video-model, is not one this Guaardvark has" in data["notices"][0]
    assert "install some-other-video-model" not in data["notices"][0]
    assert "not-a-picture-model, is not installed here. MOSS-Image will draw the pictures instead." in data["notices"][1]
    assert "picture editor" in data["notices"][2]


def test_pictures_the_maker_brought_in_are_drawn_from_their_clip_notes(client, takes):
    t = _good("long_take")
    t["plan"].update(keyframes=["", "a doorway at dusk"], motion_notes=["she crosses the square", "she stops"])
    data = client.post("/api/long-shot/template/check", json=t).get_json()
    assert len(data["notices"]) == 1 and data["notices"][0].startswith("1 of the template's 2 pictures have no description")
    made = client.post("/api/long-shot", json={"template": t})
    assert made.status_code == 201, made.get_json()
    plan = shot.load(made.get_json()["id"])["plan"]
    assert [k["frame"] for k in plan["keyframes"]] == ["she crosses the square", "a doorway at dusk"]
    assert [s["motion"] for s in plan["segments"]] == ["she crosses the square", "she stops"]


def test_a_single_pass_template_too_long_for_this_model_is_made_clip_by_clip(client, takes):
    t = _good("long_take")
    count = int(shot.max_duration_s() / shot.layout_for_segments(1)["segment_s"]) + 3
    t["settings"] = {"engine": "single_pass"}
    t["plan"].update(keyframes=[f"picture {i}" for i in range(count)], motion_notes=[f"move {i}" for i in range(count)])
    data = client.post("/api/long-shot/template/check", json=t).get_json()
    assert data["template"]["settings"]["engine"] == "clips"
    assert any("made clip by clip instead" in n for n in data["notices"])
    made = client.post("/api/long-shot", json={"template": t})
    assert made.status_code == 201, made.get_json()
    assert len(shot.load(made.get_json()["id"])["plan"]["keyframes"]) == count


def test_long_take_settings_of_the_wrong_kind_are_refused_in_a_sentence(client, takes):
    t = _good("long_take")
    t["settings"] = {"lip_sync_max_tries": "many", "nest_zoom": "wide"}
    resp = client.post("/api/long-shot", json={"template": t})
    assert resp.status_code == 400 and resp.get_json()["error"]


@pytest.mark.parametrize("settings, says", [
    ({"nest_zoom": "wide"}, "settings.nest_zoom should be a number"),
    ({"width": "wide", "post_rife": "yes"}, "settings.post_rife should be true or false; settings.width should be a number"),
    ({"nest_anchor": "middle"}, "settings.nest_anchor should be a list of numbers"),
    ({"nest_zoom": 99}, "the zoom per keyframe runs from"),
    ({"keyframe_chain": "sideways"}, "keyframe_chain is one of"),
    ({"pin_strength": 7}, "pin_strength runs from"),
])
def test_long_take_settings_are_checked_when_the_file_is_loaded(client, takes, settings, says):
    t = _good("long_take")
    t["settings"] = settings
    resp = client.post("/api/long-shot/template/check", json=t)
    assert resp.status_code == 400
    assert resp.get_json()["error"].startswith("This Long Take template cannot be used: ") and says in resp.get_json()["error"]
    made = client.post("/api/long-shot", json={"template": t})
    assert made.status_code == 400 and says in made.get_json()["error"]
    assert shot.list_projects() == []


def test_a_take_with_no_text_is_not_saved_as_a_template(client, takes):
    pic = takes / "p.png"
    pic.write_bytes(b"png")
    p = shot.create(pictures=[str(pic)])
    resp = client.get(f"/api/long-shot/{p['id']}/template")
    assert resp.status_code == 409 and resp.get_json()["error"].startswith("This take has no text to save yet.")
    assert client.get("/api/long-shot/ls_missing/template").status_code == 404


def test_a_long_take_template_without_picture_words_is_planned_from_its_brief(client, takes, monkeypatch):
    t = _good("long_take")
    t["plan"].update(keyframes=["a", ""], motion_notes=["walks", ""])
    data = client.post("/api/long-shot/template/check", json=t).get_json()
    assert data["notices"] == ["The template does not describe every picture, so the take will be planned from its brief."]
    started = []
    monkeypatch.setattr(shot, "start_stage", lambda pid, stage, task, *args: started.append((stage, task)) or "task-1")
    made = client.post("/api/long-shot", json={"template": t})
    assert made.status_code == 202 and started == [("plan", "long_shot.plan")]
    assert shot.load(made.get_json()["id"])["brief"] == "a walk through a market"


# --- Film Crew ------------------------------------------------------------------

def test_film_crew_round_trip(client, app):
    made = client.post("/api/production", json={
        "name": "Last Tram", "script_text": f"INT. DEPOT - NIGHT. [[Courier]] waits. (draft at {HOME}/scripts/tram.txt)",
        "settings": {"aspect_ratio": "9:16", "video_model": "wan22-5b"}})
    assert made.status_code == 201, made.get_json()
    p = db.session.get(Production, made.get_json()["id"])
    p.settings_json = {**(p.settings_json or {}), "image_loras": [{"id": "grain"}], "subject_ids": [2]}
    db.session.commit()
    resp = client.get(f"/api/production/{p.id}/template")
    assert resp.status_code == 200
    t = resp.get_json()
    assert {k: t[k] for k in ("kind", "name", "frame", "video_model")} == {
        "kind": "film", "name": "Last Tram", "frame": "9:16", "video_model": "wan22-5b"}
    assert t["script_text"].startswith("INT. DEPOT - NIGHT. [[Courier]] waits.")
    assert HOME not in resp.get_data(as_text=True) and reg.template_private_data(t) == []
    assert set(t) == {"format", "format_version", "kind", "app_version", "name", "frame", "video_model", "script_text"}

    checked = client.post("/api/production/template/check", json=t).get_json()
    assert checked["notices"] == [] and checked["template"]["script_text"] == t["script_text"]
    missing = copy.deepcopy(t)
    missing.update(video_model="not-here", frame="4:3")
    data = client.post("/api/production/template/check", json=missing).get_json()
    assert data["template"]["video_model"] == "" and data["template"]["frame"] == "16:9"
    assert len(data["notices"]) == 2 and "4:3" in data["notices"][0]
    assert "not-here, is not one this Guaardvark has" in data["notices"][1] and "will be used instead" in data["notices"][1]
    wrong = client.post("/api/production/template/check", json=_good("music_video"))
    assert wrong.status_code == 400 and wrong.get_json()["error"].startswith("This is a Music Video template.")


def test_every_kind_writes_a_file_its_own_reader_accepts(client, app, tmp_path, takes):
    mv, _ = _finished_video(tmp_path)
    take = _planned_take(takes)
    made = client.post("/api/production", json={"name": "P", "script_text": "INT. ROOM. Hi."}).get_json()
    for url, kind in ((f"/api/music-video/{mv.id}/template", "music_video"),
                      (f"/api/long-shot/{take['id']}/template", "long_take"),
                      (f"/api/production/{made['id']}/template", "film")):
        saved = json.loads(client.get(url).get_data(as_text=True))
        template, problem = reg.check_template(saved, expect=kind)
        assert problem is None, (kind, problem)
        assert template["kind"] == kind
