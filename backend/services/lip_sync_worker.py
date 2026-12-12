"""Mouth opening per frame of a clip, and the voice's loudness per frame, run in ComfyUI's Python.

InsightFace is installed where ComfyUI runs, so lip_sync_score.py runs this
file as a subprocess with that interpreter, as likeness_score.py does. It
imports nothing from the backend.

stdin:  {"root": <folder holding models/antelopev2>, "clip": <video>,
         "voice": <audio>, "voice_seek_s": <where clip frame 0 is in the audio>,
         "fps": 16, "pad_frames": <voice frames to read before and after the clip>}
stdout: {"fps", "openings": [<lip gap / face width, or null when no face>, ...],
         "voice": [<RMS, or null outside the audio>, ...], "pad_frames"}

``voice[pad_frames + i]`` is the loudness while clip frame ``i`` shows. The
mouth opening is the gap between the inner-lip midpoints (2d106 landmarks 60
and 62) over the face's width, the largest face in the frame.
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


def main():
    import numpy as np
    from insightface.app import FaceAnalysis

    job = json.load(sys.stdin)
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


if __name__ == "__main__":
    main()
