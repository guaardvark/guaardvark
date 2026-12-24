"""Face reading for clips, run in ComfyUI's Python: three jobs, chosen by the job's "job" key.

InsightFace is installed where ComfyUI runs, so lip_sync_score.py runs this
file as a subprocess with that interpreter, as likeness_score.py does. It
imports nothing from the backend, and nothing heavy until a job runs. One job
is read from stdin as JSON and one JSON line is printed.

Score (no "job" key): mouth opening per frame and the voice's loudness per
frame, read at 832x480.
stdin:  {"root": <folder holding models/antelopev2>, "clip": <video>,
         "voice": <audio>, "voice_seek_s": <where clip frame 0 is in the audio>,
         "fps": 16, "pad_frames": <voice frames to read before and after the clip>}
stdout: {"fps", "openings": [<lip gap / face width, or null when no face>, ...],
         "voice": [<RMS, or null outside the audio>, ...], "pad_frames"}
``voice[pad_frames + i]`` is the loudness while clip frame ``i`` shows. The
mouth opening is the gap between the inner-lip midpoints (2d106 landmarks 60
and 62) over the face's width, the largest face in the frame.

Track ("job": "track"): one face followed through the clip at the clip's own
size and frame rate, read a frame at a time.
stdin:  {"job": "track", "root", "video", "out": <file to write>,
         "pad": <pixels of repeated border added before detection, default 0>}
out:    {"schema": "face_track/1", "width", "height", "fps", "pad",
         "frames": [{"box": [x0, y0, x1, y1], "kps": [[x, y] x 5],
                     "marks": [[x, y] x 106], "det", "faces": <faces found>}
                    or null when no face, ...]}
stdout: {"frames", "face_frames", "out"}
Coordinates are pixels of the clip itself, whatever the pad. The first frame
with a face takes the widest one; after that the face nearest the last kept
one is followed, so a second, larger face does not take the track over.

Reface ("job": "reface"): a changed copy of a clip read where the track found
the face in the original, so both are measured over the same box.
stdin:  {"job": "reface", "root", "source": <the clip the track was read from>,
         "result": <the changed clip, same size>, "track": <a track file>,
         "out", "pad": 0, "marks": true, "identity_every": 5,
         "identity_frames": [<frame numbers to compare as well>]}
out:    {"schema": "face_reface/1",
         "frames": [{"marks": [[x, y] x 106] or null,
                     "id_cos": <cosine of the two clips' face embeddings on this frame> or null}
                    or null where the track has no face, ...]}
stdout: {"frames", "identity_frames", "out"}
Identity is compared on every ``identity_every``-th frame and on
``identity_frames``; ``identity_every`` 0 compares none and loads no
recognition model.
"""

import json
import os
import subprocess
import sys

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

WIDTH, HEIGHT = 832, 480
SAMPLE_RATE = 16000


def _voice(path, seek_s, fps, frames, pad):
    import numpy as np
    start = seek_s - pad / fps
    lead = max(0.0, -start)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.4f}", "-t", f"{(frames + 2 * pad) / fps:.4f}",
           "-i", path, "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]
    pcm = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.int16).astype(float)
    hop = SAMPLE_RATE // fps
    skip = int(round(lead * fps))
    out = []
    for i in range(frames + 2 * pad):
        j = i - skip
        piece = pcm[j * hop:(j + 1) * hop] if j >= 0 else pcm[:0]
        out.append(float(np.sqrt(np.mean(piece ** 2))) if len(piece) == hop else None)
    return out


def _score(job):
    import numpy as np
    from insightface.app import FaceAnalysis

    fps, pad = int(job.get("fps") or 16), int(job.get("pad_frames") or 0)
    app = FaceAnalysis(name="antelopev2", root=job["root"], providers=["CPUExecutionProvider"],
                       allowed_modules=["detection", "landmark_2d_106"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", job["clip"], "-vf", f"fps={fps},scale={WIDTH}:{HEIGHT}",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    openings = []
    for frame in np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3):
        faces = app.get(frame)
        if not faces:
            openings.append(None)
            continue
        marks = max(faces, key=lambda f: f.bbox[2] - f.bbox[0]).landmark_2d_106
        width = float(marks[0:33, 0].max() - marks[0:33, 0].min())
        openings.append(round(float(np.linalg.norm(marks[60] - marks[62])) / width, 4) if width > 0 else None)
    voice = _voice(job["voice"], float(job.get("voice_seek_s") or 0.0), fps, len(openings), pad)
    json.dump({"fps": fps, "openings": openings, "voice": voice, "pad_frames": pad}, sys.stdout)


JOBS = ("track", "reface")


def job_kind(job):
    """Which job this is: "score" when none is named, else the named one."""
    if "job" not in job:
        return "score"
    if job["job"] not in JOBS:
        raise ValueError(f"unknown job {job['job']!r}")
    return job["job"]


def pick_face(boxes, previous):
    """Index of the box to keep: the widest when no face was kept before, else
    the one whose center is nearest the center of ``previous``."""
    if previous is None:
        return max(range(len(boxes)), key=lambda i: boxes[i][2] - boxes[i][0])
    cx, cy = (previous[0] + previous[2]) / 2.0, (previous[1] + previous[3]) / 2.0

    def distance(i):
        b = boxes[i]
        return ((b[0] + b[2]) / 2.0 - cx) ** 2 + ((b[1] + b[3]) / 2.0 - cy) ** 2

    return min(range(len(boxes)), key=distance)


def _probe(video):
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", video]
    streams = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout).get("streams") or []
    if not streams:
        raise ValueError(f"no video in {video}")
    info = streams[0]
    width, height = int(info["width"]), int(info["height"])
    turn = (info.get("tags") or {}).get("rotate")
    for side in info.get("side_data_list") or []:
        turn = side.get("rotation", turn)
    # ffmpeg turns a clip that carries a rotation, so the frames it gives are the other way up.
    if turn is not None and int(round(abs(float(turn)))) % 180 == 90:
        width, height = height, width
    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        above, _, below = str(info.get(key) or "").partition("/")
        try:
            fps = float(above) / float(below or 1)
        except (ValueError, ZeroDivisionError):
            fps = 0.0
        if fps > 0:
            break
    if fps <= 0:
        raise ValueError(f"no frame rate in {video}")
    return width, height, fps


