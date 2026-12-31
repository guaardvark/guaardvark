"""The mouth report on synthetic takes. Where a test hands in a track, it stands in for the face
worker's output; no test here claims the face reader itself works (Task 11 proves that)."""
import json
import shutil

import cv2
import numpy as np
import pytest

from backend.services import lip_sync_score, long_take_seams as lts, mouth_pass as mp
from backend.tests import mouth_fixtures as fx

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg writes the test clips")

REASON = "The lip-sync check reads faces with the face pack, which is not installed. Install it from Manage Video Models."
THRESHOLDS = {"seam_step_mean": 2.0, "seam_step_p95": 4.5, "id_closed_min": 0.90, "id_frame_min": 0.70,
              "detail_ratio": [0.8, 1.25], "boil_ratio": [0.75, 1.5], "pump_ratio_max": 1.4,
              "lip_chroma_gain_max": 3.0, "skin_dE_max": 2.0, "provisional": True}


def _tint(frame, dL=4.0, da=6.0):
    lab = cv2.cvtColor(frame.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    lab[..., 0] += dL
    lab[..., 1] += da
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2BGR) * 255, 0, 255).astype(np.uint8)


@pytest.fixture(scope="module")
def crops(tmp_path_factory):
    folder = tmp_path_factory.mktemp("crops")
    frames = fx.walk(24, 480, 480)
    return {"source": fx.write(frames, folder / "source.mp4"), "copy": fx.write(frames, folder / "copy.mp4"),
            "tinted": fx.write([_tint(f) for f in frames], folder / "tinted.mp4"),
            "short": fx.write(frames[:20], folder / "short.mp4")}


@pytest.fixture()
def no_faces(monkeypatch):
    monkeypatch.setattr(lip_sync_score, "track_faces", lambda *a, **k: None)
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: REASON)


def test_without_a_face_reader_the_report_still_measures_the_patch(crops, no_faces, tmp_path):
    hard = (mp.paste_mask() > 0.5).astype(np.float32)
    report = lts.mouth_report(crops["tinted"], crops["source"], str(tmp_path), crops=True, film_px=160, mask=hard)
    assert report["schema"] == "mouth_pass_report/1" and report["thresholds"] == THRESHOLDS
    assert report["frames_total"] == 24 and report["film_box_px"] == 160 and report["pass_px"] == 480
    assert report["clip"]["seam_step"]["mean"] > 2.0 and "seam" in report["clip"]["verdict"]
    assert report["clip"]["skin_dE"]["mean"] > 2.0 and report["clip"]["detail_ratio"] is not None
    missing = {m["what"]: m["reason"] for m in report["not_measured"]}
    assert {"opening", "lip_color", "inner_mouth", "identity"} <= set(missing) and missing["opening"] == REASON
    assert all(f["opening"] is None and f["id_cos"] is None for f in report["frames"])
    assert (tmp_path / "strip_01.png").is_file() and report["sheets"] == ["strip_01.png"]
    assert json.loads((tmp_path / "mouth_report.json").read_text())["clip"] == report["clip"]


def test_a_clean_copy_fails_no_line(crops, no_faces, tmp_path):
    report = lts.mouth_report(crops["copy"], crops["source"], str(tmp_path), crops=True, film_px=160)
    assert report["clip"]["verdict"] == [] and report["clip"]["seam_step"]["mean"] < 1.0
    assert 0.9 < report["clip"]["detail_ratio"] < 1.1 and 0.75 < report["clip"]["boil_ratio"] < 1.5
    assert all(f["flags"] == [] for f in report["frames"])


def test_no_voice_and_no_cues_still_reports_and_draws(crops, no_faces, tmp_path):
    report = lts.mouth_report(crops["copy"], crops["source"], str(tmp_path), crops=True, film_px=160)
    assert all(f["cue"] is None and f["word"] is None and f["voice_rms"] is None for f in report["frames"])
    assert report["words"] == {"source": None, "timing": None, "phonemes": None, "low_score_words": []}
    assert report["sheets"]


def test_result_and_source_of_different_length_are_refused(crops, no_faces, tmp_path):
    with pytest.raises(lts.SeamError):
        lts.mouth_report(crops["short"], crops["source"], str(tmp_path), crops=True, film_px=160)
    with pytest.raises(lts.SeamError):
        lts.mouth_report(crops["copy"], crops["source"], str(tmp_path), crops=True)


