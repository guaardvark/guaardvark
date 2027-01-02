"""Guides a picture render can follow: the pose, the depth or the outline of a
picture the person supplies.

A guide is a picture the Z-Image ControlNet reads beside the prompt
(offline_image_generator). Everything here runs on the CPU and nothing
downloads: the weights come with the "zimage-control" pack in Manage Image
Models (image_editing_packs). Each model is loaded for one guide and let go.

Measured 2027-01-01 on a 16-thread desktop CPU, a 1024x1024 picture, loading
included: depth 0.5 s, people and their pose 0.6 s; outline is OpenCV only.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from pathlib import Path
from typing import List, Optional

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

PACK_ID = "zimage-control"
TOOL = "follow_picture"
CONTROL_FILE = "Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors"
GUIDE_PREFIX = "guide_"
# Part of a stored guide's name: raise it when the way a guide is drawn changes.
GUIDE_VERSION = 1

PERSON_THRESHOLD = 0.5
JOINT_THRESHOLD = 0.3
CANNY_THRESHOLDS = (100, 200)
# An outline covering less of the picture than this has nothing to follow.
MIN_OUTLINE_SHARE = 0.002

# The 18-point skeleton pose ControlNets are trained on: joint colors, the limbs
# between joints, and the COCO-17 keypoint each joint is read from (None is the
# neck, the middle of the shoulders).
_JOINT_COLORS = [
    (255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0),
    (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255),
    (0, 0, 255), (85, 0, 255), (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85),
]
_LIMBS = [
    (1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11),
    (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17),
]
_FROM_COCO = [0, None, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3]

_lock = threading.Lock()


class GuideError(ValueError):
    """A guide that cannot be made from this picture; the message says what to do."""


class GuideNotInstalled(GuideError):
    """The pack the guides and the ControlNet come with is not on this machine."""


def control_spec() -> dict:
    """What the ControlNet offers and costs, from the Z-Image family row."""
    from backend.services.media_model_registry import IMAGE_FAMILY_SPECS
    return IMAGE_FAMILY_SPECS["zimage"]["control"]


def kinds() -> dict:
    """``{kind: {"strength", "min", "max"}}`` for the guides a render can follow."""
    return control_spec()["kinds"]


def control_weights() -> Path:
    from backend.services.video_model_registry import picture_guide_dir
    return picture_guide_dir() / CONTROL_FILE


def installed() -> bool:
    from backend.services.image_editing_packs import pack_by_id, pack_installed
    pack = pack_by_id(PACK_ID)
    return bool(pack and pack_installed(pack))


def require_installed() -> None:
    if not installed():
        from backend.services.image_editing_packs import missing_message
        raise GuideNotInstalled(missing_message(TOOL))


def _model_dir(name: str) -> str:
    from backend.services.video_model_registry import picture_guide_dir
    return str(picture_guide_dir() / name)


def _outline(picture: Image.Image) -> Image.Image:
    import cv2
    gray = cv2.cvtColor(np.asarray(picture), cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, *CANNY_THRESHOLDS)
    if np.count_nonzero(edges) < edges.size * MIN_OUTLINE_SHARE:
        raise GuideError("No clear outline was found in that picture. Try one with more contrast, or follow its depth.")
    return Image.fromarray(edges).convert("RGB")


def _depth(picture: Image.Image) -> Image.Image:
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation
    where = _model_dir("depth")
    processor = AutoImageProcessor.from_pretrained(where, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(where, local_files_only=True)
    with torch.no_grad():
        depth = model(**processor(images=picture, return_tensors="pt")).predicted_depth
    depth = torch.nn.functional.interpolate(depth[None].float(), size=picture.size[::-1], mode="bicubic")[0, 0]
    low, high = float(depth.min()), float(depth.max())
    if high - low < 1e-6:
        raise GuideError("No depth was found in that picture. Try another one, or follow its outline.")
    return Image.fromarray(((depth - low) / (high - low) * 255).clamp(0, 255).byte().numpy()).convert("RGB")


def draw_skeleton(size: tuple, people: List[tuple]) -> Image.Image:
    """The skeletons of ``people``, each ``(17x2 keypoints, 17 scores)`` in COCO
    order, on black."""
    import cv2
    canvas = np.zeros((size[1], size[0], 3), np.uint8)
    thick = max(2, round(max(size) / 256))
    for points, scores in people:
        joints = []
        for source in _FROM_COCO:
            if source is None:
                shoulders = min(scores[5], scores[6]) > JOINT_THRESHOLD
                joints.append((points[5] + points[6]) / 2 if shoulders else None)
            else:
                joints.append(points[source] if scores[source] > JOINT_THRESHOLD else None)
        for color, (a, b) in zip(_JOINT_COLORS, _LIMBS):
            if joints[a] is None or joints[b] is None:
                continue
            middle, reach = (joints[a] + joints[b]) / 2, joints[a] - joints[b]
            limb = cv2.ellipse2Poly(
                (int(middle[0]), int(middle[1])), (int(np.hypot(*reach) / 2), thick),
                int(np.degrees(np.arctan2(reach[1], reach[0]))), 0, 360, 1)
            cv2.fillConvexPoly(canvas, limb, [int(c * 0.6) for c in color])
        for color, joint in zip(_JOINT_COLORS, joints):
            if joint is not None:
                cv2.circle(canvas, (int(joint[0]), int(joint[1])), thick, color, -1)
    return Image.fromarray(canvas)


def _pose(picture: Image.Image) -> Image.Image:
    import torch
    from transformers import AutoProcessor, RTDetrForObjectDetection, VitPoseForPoseEstimation
    nobody = GuideError("No person was found in that picture. Use one that shows the whole body, or follow its depth or outline.")
    finder, where = _model_dir("person"), _model_dir("pose")
    processor = AutoProcessor.from_pretrained(finder, local_files_only=True)
    detector = RTDetrForObjectDetection.from_pretrained(finder, local_files_only=True)
    with torch.no_grad():
        found = detector(**processor(images=picture, return_tensors="pt"))
    found = processor.post_process_object_detection(
        found, target_sizes=[picture.size[::-1]], threshold=PERSON_THRESHOLD)[0]
    boxes = found["boxes"][found["labels"] == 0].numpy().copy()
    if not len(boxes):
        raise nobody
    boxes[:, 2:] -= boxes[:, :2]
    processor = AutoProcessor.from_pretrained(where, local_files_only=True)
    reader = VitPoseForPoseEstimation.from_pretrained(where, local_files_only=True)
    with torch.no_grad():
        read = reader(**processor(picture, boxes=[boxes], return_tensors="pt"))
    people = [(p["keypoints"].numpy(), p["scores"].numpy())
              for p in processor.post_process_pose_estimation(read, boxes=[boxes])[0]]
    skeleton = draw_skeleton(picture.size, people)
    if not np.asarray(skeleton).any():
        raise nobody
    return skeleton


_MAKERS = {"pose": _pose, "depth": _depth, "outline": _outline}


def make_guide(picture: Image.Image, kind: str) -> Image.Image:
    """The ``kind`` guide of ``picture``, at its size. Raises GuideError."""
    maker = _MAKERS.get(kind)
    if maker is None:
        raise GuideError(f"Unknown guide '{kind}'. Known: {', '.join(_MAKERS)}.")
    require_installed()
    with _lock:
        return maker(picture.convert("RGB"))


def stored_guide(picture_path: str, kind: str, folder: Optional[str] = None) -> str:
    """The path of the ``kind`` guide of a stored picture, made the first time it
    is asked for and kept beside the page's uploads."""
    require_installed()
    stat = os.stat(picture_path)
    key = hashlib.sha256(f"{os.path.abspath(picture_path)}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:16]
    folder = folder or os.path.dirname(picture_path)
    path = os.path.join(folder, f"{GUIDE_PREFIX}{kind}_v{GUIDE_VERSION}_{key}.png")
    if not os.path.isfile(path):
        with Image.open(picture_path) as opened:
            guide = make_guide(opened, kind)
        part = f"{path}.{os.getpid()}.{threading.get_ident()}.part"
        guide.save(part, "PNG")
        os.replace(part, path)
    return path


def fit_guide(guide: Image.Image, width: int, height: int, kind: str) -> Image.Image:
    """``guide`` inside a ``width`` x ``height`` canvas, whole and in the middle.
    Depth runs on to the edges; the other guides have nothing there."""
    guide = guide.convert("RGB")
    scale = min(width / guide.width, height / guide.height)
    size = (min(width, max(1, round(guide.width * scale))), min(height, max(1, round(guide.height * scale))))
    inner = np.asarray(guide.resize(size, Image.Resampling.LANCZOS))
    left, top = (width - size[0]) // 2, (height - size[1]) // 2
    around = ((top, height - size[1] - top), (left, width - size[0] - left), (0, 0))
    return Image.fromarray(np.pad(inner, around, mode="edge" if kind == "depth" else "constant"))


def load_control_net(dtype):
    """The ControlNet on the CPU, its layout declared here so nothing is looked up online."""
    import torch
    from diffusers import ZImageControlNetModel
    from safetensors.torch import load_file
    path = control_weights()
    if not path.is_file():
        require_installed()
        raise GuideNotInstalled(f"{path.name} is missing.")
    with torch.device("meta"):
        net = ZImageControlNetModel(
            control_layers_places=list(range(0, 30, 2)),
            control_refiner_layers_places=[0, 1],
            control_in_dim=33,
            add_control_noise_refiner="control_noise_refiner",
        )
    net.load_state_dict(load_file(str(path)), strict=True, assign=True)
    return net.to(dtype=dtype).eval()
