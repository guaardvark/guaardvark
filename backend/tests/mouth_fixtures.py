"""Synthetic faces and clips for the mouth tests: marks laid out as the 2d106 model numbers them,
textured frames that pan, and a writer. Nothing here is a face; the tests check geometry and arithmetic."""
import cv2
import numpy as np

from backend.services import long_take_seams as lts
from backend.services.mouth_pass import INNER, OUTER


def marks(cx, cy, face_w, opening=0.0):
    """106 x 2 points: outline 0-32 ear to ear under the chin, brows and eyes above, the lip outlines
    as two ellipses whose inner one is ``opening * face_w`` tall (marks 62 top, 60 bottom)."""
    m = np.full((106, 2), (cx, cy), np.float32)
    a = np.linspace(0, np.pi, 33)
    m[0:33] = np.c_[cx - face_w / 2 * np.cos(a), cy + face_w * 0.6 * np.sin(a)]
    m[33:52] = np.c_[np.linspace(cx - face_w * 0.35, cx + face_w * 0.35, 19), np.full(19, cy - face_w * 0.35)]
    m[72:106] = np.c_[np.linspace(cx - face_w * 0.3, cx + face_w * 0.3, 34), np.full(34, cy - face_w * 0.15)]
    mouth_w, my, gap = face_w * 0.36, cy + face_w * 0.30, opening * face_w
    a12 = np.linspace(0, 2 * np.pi, 12, endpoint=False)
    m[list(OUTER)] = np.c_[cx - mouth_w / 2 * np.cos(a12), my - (face_w * 0.07 + gap / 2) * np.sin(a12)]
    a8 = np.linspace(0, 2 * np.pi, 8, endpoint=False)
    m[list(INNER)] = np.c_[cx - mouth_w * 0.4 * np.cos(a8), my - gap / 2 * np.sin(a8)]
    return m


def track(centers, face_w, width, height, fps=16.0, missing=(), box_h=None):
    """A face_track/1 dict: one face per center, None on the frames in ``missing``."""
    h = box_h or face_w * 1.34
    rows = []
    for i, (cx, cy) in enumerate(centers):
        if i in missing:
            rows.append(None)
            continue
        m = marks(cx, cy, face_w)
        rows.append({"box": [cx - face_w / 2, cy - h / 2, cx + face_w / 2, cy + h / 2],
                     "kps": m[[38, 88, 86, 52, 61]].tolist(), "marks": m.tolist(), "det": 0.9, "faces": 1})
    return {"schema": "face_track/1", "width": width, "height": height, "fps": fps, "pad": 0, "frames": rows}


def world(width, height, seed=5):
    rng = np.random.default_rng(seed)
    coarse = rng.integers(60, 200, (height // 8 + 8, width // 8 + 16, 3), dtype=np.uint8)
    img = cv2.resize(coarse, (width * 2, height + 64), interpolation=cv2.INTER_CUBIC)
    fine = rng.integers(0, 255, img.shape, dtype=np.uint8)
    return cv2.addWeighted(img, 0.8, cv2.GaussianBlur(fine, (0, 0), 1.2), 0.2, 0)


def walk(n, width, height, step=1.5, wobble=0.3, seed=5):
    """``n`` frames panning ``step`` px a frame over one textured picture, with a little brightness
    wobble, so the source has flicker of its own for ratios to divide by."""
    w, rng = world(width, height, seed), np.random.default_rng(seed + 1)
    frames = []
    for i in range(n):
        f = cv2.warpAffine(w, np.float32([[1, 0, -i * step], [0, 1, -32]]), (width, height), flags=cv2.INTER_LINEAR)
        frames.append(np.clip(f.astype(np.float32) + rng.normal(0, wobble), 0, 255).astype(np.uint8))
    return frames


def write(frames, path, fps=16):
    h, w = frames[0].shape[:2]
    out = lts._Writer(str(path), w, h, fps)
    for f in frames:
        out.write(f)
    out.close("the test clip")
    return str(path)