def _take(tmp_path, width, height, fps, n, missing=()):
    frames = fx.walk(n, width, height)
    centers = [(width / 2 + 0.5 * i, height / 2) for i in range(n)]
    track = fx.track(centers, 95, width, height, fps=fps, missing=missing, box_h=128.6)
    refaced = {"schema": "face_reface/1",
               "frames": [None if r is None else {"marks": r["marks"], "id_cos": 0.99 if i % 5 == 0 else None}
                          for i, r in enumerate(track["frames"])]}
    source = fx.write(frames, tmp_path / "take.mp4", fps=fps)
    result = fx.write(frames, tmp_path / "after.mp4", fps=fps)
    return result, source, track, refaced


def test_frames_without_a_face_are_marked_not_dropped(tmp_path):
    result, source, track, refaced = _take(tmp_path, 832, 480, 16, 30, missing=range(5, 10))
    report = lts.mouth_report(result, source, str(tmp_path / "out"), track=track, refaced=refaced, read_faces=False, joins=[15])
    assert len(report["frames"]) == 30
    for i in range(5, 10):
        assert report["frames"][i]["opening"] is None and "noface" in report["frames"][i]["flags"]
        assert report["frames"][i]["seam_step"] is not None
    assert report["frames"][12]["opening"] is not None and report["clip"]["id_closed"] == pytest.approx(0.99)
    assert report["clip"]["per_join"][0]["join"] == 15 and len(report["clip"]["pace"]) == 2


def test_a_take_with_no_face_in_most_frames_is_not_judged(tmp_path):
    result, source, track, refaced = _take(tmp_path, 832, 480, 16, 30, missing=range(4, 28))
    report = lts.mouth_report(result, source, str(tmp_path / "out"), track=track, refaced=refaced, read_faces=False)
    reasons = {m["what"]: m["reason"] for m in report["not_measured"]}
    assert "no face in most frames" in reasons["opening"] and report["clip"]["id_closed"] is None


def test_another_rate_and_size(tmp_path):
    result, source, track, refaced = _take(tmp_path, 480, 832, 24, 30)
    report = lts.mouth_report(result, source, str(tmp_path / "out"), track=track, refaced=refaced, read_faces=False)
    assert report["fps"] == 24.0 and report["frames"][24]["t"] == 1.0
    assert report["film_box_px"] == 160 and report["pass_px"] == 480 and report["frames_total"] == 30


def test_the_mouth_command_writes_the_report_and_sheets(crops, no_faces, tmp_path, capsys):
    code = lts.main(["mouth", "--result", crops["copy"], "--source", crops["source"], "--crops", "--film-px", "160",
                     "--out", str(tmp_path / "m")])
    printed = json.loads(capsys.readouterr().out)
    assert code == 0 and printed["report"].endswith("mouth_report.json") and printed["clip"]["verdict"] == []
    assert (tmp_path / "m" / "mouth_report.json").is_file() and (tmp_path / "m" / "strip_01.png").is_file()


def test_the_mouth_command_says_why_it_refused(crops, no_faces, tmp_path, capsys):
    code = lts.main(["mouth", "--result", crops["short"], "--source", crops["source"], "--crops", "--film-px", "160",
                     "--out", str(tmp_path / "m")])
    assert code == 2 and "frames" in capsys.readouterr().err


def test_a_clip_no_hard_line_could_be_read_on_is_not_judged(crops, no_faces, tmp_path):
    """Whole frames with no face reader: there is no box to measure at, so an empty verdict is not a pass."""
    result, source, _track, _refaced = _take(tmp_path, 832, 480, 16, 12)
    report = lts.mouth_report(result, source, str(tmp_path / "out"))
    assert report["clip"]["verdict"] == [] and report["clip"]["judged"] is False
    assert report["clip"]["seam_step"]["mean"] is None and report["clip"]["pace"]
    clean = lts.mouth_report(crops["copy"], crops["source"], str(tmp_path / "crops"), crops=True, film_px=160)
    assert clean["clip"]["verdict"] == [] and clean["clip"]["judged"] is True


