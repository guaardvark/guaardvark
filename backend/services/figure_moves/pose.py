"""Poses as numpy: one world rotation per bone, relative to the skeleton's rest,
and where the hips are. The same pose means the same thing on any figure, so a
move recorded on one body is fitted to another by turning its rest pose first.

Axes are glTF's: Y up, the figure faces +Z, its left is +X.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial.transform import Rotation

from backend.services.figure_moves.skeleton import FINGERS, INDEX, NAMES, PARENTS

COUNT = len(NAMES)


def _line_up(bone: int) -> list[int]:
    out = [bone]
    while PARENTS[out[-1]] >= 0:
        out.append(PARENTS[out[-1]])
    return out


CARRIES = [[b for b in range(COUNT) if a in _line_up(b)] for a in range(COUNT)]
"""For each bone, itself and every bone that moves with it."""


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def between(a, b) -> Rotation:
    """The shortest turn from direction ``a`` to direction ``b``."""
    a, b = unit(np.asarray(a, float)), unit(np.asarray(b, float))
    axis, dot = np.cross(a, b), float(np.clip(a @ b, -1, 1))
    if dot < -0.9999:
        side = np.eye(3)[np.argmin(np.abs(a))]
        return Rotation.from_rotvec(unit(np.cross(a, side)) * np.pi)
    return Rotation.from_rotvec(unit(axis) * np.arccos(dot)) if np.linalg.norm(axis) > 1e-9 else Rotation.identity()


class Pose:
    """``turns``: (bones, 4) world quaternions (x, y, z, w); ``shift``: the hips'
    move away from rest."""

    def __init__(self, rest: np.ndarray, turns: np.ndarray | None = None, shift=(0.0, 0.0, 0.0)):
        self.rest = rest
        self.turns = np.tile((0.0, 0.0, 0.0, 1.0), (COUNT, 1)) if turns is None else np.array(turns, float)
        self.shift = np.array(shift, float)

    def places(self) -> np.ndarray:
        """Every joint's position."""
        matrices = Rotation.from_quat(self.turns).as_matrix()
        out = np.empty((COUNT, 3))
        for bone, parent in enumerate(PARENTS):
            out[bone] = (self.rest[bone] + self.shift if parent < 0
                         else out[parent] + matrices[parent] @ (self.rest[bone] - self.rest[parent]))
        return out

    def turn(self, bone: str, by: Rotation) -> None:
        """Turn a bone, and all it carries, about its own joint."""
        carried = CARRIES[INDEX[bone]]
        self.turns[carried] = (by * Rotation.from_quat(self.turns[carried])).as_quat()

    def reach(self, side: str, target, pole) -> None:
        """Put a wrist on ``target`` by bending the arm, the elbow toward ``pole``."""
        upper, lower, hand = (INDEX[side + n] for n in ("UpperArm", "LowerArm", "Hand"))
        at = self.places()
        start, a, b = at[upper], np.linalg.norm(at[lower] - at[upper]), np.linalg.norm(at[hand] - at[lower])
        line = np.asarray(target, float) - start
        length = min(max(np.linalg.norm(line), 1e-6), (a + b) * 0.995)
        line = unit(line)
        along = (a * a - b * b + length * length) / (2 * length)
        out = unit(np.asarray(pole, float) - line * (np.asarray(pole, float) @ line))
        elbow = start + line * along + out * np.sqrt(max(a * a - along * along, 0))
        kept = self.turns[CARRIES[hand]].copy()
        self.turn(side + "UpperArm", between(at[lower] - start, elbow - start))
        at = self.places()
        self.turn(side + "LowerArm", between(at[hand] - at[lower], start + line * length - at[lower]))
        self.turns[CARRIES[hand]] = kept


# The joint each bone points at. The trunk, shoulders and feet are built so
# differently from body to body that they keep their own rest direction.
_POINTS_AT = {}
for _s in ("Left", "Right"):
    _POINTS_AT |= {_s + "UpperArm": _s + "LowerArm", _s + "LowerArm": _s + "Hand", _s + "Hand": _s + "Middle1",
                   _s + "UpperLeg": _s + "LowerLeg", _s + "LowerLeg": _s + "Foot"}
    for _f in FINGERS:
        _POINTS_AT |= {f"{_s}{_f}1": f"{_s}{_f}2", f"{_s}{_f}2": f"{_s}{_f}3"}
_OWN = {"Hips", "Spine", "Chest", "UpperChest", "Neck", "Head", *(s + n for s in ("Left", "Right") for n in ("Shoulder", "Foot", "Toes"))}


def to_stance(rest: np.ndarray, model_rest: np.ndarray) -> np.ndarray:
    """For each bone, the turn (quaternion) from this figure's rest pose to the
    pose the moves were recorded against."""
    out = np.tile((0.0, 0.0, 0.0, 1.0), (COUNT, 1))
    for bone, name in enumerate(NAMES):
        if name in _OWN:
            continue
        if name in _POINTS_AT:
            tip = INDEX[_POINTS_AT[name]]
            mine, theirs = rest[tip] - rest[bone], model_rest[tip] - model_rest[bone]
            if np.linalg.norm(mine) > 1e-4:
                out[bone] = between(mine, theirs).as_quat()
                continue
        out[bone] = out[PARENTS[bone]]
    return out


def local_turns(turns: np.ndarray) -> np.ndarray:
    """(frames, bones, 4) world quaternions to each bone's turn against its parent,
    with no sign flips from frame to frame."""
    frames = len(turns)
    world = Rotation.from_quat(turns.reshape(-1, 4))
    parents = np.array([max(p, 0) for p in PARENTS])
    above = turns[:, parents].copy()
    above[:, 0] = (0, 0, 0, 1)
    out = (Rotation.from_quat(above.reshape(-1, 4)).inv() * world).as_quat().reshape(frames, COUNT, 4)
    for f in range(1, frames):
        flip = (out[f] * out[f - 1]).sum(-1) < 0
        out[f, flip] *= -1
    return out
