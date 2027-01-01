"""Changing the song, cast, photos and LoRAs of a video that was already made:
what each change makes out of date, what is kept, and the way back."""
from __future__ import annotations

import pytest

try:
    from flask import Flask
    from backend.models import db, Document, MusicVideo, MusicVideoRevision, Subject
    from backend.api import music_video_api as api
    from backend.services import music_video_photos as photos
    from backend.services import music_video_service as svc
    from backend.tasks import music_video_tasks as mvt
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(api.bp)
    monkeypatch.setattr(photos, "photos_dir", lambda: tmp_path)
    monkeypatch.setattr(photos, "installed_engine", lambda preferred=None: "qwen")
    monkeypatch.setattr(photos, "describe",
                        lambda photo: {"person": "man", "pronoun": "He", "description": "in a coat"})
    monkeypatch.setattr("backend.services.lora_library_paths.library_lora_file",
                        lambda path, *a: None if path.startswith("/elsewhere") else path)
    monkeypatch.setattr(api, "_image_lora_problem", lambda settings, picks, cut=None: None)
    monkeypatch.setattr(api, "_store_video_choices",
                        lambda s, asked: s.update({"video_adapters": asked.get("video_adapters") or []}))
    monkeypatch.setattr(api, "default_keyframe_model", lambda: "zimage-turbo")
    monkeypatch.setattr(svc.MusicVideoService, "try_dispatch", lambda self, *a, **k: None)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _files(tmp_path, name, body=b"x"):
    path = tmp_path / name
    path.write_bytes(body)
    return str(path)


def _song(tmp_path, name):
    doc = Document(filename=name, path=_files(tmp_path, name))
    db.session.add(doc)
    db.session.commit()
    return doc


def _character(name, lora="/loras/a.safetensors"):
    who = Subject(name=name, kind="character", lora_path=lora)
    db.session.add(who)
    db.session.commit()
    return who


def _finished(tmp_path, clip_extra=None, **settings):
    """A finished video of four cuts, every one with a picture and a clip."""
    song = _song(tmp_path, "first.wav")
    mv = MusicVideo(
        name="x", style_prompt="grain", status="complete", current_stage="complete",
        song_document_id=song.id, song_path=song.path,
        cut_plan=[{"index": i, "start_s": i * 2.0, "end_s": i * 2.0 + 2, "energy": 0.5, "section_label": "a"}
                  for i in range(4)],
        settings_json={"keyframe_model": "moss-image", "i2v_model": "wan22-5b",
                       "song_analysis": {"duration_seconds": 8.0}, **settings})
    clips = []
    for i in range(4):
        clip = {"index": i, "start": i * 2.0, "end": i * 2.0 + 2, "status": "done", "prompt": f"shot {i}, grain",
                "storyboard_path": _files(tmp_path, f"storyboard_{i}.png"),
                "clip_path": _files(tmp_path, f"clip_{i}.mp4"), **((clip_extra or {}).get(i) or {})}
        clip["input_hash"] = svc.clip_input_hash(clip, mv.settings_json, mv.style_prompt)
        clips.append(clip)
    mv.clips = clips
    db.session.add(mv)
    db.session.commit()
    return mv


def _change(app, mv, status=200, **body):
    answer = app.test_client().post(f"/api/music-video/{mv.id}/details", json=body)
    assert answer.status_code == status, answer.get_json()
    db.session.refresh(mv)
    return answer.get_json()


def _to_render(mv):
    return [c["index"] for c in mv.clips if svc.clip_needs_render(c, mv.settings_json, mv.style_prompt)]


def _pictures(mv):
    return [c["index"] for c in mv.clips if c.get("storyboard_path")]


def test_a_preview_says_what_goes_and_changes_nothing(app, tmp_path):
    who = _character("Ranger")
    mv = _finished(tmp_path, {2: {"subject_ids": []}})
    before = svc.snapshot_of(mv)
    answer = _change(app, mv, subject_ids=[who.id], preview=True)
    assert answer["changes"] == ["cast"] and answer["rewrite_shots"] is True
    assert answer["effects"] == {"redraw": [0, 1, 3], "keep_pictures": [2], "rerender": [0, 1, 3],
                                 "keep_clips": [2], "cut_loras_dropped": []}
    assert svc.snapshot_of(mv) == before and MusicVideoRevision.query.count() == 0


