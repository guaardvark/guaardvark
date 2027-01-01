"""Fitting the skeleton, its weights and the shipped moves to one figure."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from backend.services.figure_moves.pose import Pose, local_turns, to_stance
from backend.services.figure_moves.skeleton import INDEX, NAMES

LIBRARY = Path(__file__).with_name("moves.npz")
# Moves that hold the prop in both hands.
HELD = frozenset({"Ready", "Aim", "Cover", "CoverLeft", "CoverRight"})
SIDES = ("Left", "Right")


class NotAFigure(RuntimeError):
    """This model cannot be given the moves; the message says why and what to do."""


@lru_cache(maxsize=1)
def library() -> dict:
    with np.load(LIBRARY) as data:
        names = [k[:-6] for k in data.files if k.endswith(".turns")]
        return {"rest": data["rest"].astype(float), "fps": int(data["fps"]),
                "moves": {n: (data[n + ".turns"] / 32767.0, data[n + ".shift"].astype(float)) for n in names}}


def move_names() -> list[str]:
    return list(library()["moves"])


def _soles(places: np.ndarray, rest: np.ndarray) -> float:
    """How far the lowest foot is above where it rests."""
    return min(places[INDEX[s + n]][1] - rest[INDEX[s + n]][1] for s in SIDES for n in ("Toes", "Foot"))


def check_figure(rest: np.ndarray, vertices: np.ndarray, faces: np.ndarray, weights: np.ndarray) -> None:
    """Raise NotAFigure unless the skeleton reads as a standing person whose
    arms are clear of the body."""
    low, high = vertices[:, 1].min(), vertices[:, 1].max()
    tall = max(high - low, 1e-9)
    at = {n: (rest[INDEX[n]][1] - low) / tall for n in NAMES}
    size = {n: float(np.linalg.norm(rest[INDEX[a]] - rest[INDEX[b]])) for n, a, b in (
        (s + k, s + a, s + b) for s in SIDES for k, a, b in (
            ("thigh", "UpperLeg", "LowerLeg"), ("shin", "LowerLeg", "Foot"),
            ("upper", "UpperArm", "LowerArm"), ("fore", "LowerArm", "Hand")))}

    def alike(part):
        a, b = size["Left" + part], size["Right" + part]
        return min(a, b) > 0.6 * max(a, b) > 0.02 * tall

    # Wide enough for a cartoon body: hips at 0.23 and the head joint at 0.64 on a chef in a tall hat.
    standing = (0.18 < at["Hips"] < 0.72 and at["Hips"] < at["UpperChest"] < at["Head"] and at["Head"] > 0.55
                and all(at[s + "Foot"] < 0.2 and at[s + "Foot"] < at[s + "LowerLeg"] < at[s + "UpperLeg"] for s in SIDES))
    if not (standing and all(alike(p) for p in ("thigh", "shin", "upper", "fore"))):
        raise NotAFigure("Moves need a whole standing person: head, two arms and two legs in the picture. "
                         "This model does not read as one. Make a new 3D model from a full-figure picture and try again.")
    # An arm that grew together with the body drags it along; count the mesh
    # edges that run straight from a forearm or hand into the trunk or a leg.
    owner = weights.argmax(1)
    for side in SIDES:
        arm = [INDEX[n] for n in NAMES if n.startswith(side) and ("Hand" in n or n == side + "LowerArm" or n[-1].isdigit())]
        body = [INDEX[n] for n in NAMES if n in ("Hips", "Spine", "Chest", "UpperChest", "Neck", "Head") or "Leg" in n]
        in_arm, in_body = np.isin(owner, arm)[faces], np.isin(owner, body)[faces]
        joined = int((in_arm.any(1) & in_body.any(1)).sum())
        if joined > 0.02 * max(int(in_arm.any(1).sum()), 1):
            raise NotAFigure(f"The {side.lower()} arm of this model is joined to the body, so it cannot move freely. "
                             "Make the 3D model from a picture with both arms held a little away from the body and no hand in a pocket.")


def vertex_weights(points, normals, sampled, vertices, faces, vertex_normals, *, rounds: int = 3) -> np.ndarray:
    """The network's weights for sampled points, carried to every vertex and
    evened out along the surface so joints bend without creases.

    Points are matched by place and by which way the surface faces, so a sleeve
    does not pick up the coat it hangs against. ``vertices`` are unit height."""
    lean = 0.06
    tree = cKDTree(np.concatenate((points, normals * lean), axis=1))
    far, near = tree.query(np.concatenate((vertices, vertex_normals * lean), axis=1), k=8, workers=-1)
    pull = 1 / (far + 1e-5) ** 2
    pull /= pull.sum(1, keepdims=True)
    out = np.zeros((len(vertices), sampled.shape[1]), np.float32)
    for i in range(near.shape[1]):
        out += sampled[near[:, i]] * pull[:, i:i + 1].astype(np.float32)
    out /= np.maximum(out.sum(1, keepdims=True), 1e-8)
    # The texture's seams split vertices that share one place; smooth over the whole.
    _, first, same = np.unique(np.round(vertices, 6), axis=0, return_index=True, return_inverse=True)
    same = same.ravel()
    from scipy.sparse import coo_matrix, diags
    ring = same[faces]
    a, b = ring[:, [0, 1, 2]].ravel(), ring[:, [1, 2, 0]].ravel()
    link = coo_matrix((np.ones(len(a) * 2, np.float32), (np.r_[a, b], np.r_[b, a])), shape=(len(first),) * 2).tocsr()
    link.data[:] = 1
    mean = diags(1 / np.maximum(np.asarray(link.sum(1)).ravel(), 1)) @ link
    whole = out[first]
    for _ in range(rounds):
        whole = 0.4 * whole + 0.6 * (mean @ whole).astype(np.float32)
    return whole[same]


def strongest(weights: np.ndarray, count: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Joint numbers (uint8) and weights (uint16, adding up to 65535), four a vertex."""
    joints = np.argpartition(-weights, count, axis=1)[:, :count]
    kept = np.take_along_axis(weights, joints, axis=1)
    order = np.argsort(-kept, axis=1)
    joints, kept = np.take_along_axis(joints, order, 1), np.take_along_axis(kept, order, 1).astype(np.float64)
    kept /= np.maximum(kept.sum(1, keepdims=True), 1e-9)
    whole = np.round(kept * 65535).astype(np.int64)
    whole[:, 0] += 65535 - whole.sum(1)
    joints[whole == 0] = 0
    return joints.astype(np.uint8), whole.astype(np.uint16)