def test_a_failed_identity_read_of_the_flagged_frames_is_reported(tmp_path, monkeypatch):
    """The face worker is replaced: its first reading of the result succeeds and its second, the
    identity of the frames another meter flagged, fails as a timeout or a crash would."""
    _result, source, track, refaced = _take(tmp_path, 832, 480, 16, 15)
    tinted = fx.write([_tint(f) for f in fx.walk(15, 832, 480)], tmp_path / "tinted.mp4", fps=16)
    asked = []

    def reface(source, result, track_path, out_path, *, identity_frames=(), **options):
        asked.append(list(identity_frames))
        return None if identity_frames else refaced

    monkeypatch.setattr(lip_sync_score, "track_faces", lambda *a, **k: track)
    monkeypatch.setattr(lip_sync_score, "reface", reface)
    report = lts.mouth_report(tinted, source, str(tmp_path / "out"))
    flagged = [f["frame"] for f in report["frames"] if f["flags"] and f["frame"] % 5]
    assert flagged and asked == [[], flagged]
    reasons = {m["what"]: m["reason"] for m in report["not_measured"]}
    assert "could not be read" in reasons["identity_flagged"] and str(len(flagged)) in reasons["identity_flagged"]
    assert all(report["frames"][i]["id_cos"] is None for i in flagged) and report["clip"]["judged"] is True


def test_the_crops_form_reads_the_face_on_the_pasted_picture(crops, tmp_path, monkeypatch):
    """The face worker is replaced, to see which video it is handed: the patch pasted over the
    source through the mask, not the patch as it came."""
    track = fx.track([(240, 240)] * 24, 200, 480, 480)
    hard = (mp.paste_mask() > 0.5).astype(np.float32)
    handed = []

    def reface(source, result, track_path, out_path, **options):
        handed.append((result, list(lts._frames(result))))
        return None

    monkeypatch.setattr(lip_sync_score, "track_faces", lambda *a, **k: track)
    monkeypatch.setattr(lip_sync_score, "reface", reface)
    out = tmp_path / "out"
    lts.mouth_report(crops["tinted"], crops["source"], str(out), crops=True, film_px=160, mask=hard)
    (path, seen), = handed
    assert path == str(out / "composite.mp4") and len(seen) == 24
    inside = hard > 0.5
    for shown, patch, source in zip(seen, lts._frames(crops["tinted"]), lts._frames(crops["source"])):
        assert np.array_equal(shown[~inside], source[~inside]) and np.array_equal(shown[inside], patch[inside])
        assert not np.array_equal(patch[~inside], source[~inside])


CUE_CODES = ["REST"] * 6 + ["MBP"] * 2 + ["AH"] * 6 + ["REST"] * 6


def _sung(tmp_path, openings):
    """A take whose result reads the given opening on each frame; the re-read marks stand in for the face worker."""
    n = len(CUE_CODES)
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * n, 95, 832, 480, box_h=128.6)
    refaced = {"schema": "face_reface/1",
               "frames": [{"marks": fx.marks(416, 240, 95, opening=o).tolist(), "id_cos": 0.99 if i % 5 == 0 else None}
                          for i, o in enumerate(openings)]}
    cues = {"schema": "mouth_cues/1", "fps": 16.0, "t0": 0.0, "t1": n / 16, "frames_total": n, "frames": CUE_CODES,
            "open": [1.0] * n, "narrow": [False] * n, "cues": [],
            "words": {"source": "lyrics", "timing": "aligner", "phonemes": "letters", "low_score_words": []}}
    return video, track, refaced, cues


def test_the_report_carries_the_shape_checks_and_flags_a_closure_left_open(tmp_path):
    openings = [0.0] * 6 + [0.08] * 2 + [0.10] * 6 + [0.0] * 6
    video, track, refaced, cues = _sung(tmp_path, openings)
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, refaced=refaced, read_faces=False, cues=cues)
    checks = report["clip"]["shape_checks"]
    assert checks["closure_hit"] == 0.0 and checks["open_vowel_hit"] == 1.0 and "flags" not in checks
    assert "shut" in report["frames"][6]["flags"] and "shut" in report["frames"][7]["flags"]
    assert "shut" not in report["frames"][8]["flags"] and "seam" not in report["clip"]["verdict"]
    assert "shut" not in report["clip"]["verdict"]


def test_without_cues_the_shape_checks_are_listed_as_not_measured(tmp_path):
    video, track, refaced, _ = _sung(tmp_path, [0.0] * len(CUE_CODES))
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, refaced=refaced, read_faces=False)
    assert report["clip"]["shape_checks"] is None
    assert {"what": "shape_checks", "reason": "No cue track was given."} in report["not_measured"]