def test_a_new_cast_redoes_only_the_cuts_that_show_it(app, tmp_path):
    who = _character("Ranger")
    mv = _finished(tmp_path, {2: {"subject_ids": []}})
    answer = _change(app, mv, subject_ids=[who.id])
    assert answer["changed"]["effects"]["rerender"] == [0, 1, 3]
    assert (mv.current_stage, mv.settings_json["keyframe_model"]) == ("awaiting_approval", "from-lora")
    # Cut 2 casts nobody of its own, so its picture and clip stay although the video's cast is in its digest.
    assert _pictures(mv) == [2] and _to_render(mv) == [0, 1, 3]
    assert answer["cuts_to_render"] == 3

    # Taking the cast off again goes back to a keyframe model that needs none.
    _change(app, mv, subject_ids=[])
    assert mv.settings_json["keyframe_model"] == "zimage-turbo"
    assert mv.settings_json["use_lora_consistency"] is False


def test_the_version_saved_first_brings_everything_back(app, tmp_path):
    who = _character("Ranger")
    mv = _finished(tmp_path)
    _change(app, mv, subject_ids=[who.id])
    rev = MusicVideoRevision.query.one()
    assert (rev.reason, rev.label) == ("edit", "Before changing the cast")
    assert app.test_client().post(f"/api/music-video/{mv.id}/revisions/{rev.id}/restore").status_code == 200
    db.session.refresh(mv)
    assert _pictures(mv) == [0, 1, 2, 3] and _to_render(mv) == []


def test_photos_replace_the_pictures_and_a_cast_under_them_changes_nothing(app, tmp_path):
    name = "a" * 32 + ".png"
    _files(tmp_path, name)
    who = _character("Ranger")
    mv = _finished(tmp_path)
    answer = _change(app, mv, source_photos=[name])
    assert answer["changed"]["changes"] == ["photos"] and answer["changed"]["rewrite_shots"] is True
    assert _pictures(mv) == [] and _to_render(mv) == [0, 1, 2, 3]
    assert (mv.settings_json["photo_person"], mv.settings_json["singer_pronoun"]) == ("man", "He")

    # Every picture comes from the photo, so the cast reaches none of them.
    answer = _change(app, mv, subject_ids=[who.id], preview=True)
    assert answer["effects"]["redraw"] == [] and answer["effects"]["rerender"] == []

    _change(app, mv, source_photos=[])
    assert not {"source_photos", "photo_person", "photo_description", "singer_pronoun"} & set(mv.settings_json)


def test_video_loras_keep_the_pictures(app, tmp_path):
    mv = _finished(tmp_path, {1: {"video_adapters": []}})
    _change(app, mv, video_adapters=[{"id": "film-look", "strength": 1.0}])
    assert _pictures(mv) == [0, 1, 2, 3]


def test_a_clip_from_before_digests_is_rendered_again(app, tmp_path):
    who = _character("Ranger")
    mv = _finished(tmp_path)
    mv.clips = [{k: v for k, v in c.items() if k != "input_hash"} for c in mv.clips]
    db.session.commit()
    _change(app, mv, subject_ids=[who.id])
    assert _to_render(mv) == [0, 1, 2, 3]


@pytest.mark.parametrize("stage, extra", [
    ("generating", {}), ("analyzing", {}), ("awaiting_approval", {"storyboard_generating": True}),
])
def test_no_change_while_the_video_works(app, tmp_path, stage, extra):
    import time
    mv = _finished(tmp_path, **extra, **({"storyboard_started_at": time.time()} if extra else {}))
    mv.current_stage = mv.status = stage
    db.session.commit()
    _change(app, mv, status=409, subject_ids=[])
    _change(app, mv, status=409, subject_ids=[], preview=True)
    assert MusicVideoRevision.query.count() == 0


def test_what_cannot_be_used_is_refused_before_anything_is_saved(app, tmp_path):
    mv = _finished(tmp_path)
    untrained = _character("Extra", lora=None)
    assert "no trained LoRA" in _change(app, mv, status=400, subject_ids=[untrained.id])["error"]
    stray = _character("Stray", lora="/elsewhere/b.safetensors")
    assert "b.safetensors" in _change(app, mv, status=400, subject_ids=[stray.id])["error"]
    _change(app, mv, status=400, source_photos=["b" * 32 + ".png"])
    _change(app, mv, status=400, song_document_id=999)
    assert mv.current_stage == "complete" and MusicVideoRevision.query.count() == 0