def facing(rest: np.ndarray) -> float:
    """How far the figure is turned from +Z, in radians, read off its hips and shoulders."""
    across = (rest[INDEX["LeftUpperLeg"]] - rest[INDEX["RightUpperLeg"]]) + (rest[INDEX["LeftUpperArm"]] - rest[INDEX["RightUpperArm"]])
    return float(np.arctan2(-across[2], across[0]))


def fit_moves(rest: np.ndarray, floor: float, names=None) -> dict:
    """Every move on this figure: ``{name: (local turns, hip places)}``."""
    lib = library()
    model = lib["rest"]
    model_tall = model[0][1] - min(model[INDEX[s + "Toes"]][1] for s in SIDES)
    scale = (rest[0][1] - floor) / model_tall
    stance = Rotation.from_quat(to_stance(rest, model))
    reach = lambda r: np.linalg.norm(r[INDEX["LeftLowerArm"]] - r[INDEX["LeftUpperArm"]]) + np.linalg.norm(r[INDEX["LeftHand"]] - r[INDEX["LeftLowerArm"]])  # noqa: E731
    arms = reach(rest) / reach(model)
    out = {}
    for name, (turns, shift) in lib["moves"].items():
        if names is not None and name not in names:
            continue
        mine, hips = np.empty_like(turns), np.empty_like(shift)
        for f in range(len(turns)):
            theirs = Pose(model, turns[f], shift[f] * model_tall).places()
            pose = Pose(rest, (Rotation.from_quat(turns[f]) * stance).as_quat(), shift[f] * model_tall * scale)
            if name in HELD:
                right, left = INDEX["RightHand"], INDEX["LeftHand"]
                at = pose.places()
                elbow = theirs[INDEX["LeftLowerArm"]] - theirs[INDEX["LeftUpperArm"]]
                pose.reach("Left", at[right] + (theirs[left] - theirs[right]) * arms, elbow)
            # Longer or shorter legs than the recorded body's: keep the soles where its soles were.
            pose.shift[1] += _soles(theirs, model) * scale - _soles(pose.places(), rest)
            mine[f], hips[f] = pose.turns, rest[0] + pose.shift
        out[name] = (local_turns(mine), hips)
    return out


def grip(rest: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where the prop sits in the right hand: its place and turn against the hand,
    from the aiming pose, where it points straight ahead."""
    lib = library()
    stance = Rotation.from_quat(to_stance(rest, lib["rest"]))
    pose = Pose(rest, (Rotation.from_quat(lib["moves"]["Aim"][0][0]) * stance).as_quat())
    at = pose.places()
    hand = at[INDEX["RightHand"]]
    knuckles = 0.55 * at[INDEX["RightIndex1"]] + 0.45 * at[INDEX["RightRing1"]]
    back = Rotation.from_quat(pose.turns[INDEX["RightHand"]]).inv()
    return back.apply((knuckles - hand) * 0.78), back.as_quat()
