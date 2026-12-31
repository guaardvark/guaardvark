"""A take's cue track: how it is put together from the song under the take, and how it is kept."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed for the media files")


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda model: True)
    return root


def _wav(path, seconds):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
                    str(path)], check=True)
    return str(path)


@pytest.fixture()
def walk_take(takes, tmp_path):
    pictures = []
    for i in range(3):
        path = tmp_path / f"p{i}.png"
        Image.new("RGB", (64, 64), (30 * i, 90, 160)).save(path)
        pictures.append(str(path))
    take = long_shot.create(title="Walk", pictures=pictures)
    return long_shot.set_song(take["id"], _wav(tmp_path / "song.wav", 20), 2.0)


def _with_vocals(take):
    """Give the take a split vocal as the vocals step leaves one: a file and the sung spans."""
    stems = long_shot.project_dir(take["id"]) / "song" / "stems"
    stems.mkdir(parents=True, exist_ok=True)
    p = long_shot.load(take["id"])
    p["song"].update(vocals=_wav(stems / "vocals.wav", 20), sung=[[2.5, 5.0], [9.0, 12.0]])
    long_shot.save(p)


HEARD = {"model": "test", "words": [[2.6, 3.0, "count"], [3.0, 3.6, "every"], [3.6, 4.6, "stone"]]}
ALIGNED = {"frame_ms": 20, "lines": [{"span": [2.2, 5.3], "text": "count every stone", "greedy": "", "words": [
    ["count", 2.6, 2.9, 1.0], ["every", 3.0, 3.4, 1.0], ["stone", 3.6, 4.2, 1.0]], "letters": [
    [c, t, round(t + 0.02, 2), 1.0] for c, t in zip("counteverystone", [2.6, 2.66, 2.72, 2.8, 2.88, 3.0, 3.08, 3.16, 3.24, 3.32, 3.6, 3.7, 3.8, 4.0, 4.1])]}]}


@pytest.fixture()
def seams_replaced(monkeypatch):
    """Whisper, the aligner child and the plugin venv are replaced: these tests check how a take's cue
    track is put together and cached, not that those three work (Task 19 proves them)."""
    calls = {"transcribe": 0, "align": 0}
    from backend.services import audio_foundry_models, music_video_lyrics as mvl

    def transcribe(stem, spans):
        calls["transcribe"] += 1
        return HEARD

    def letter_times(stem, lines):
        calls["align"] += 1
        return ALIGNED

    monkeypatch.setattr(mvl, "transcribe", transcribe)
    monkeypatch.setattr(mvl, "letter_times", letter_times)
    monkeypatch.setattr(audio_foundry_models, "plugin_venv_python", lambda: None)
    return calls


def test_a_take_with_no_lyrics_uses_the_heard_words(walk_take, seams_replaced):
    _with_vocals(walk_take)
    cues = long_shot.song_cues(walk_take["id"])
    total = long_shot.load(walk_take["id"])["layout"]["total_frames"]
    assert cues["words"]["source"] == "heard" and cues["words"]["timing"] == "aligner" and cues["words"]["phonemes"] == "letters"
    assert cues["t0"] == 2.0 and cues["frames_total"] == total == len(cues["frames"])
    assert "MBP" not in cues["frames"] and {"REST", "BREATH"} <= set(cues["frames"])
    folder = long_shot.project_dir(walk_take["id"]) / "mouth"
    assert len(list(folder.glob("cues_*.json"))) == 1 and len(list(folder.glob("letters_*.json"))) == 1
    long_shot.song_cues(walk_take["id"])
    assert seams_replaced == {"transcribe": 1, "align": 1}


def test_lyrics_change_the_words_and_the_cache_key(walk_take, seams_replaced):
    _with_vocals(walk_take)
    long_shot.song_cues(walk_take["id"])
    long_shot.set_song(walk_take["id"], lyrics="Count every stone we find")
    cues = long_shot.song_cues(walk_take["id"])
    assert cues["words"]["source"] == "lyrics" and seams_replaced["transcribe"] == 2
    assert len(list((long_shot.project_dir(walk_take["id"]) / "mouth").glob("cues_*.json"))) == 2


def test_no_speech_model_gives_a_reason_not_a_crash(walk_take, seams_replaced, monkeypatch):
    from backend.services import music_video_lyrics as mvl
    monkeypatch.setattr(mvl, "transcribe", lambda stem, spans: None)
    _with_vocals(walk_take)
    got = long_shot.song_cues(walk_take["id"])
    assert got["cues"] is None and "No speech model is installed" in got["reason"]


def test_without_the_aligner_timing_is_loose(walk_take, seams_replaced, monkeypatch):
    from backend.services import music_video_lyrics as mvl
    monkeypatch.setattr(mvl, "letter_times", lambda stem, lines: None)
    _with_vocals(walk_take)
    cues = long_shot.song_cues(walk_take["id"])
    assert cues["words"]["timing"] == "loose" and cues["words"]["source"] == "heard" and len(cues["frames"]) == cues["frames_total"]


def test_a_take_without_a_split_vocal_says_so(walk_take, seams_replaced, takes, tmp_path):
    with pytest.raises(long_shot.LongShotError, match="vocal is not split"):
        long_shot.song_cues(walk_take["id"])
    assert seams_replaced == {"transcribe": 0, "align": 0}
    picture = tmp_path / "alone.png"
    Image.new("RGB", (64, 64), (9, 9, 9)).save(picture)
    with pytest.raises(long_shot.LongShotError, match="no song"):
        long_shot.song_cues(long_shot.create(title="Quiet", pictures=[str(picture), str(picture)])["id"])


def _finished(take, tmp_path, monkeypatch):
    """Give the take a finished video and keep the face reader from starting: the command is
    checked for what it reads from the take, not for the faces (the mouth report's tests cover those)."""
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "track_faces", lambda *a, **k: None)
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: "The face reader is not installed.")
    video = tmp_path / "final.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=16:duration=2",
                    "-pix_fmt", "yuv420p", str(video)], check=True)
    p = long_shot.load(take["id"])
    p.update(final_path=str(video), render={"seam_frames": [16]})
    long_shot.save(p)