def test_whole_frames_are_measured_with_the_mask_on_each_frames_own_mouth(tmp_path, monkeypatch):
    n = 20
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(400, 200)] * 10 + [(400, 220)] * 10, 95, 832, 480, box_h=128.6)
    plan = mp.crop_plan(track, anchor="mouth")
    asked, real = [], mp.paste_mask

    def spy(pass_px=mp.PASS_PX, center=None):
        asked.append(None if center is None else tuple(round(float(v)) for v in center))
        return real(pass_px, center)

    monkeypatch.setattr(mp, "paste_mask", spy)
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, read_faces=False, plan=plan,
                              engine={"paint": "test", "finish": None})
    wanted = {tuple(round(float(v)) for v in c) for c in plan["mask_centers"]}
    assert wanted <= set(asked) and len(wanted) > 1
    assert report["mask"]["follows"] == "mouth" and report["engine"] == {"paint": "test", "finish": None}
    assert report["film_box_px"] == 160 and report["clip"]["seam_step"]["mean"] < 1.0


def _weights(path, frames):
    """A lossless gray video of paste weights (0 to 1, at the pass's size), one per frame."""
    writer = lts._Writer(str(path), 480, 480, 16, lossless=True)
    for weight in frames:
        writer.write(np.repeat((np.asarray(weight, np.float32) * 255).astype(np.uint8)[..., None], 3, axis=2))
    writer.close("the test mask")
    return str(path)


def _blob(radius=60, sigma=12.0, center=(240, 318)):
    blob = np.zeros((480, 480), np.float32)
    cv2.circle(blob, center, radius, 1.0, -1)
    return cv2.GaussianBlur(blob, (0, 0), sigma)


def test_a_pass_is_measured_through_the_mask_it_pasted_with(tmp_path):
    n = 12
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * n, 95, 832, 480, box_h=128.6)
    blob = np.zeros((480, 480), np.float32)
    cv2.circle(blob, (240, 318), 60, 1.0, -1)
    blob = cv2.GaussianBlur(blob, (0, 0), 12)
    gray = [np.repeat((blob * 255).astype(np.uint8)[..., None], 3, axis=2)] * n
    gray[0] = np.zeros((480, 480, 3), np.uint8)                       # the first frame was left as shot
    writer = lts._Writer(str(tmp_path / "alpha.mp4"), 480, 480, 16, lossless=True)
    for g in gray:
        writer.write(g)
    writer.close("the test mask")
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, read_faces=False, alpha=str(tmp_path / "alpha.mp4"))
    assert report["mask"] == {"kind": "alpha"} and report["frames"][0]["seam_step"] is not None
    with pytest.raises(lts.SeamError):
        lts.mouth_report(video, video, str(tmp_path / "o2"), track=track, read_faces=False, alpha=video)


def test_pasted_weights_of_another_length_or_given_with_crops_are_refused(tmp_path):
    n = 12
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * n, 95, 832, 480, box_h=128.6)
    for count, said in ((9, "end at frame 9"), (15, "run past the take's 12 frames")):
        weights = _weights(tmp_path / f"alpha{count}.mp4", [_blob()] * count)
        with pytest.raises(lts.SeamError, match=said):
            lts.mouth_report(video, video, str(tmp_path / f"o{count}"), track=track, read_faces=False, alpha=weights)
    with pytest.raises(lts.SeamError, match="with crops, give the mask"):
        lts.mouth_report(video, video, str(tmp_path / "oc"), crops=True, film_px=160, read_faces=False,
                         alpha=_weights(tmp_path / "alpha.mp4", [_blob()] * n))


def test_a_frame_pasted_too_faintly_to_have_an_edge_in_the_film_is_read_as_left_as_shot(tmp_path):
    n = 12
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * n, 95, 832, 480, box_h=128.6)
    dome = _blob(20, 7.0)
    dome *= 0.503 / dome.max()                                        # a fade's first frame: a few pixels past half weight
    spot = np.zeros((480, 480), np.float32)
    spot[318:320, 240:242] = 1.0
    for faint in (dome, spot):
        written = (faint * 255).astype(np.uint8).astype(np.float32) / 255.0
        assert (written > 0.5).any() and not (lts._shrunk(written, 160) > 0.5).any()
    frames = [_blob()] * n
    frames[0], frames[1], frames[6], frames[7] = dome, spot, dome, spot
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, read_faces=False,
                              alpha=_weights(tmp_path / "alpha.mp4", frames))
    assert report["mask"] == {"kind": "alpha"} and len(report["frames"]) == n
    assert all(row["seam_step"] is not None for row in report["frames"])