def _frames(video, width, height):
    import numpy as np
    size = width * height * 3
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", video, "-map", "0:v:0", "-f", "rawvideo",
                             "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    try:
        while True:
            raw = proc.stdout.read(size)
            if len(raw) < size:
                break
            yield np.frombuffer(raw, np.uint8).reshape(height, width, 3)
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg could not read {video}")
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def stream(video):
    """``(width, height, fps, frames)``: the clip's own size and rate, and its
    frames as BGR arrays read one at a time, never scaled or resampled."""
    width, height, fps = _probe(video)
    return width, height, fps, _frames(video, width, height)


def _padded(frame, pad):
    import numpy as np
    return np.pad(frame, ((pad, pad), (pad, pad), (0, 0)), mode="edge") if pad > 0 else frame


def _points(points, pad):
    return [[round(float(x) - pad, 1), round(float(y) - pad, 1)] for x, y in points]


def track_rows(frames, detect, pad=0):
    """One row per frame for the face being followed, or None for a frame with
    no face. ``detect(image)`` returns the faces of one image as
    ``{"box", "kps", "marks", "det"}``; it is given the frame with ``pad``
    pixels of repeated border on every side, and the rows are back in the
    frame's own coordinates."""
    previous = None
    for frame in frames:
        found = detect(_padded(frame, pad))
        if not found:
            yield None
            continue
        face = found[pick_face([f["box"] for f in found], previous)]
        previous = face["box"]
        yield {"box": [round(float(v) - pad, 1) for v in face["box"]], "kps": _points(face["kps"], pad),
               "marks": _points(face["marks"], pad), "det": round(float(face["det"]), 3), "faces": len(found)}


def _app(root, modules):
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="antelopev2", root=root, providers=["CPUExecutionProvider"], allowed_modules=modules)
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app


def _write(out, payload):
    part = out + ".part"
    with open(part, "w") as f:
        json.dump(payload, f)
    os.replace(part, out)


def _track(job):
    app = _app(job["root"], ["detection", "landmark_2d_106"])
    pad = int(job.get("pad") or 0)

    def detect(image):
        return [{"box": f.bbox, "kps": f.kps, "marks": f.landmark_2d_106[:, :2], "det": f.det_score}
                for f in app.get(image)]

    width, height, fps, frames = stream(job["video"])
    rows = list(track_rows(frames, detect, pad))
    _write(job["out"], {"schema": "face_track/1", "width": width, "height": height, "fps": fps, "pad": pad,
                        "frames": rows})
    json.dump({"frames": len(rows), "face_frames": sum(r is not None for r in rows), "out": job["out"]}, sys.stdout)


def _reface(job):
    import numpy as np
    from insightface.app.common import Face

    pad = int(job.get("pad") or 0)
    want_marks = bool(job.get("marks", True))
    every = int(job.get("identity_every", 5) or 0)
    extra = set(int(i) for i in job.get("identity_frames") or []) if every else set()
    with open(job["track"]) as f:
        rows = json.load(f)["frames"]
    modules = ["detection"] + (["landmark_2d_106"] if want_marks else []) + (["recognition"] if every else [])
    app = _app(job["root"], modules)

    def face(row):
        return Face(bbox=np.array(row["box"], np.float32) + pad, kps=np.array(row["kps"], np.float32) + pad,
                    det_score=row["det"])

    width, height, _, source = stream(job["source"])
    result_width, result_height, _, result = stream(job["result"])
    out, compared = [], 0
    try:
        if (result_width, result_height) != (width, height):
            raise ValueError(f"the result is {result_width}x{result_height} and its source {width}x{height}")
        for i, (before, after) in enumerate(zip(source, result)):
            row = rows[i] if i < len(rows) else None
            if row is None:
                out.append(None)
                continue
            after = _padded(after, pad)
            marks = cosine = None
            if want_marks:
                marks = _points(app.models["landmark_2d_106"].get(after, face(row))[:, :2], pad)
            if every and (i % every == 0 or i in extra):
                a = app.models["recognition"].get(_padded(before, pad), face(row))
                b = app.models["recognition"].get(after, face(row))
                size = float(np.linalg.norm(a) * np.linalg.norm(b))
                if size > 0:
                    cosine = round(float(np.dot(a, b)) / size, 4)
                    compared += 1
            out.append({"marks": marks, "id_cos": cosine})
    finally:
        source.close()
        result.close()
    _write(job["out"], {"schema": "face_reface/1", "frames": out})
    json.dump({"frames": len(out), "identity_frames": compared, "out": job["out"]}, sys.stdout)


def main():
    job = json.load(sys.stdin)
    {"score": _score, "track": _track, "reface": _reface}[job_kind(job)](job)


if __name__ == "__main__":
    main()