def test_the_mouth_command_reads_the_take(walk_take, seams_replaced, tmp_path, monkeypatch, capsys):
    from backend.services import long_take_seams
    _finished(walk_take, tmp_path, monkeypatch)
    _with_vocals(walk_take)
    assert long_take_seams.main(["mouth", "--take", walk_take["id"]]) == 0
    printed = json.loads(capsys.readouterr().out)
    folder = long_shot.project_dir(walk_take["id"]) / "mouth"
    assert Path(printed["report"]) == (folder / "mouth_report.json").resolve()
    report = json.loads((folder / "mouth_report.json").read_text())
    assert report["take_id"] == walk_take["id"] and report["joins"] == [16] and report["frames_total"] == 32
    assert report["words"]["source"] == "heard" and report["frames"][0]["voice_rms"] is not None
    assert {"BREATH"} <= {row["cue"] for row in report["frames"]}
    assert "cues" not in {m["what"] for m in report["not_measured"]}


def test_the_mouth_command_reports_a_take_without_a_cue_track(walk_take, seams_replaced, tmp_path, monkeypatch, capsys):
    from backend.services import long_take_seams
    _finished(walk_take, tmp_path, monkeypatch)
    assert long_take_seams.main(["mouth", "--take", walk_take["id"]]) == 0
    printed = json.loads(capsys.readouterr().out)
    why = {m["what"]: m["reason"] for m in printed["not_measured"]}
    assert "vocal is not split" in why["cues"] and seams_replaced == {"transcribe": 0, "align": 0}
    assert long_take_seams.main(["mouth", "--take", "ls_000000000000"]) == 2
    assert long_take_seams.main(["mouth", "--result", str(tmp_path / "final.mp4")]) == 2


def test_cues_can_be_asked_for_a_video_of_another_length(walk_take, seams_replaced):
    _with_vocals(walk_take)
    cues = long_shot.song_cues(walk_take["id"], frames=33, fps=16.0)
    assert cues["frames_total"] == 33 == len(cues["frames"]) and cues["fps"] == 16.0
