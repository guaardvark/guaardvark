"""Face similarity between a render and reference photos, run in ComfyUI's Python.

InsightFace is installed where ComfyUI runs (the PuLID node needs it), not in
the backend, so likeness_score.py runs this file as a subprocess with
ComfyUI's interpreter. It imports nothing from the backend.

stdin:  {"root": <folder holding models/antelopev2>, "image": <render>,
         "people": [[<photo>, ...], ...]}
stdout: {"refs_found": [n, ...], "faces": [{"box": [x0, y0, x1, y1],
         "scores": [<cosine to person 1>, ...]}, ...]}

Or, to choose one of a person's photos (Cast sheet, face from photos):
stdin:  {"root": ..., "photos": [<photo>, ...]}
stdout: {"photo_scores": [<cosine of each photo to the mean of the others> or null, ...]}

Or, whether one person stays the same over pictures and clips (Long Take):
stdin:  {"root": ..., "references": [<picture>, ...],
         "min_reference_px"?: <face width>, "max_reference_turn"?: <turn>,
         "items": [{"path": <picture or clip>, "count": <frames to read of a clip>}, ...]}
stdout: {"references": <references with a face to compare with: found, and within the two limits when given>,
         "items": [{"frames": [{"frame", "score", "box", "turn"} or {"frame", "score": null}, ...]}
                   or {"error"}, ...]}
``score`` is the cosine to the nearest reference, of the face most like it when
several people are in the frame: references of a take are pictures at different
angles, and their mean is like none of them. ``turn`` is how far the nose sits
from the middle of the eyes over the eye distance: about 0 facing the camera,
past 0.5 near a profile.

Each person's photos are reduced to one mean ArcFace embedding of the largest
face in each, as ApplyPulidFlux does; faces are detected at 640, then 320 and
256 px, the sizes the node tries.
"""

import json
import sys


def _faces(app, path):
    import cv2
    img = cv2.imread(path)
    if img is None:
        raise ValueError(f"cannot read {path}")
    return _faces_in(app, img)


def _faces_in(app, img):
    for size in (640, 320, 256):
        app.det_model.input_size = (size, size)
        found = app.get(img)
        if found:
            return found
    return []


def _largest(found):
    return max(found, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))


def leave_one_out(embeddings):
    """For each embedding (or None), its cosine to the normalised mean of the
    others that exist; None for a missing one or when no other exists."""
    import numpy as np
    scores = []
    for i, e in enumerate(embeddings):
        others = [o for j, o in enumerate(embeddings) if j != i and o is not None]
        if e is None or not others:
            scores.append(None)
            continue
        mean = np.mean(others, axis=0)
        mean = mean / np.linalg.norm(mean)
        scores.append(round(float(np.dot(e, mean)), 3))
    return scores


def spread(total, count):
    """``count`` frame numbers spread evenly over ``total``, first and last included."""
    if total <= 1 or count <= 1:
        return [0]
    count = min(int(count), int(total))
    return sorted({round(i * (total - 1) / (count - 1)) for i in range(count)})


def face_turn(kps):
    """How far the nose sits from the middle of the eyes, over the eye distance."""
    (lx, ly), (rx, ry), (nx, _) = [(float(p[0]), float(p[1])) for p in kps[:3]]
    eyes = ((rx - lx) ** 2 + (ry - ly) ** 2) ** 0.5
    return abs(nx - (lx + rx) / 2) / eyes if eyes > 0 else 1.0


def _pictures(path, count):
    """``(frame number, image)`` of a picture, or of ``count`` frames spread over a clip."""
    import cv2
    still = cv2.imread(path)
    if still is not None:
        yield 0, still
        return
    capture = cv2.VideoCapture(path)
    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total < 1:
            raise ValueError(f"cannot read {path}")
        for i in spread(total, count):
            capture.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, frame = capture.read()
            if ok:
                yield i, frame
    finally:
        capture.release()


def _over_items(app, job):
    import numpy as np
    known = []
    for path in job["references"]:
        found = _faces(app, path)
        face = _largest(found) if found else None
        if face is None or face.bbox[2] - face.bbox[0] < job.get("min_reference_px", 0) \
                or face_turn(face.kps) > job.get("max_reference_turn", float("inf")):
            continue
        known.append(face.normed_embedding)
    items = []
    for item in job["items"] if known else []:
        rows = []
        try:
            for i, image in _pictures(item["path"], item.get("count") or 1):
                best = None
                for face in _faces_in(app, image):
                    score = max(float(np.dot(face.normed_embedding, k)) for k in known)
                    if best is None or score > best["score"]:
                        best = {"frame": i, "score": round(score, 3), "turn": round(face_turn(face.kps), 3),
                                "box": [round(float(v)) for v in face.bbox[:4]]}
                rows.append(best or {"frame": i, "score": None})
            items.append({"frames": rows})
        except Exception as e:  # noqa: BLE001 - one unreadable file leaves the others to be read
            items.append({"error": str(e)[:300]})
    return {"references": len(known), "items": items}


def main():
    import numpy as np
    from insightface.app import FaceAnalysis

    job = json.load(sys.stdin)
    app = FaceAnalysis(name="antelopev2", root=job["root"], providers=["CPUExecutionProvider"],
                       allowed_modules=["detection", "recognition"])
    app.prepare(ctx_id=-1, det_size=(640, 640))

    if "items" in job:
        json.dump(_over_items(app, job), sys.stdout)
        return

    if "photos" in job:
        embeddings = []
        for path in job["photos"]:
            found = _faces(app, path)
            embeddings.append(_largest(found).normed_embedding if found else None)
        json.dump({"photo_scores": leave_one_out(embeddings)}, sys.stdout)
        return

    means, refs_found = [], []
    for photos in job["people"]:
        embeddings = []
        for path in photos:
            found = _faces(app, path)
            if found:
                embeddings.append(_largest(found).normed_embedding)
        refs_found.append(len(embeddings))
        if embeddings:
            mean = np.mean(embeddings, axis=0)
            means.append(mean / np.linalg.norm(mean))
        else:
            means.append(None)

    faces = []
    for face in _faces(app, job["image"]):
        faces.append({
            "box": [round(float(v)) for v in face.bbox[:4]],
            "scores": [None if m is None else round(float(np.dot(face.normed_embedding, m)), 3) for m in means],
        })
    json.dump({"refs_found": refs_found, "faces": faces}, sys.stdout)


if __name__ == "__main__":
    main()