def test_a_mouth_too_far_off_its_crop_for_the_mask_is_read_at_the_ellipses_spot_and_listed(tmp_path):
    n = 12
    video = fx.write(fx.walk(n, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * n, 95, 832, 480, box_h=128.6)
    plan = mp.crop_plan(track, anchor="mouth")
    plan["mask_centers"] = [list(c) for c in plan["mask_centers"]]
    for i in (4, 5, 6):
        plan["mask_centers"][i] = [240.0, 700.0]                      # below the crop: no half-weight line on it
    report = lts.mouth_report(video, video, str(tmp_path / "out"), track=track, read_faces=False, plan=plan)
    assert report["mask"]["follows"] == "mouth" and all(row["seam_step"] is not None for row in report["frames"])
    listed = [m for m in report["not_measured"] if m["what"] == "mask_on_mouth"]
    assert len(listed) == 1 and listed[0]["reason"].startswith("3 frames")
    clean = lts.mouth_report(video, video, str(tmp_path / "o2"), track=track, read_faces=False)
    assert not [m for m in clean["not_measured"] if m["what"] == "mask_on_mouth"]


def _identities(refaced, by_frame):
    for i, row in enumerate(refaced["frames"]):
        row["id_cos"] = by_frame(i)
    return refaced


def test_identity_is_judged_where_the_mouth_should_be_closed(tmp_path):
    # What a painted take the eye accepts reads: 0.98 with the mouth closed, about 0.6 with it open.
    openings = [0.0] * 8 + [0.12] * 6 + [0.0] * 6
    video, track, refaced, cues = _sung(tmp_path, openings)
    sings = _identities(refaced, lambda i: 0.60 if CUE_CODES[i] == "AH" else 0.98)
    report = lts.mouth_report(video, video, str(tmp_path / "a"), track=track, refaced=sings, read_faces=False, cues=cues)
    clip = report["clip"]
    assert clip["id_min"] == pytest.approx(0.98) and clip["id_min_frames"] == 14
    assert clip["id_open_min"] == pytest.approx(0.60) and clip["id_open_frames"] == 6
    assert "id_frame" not in clip["verdict"] and clip["judged"] is True
    assert not any("id" in row["flags"] for row in report["frames"])
    # Another face on a frame at rest, and on a lip closure, is still refused and flagged there.
    for bad in (2, 7):
        other = _identities(refaced, lambda i: 0.55 if i == bad else 0.60 if CUE_CODES[i] == "AH" else 0.98)
        report = lts.mouth_report(video, video, str(tmp_path / f"b{bad}"), track=track, refaced=other, read_faces=False, cues=cues)
        assert "id_frame" in report["clip"]["verdict"] and report["clip"]["id_min"] == pytest.approx(0.55)
        assert [row["frame"] for row in report["frames"] if "id" in row["flags"]] == [bad]
    assert lts.MOUTH_THRESHOLDS["id_frame_min"] == 0.70 and lts.ID_CLOSED_CUES == ("REST", "MBP")


def test_without_a_cue_track_identity_is_judged_where_the_result_reads_closed(tmp_path):
    openings = [0.0] * 8 + [0.12] * 6 + [0.0] * 6
    video, track, refaced, _ = _sung(tmp_path, openings)
    sings = _identities(refaced, lambda i: 0.60 if openings[i] else 0.98)
    report = lts.mouth_report(video, video, str(tmp_path / "a"), track=track, refaced=sings, read_faces=False)
    clip = report["clip"]
    assert clip["id_min"] == pytest.approx(0.98) and clip["id_open_min"] == pytest.approx(0.60) and "id_frame" not in clip["verdict"]
    assert not any("id" in row["flags"] for row in report["frames"])
    other = _identities(refaced, lambda i: 0.55 if i == 3 else 0.60 if openings[i] else 0.98)
    report = lts.mouth_report(video, video, str(tmp_path / "b"), track=track, refaced=other, read_faces=False)
    assert "id_frame" in report["clip"]["verdict"] and "id" in report["frames"][3]["flags"]
    # No frame compared: neither minimum is read, and nothing is judged on identity.
    none = _identities(refaced, lambda i: None)
    clip = lts.mouth_report(video, video, str(tmp_path / "c"), track=track, refaced=none, read_faces=False)["clip"]
    assert clip["id_min"] is None and clip["id_open_min"] is None and clip["id_min_frames"] == 0 and "id_frame" not in clip["verdict"]