def _read_song(monkeypatch, mv, beats, seconds):
    """Run the analyzer on what a plugin answer for this song would say."""
    class Answer:
        status_code = 200

        def json(self):
            return {"beat_times": beats, "duration_seconds": seconds, "tempo_bpm": 120,
                    "sections": [{"label": "a", "start": 0.0, "end": seconds, "energy": 0.5}]}
    monkeypatch.setattr(mvt.requests, "post", lambda *a, **k: Answer())
    monkeypatch.setattr(mvt, "_raise_plugin_refusal", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.stills_defaults.model_family", lambda *a, **k: "zimage", raising=False)
    mvt.run_analyzer(mv.id)
    db.session.refresh(mv)


def test_a_new_mix_of_the_same_song_keeps_what_was_made(app, tmp_path, monkeypatch):
    mv = _finished(tmp_path, {1: {"seed": 7, "locked": True}})
    remix = _song(tmp_path, "remix.wav")
    monkeypatch.setattr(api, "probe_duration", lambda path: 8.0)
    answer = _change(app, mv, song_document_id=remix.id)
    assert answer["changed"]["song"] == {"seconds": 8.0, "old_seconds": 8.0, "same_length": True, "keep_shots": True}
    assert (mv.current_stage, mv.cut_plan, mv.song_path) == ("analyzing", None, remix.path)
    assert "song_analysis" not in mv.settings_json

    _read_song(monkeypatch, mv, [i * 0.5 for i in range(17)], 8.0)
    assert mv.current_stage == "awaiting_approval"
    assert [c["prompt"] for c in mv.clips] == [f"shot {i}, grain" for i in range(4)]
    assert _pictures(mv) == [0, 1, 2, 3] and _to_render(mv) == []
    assert (mv.clips[1]["seed"], mv.clips[1]["locked"]) == (7, True)
    assert not {"previous_clips", "pending_template"} & set(mv.settings_json)


def test_another_song_is_planned_anew_and_the_first_can_come_back(app, tmp_path, monkeypatch):
    mv = _finished(tmp_path, director_enabled=False, lyrics="old words", director_treatment="an old story")
    first = (mv.song_document_id, mv.song_path)
    # Saved before versions named their song.
    old = MusicVideoRevision(music_video_id=mv.id, reason="manual", snapshot={
        k: v for k, v in svc.snapshot_of(mv).items() if not k.startswith("song_")})
    db.session.add(old)
    db.session.commit()
    other = _song(tmp_path, "other.wav")
    monkeypatch.setattr(api, "probe_duration", lambda path: 20.0)
    answer = _change(app, mv, song_document_id=other.id)
    assert answer["changed"]["song"]["keep_shots"] is False
    assert not {"lyrics", "director_treatment"} & set(mv.settings_json)
    _read_song(monkeypatch, mv, [i * 0.5 for i in range(41)], 20.0)
    assert mv.cut_plan[-1]["end_s"] == pytest.approx(20.0)
    assert _pictures(mv) == []

    for rev in MusicVideoRevision.query.filter(MusicVideoRevision.reason.in_(("edit", "manual"))).all():
        assert app.test_client().post(f"/api/music-video/{mv.id}/revisions/{rev.id}/restore").status_code == 200
        db.session.refresh(mv)
        assert (mv.song_document_id, mv.song_path) == first
        assert _pictures(mv) == [0, 1, 2, 3] and _to_render(mv) == []


def test_a_cut_that_sings_follows_the_new_voice():
    settings = {"i2v_model": "m", "performance_enabled": True, "vocal_stem": {"song_signature": [1, 1]}}
    old = {"index": 0, "start": 0.0, "end": 2.0, "prompt": "sings", "kind": "performance", "status": "done",
           "clip_path": "/c.mp4", "storyboard_path": "/s.png"}
    old["input_hash"] = svc.clip_input_hash(old, settings)
    new = {"index": 0, "start": 0.0, "end": 2.0, "prompt": "sings", "kind": "performance", "status": "pending",
           "clip_path": None}
    settings["vocal_stem"] = {"song_signature": [2, 2]}
    kept = {**old, "status": "done"}
    out = svc.carry_over_clips([new], [kept])
    assert out[0]["storyboard_path"] == "/s.png"
    assert svc.clip_needs_render(out[0], settings, exists=lambda p: True)


def test_the_stem_of_the_song_before_is_not_written_over(tmp_path, monkeypatch):
    from backend.services import music_video_performance as perf
    monkeypatch.setattr(perf, "stem_dir", lambda mv_id: tmp_path / "stems")
    made = []

    def separate(song, out_dir):
        from pathlib import Path
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "vocals.wav").write_bytes(b"v")
        made.append(out_dir)
        return {"vocals_path": str(Path(out_dir) / "vocals.wav")}

    first = perf.ensure_vocal_stem(1, _files(tmp_path, "a.wav"), {}, separate)
    second = perf.ensure_vocal_stem(1, _files(tmp_path, "b.wav", b"longer"), {}, separate)
    assert first["path"] != second["path"] and len(set(made)) == 2
