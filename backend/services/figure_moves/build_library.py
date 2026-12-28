"""Makes ``moves.npz``, the moves every figure is offered.

    python -m backend.services.figure_moves.build_library <AnimationLibrary_Godot_Standard.glb>

Source: Universal Animation Library (Standard) by Quaternius, CC0 1.0,
https://quaternius.com. The wall moves are made here, on top of its pistol
stance. Only needed to change the library; the result is shipped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from backend.services.figure_moves.mesh import read_accessor
from backend.services.figure_moves.pose import COUNT, Pose
from backend.services.figure_moves.skeleton import FINGERS, INDEX, NAMES

FPS = 30
# Name here: the library's clips, played one after the other.
CLIPS = {
    "Idle": ("Idle_Loop",), "Talk": ("Idle_Talking_Loop",), "Walk": ("Walk_Loop",), "Stroll": ("Walk_Formal_Loop",),
    "Jog": ("Jog_Fwd_Loop",), "Sprint": ("Sprint_Loop",), "Crouch": ("Crouch_Idle_Loop",), "Sneak": ("Crouch_Fwd_Loop",),
    "Dance": ("Dance_Loop",), "Jump": ("Jump_Start", "Jump_Land"), "Roll": ("Roll",), "Punch": ("Punch_Jab", "Punch_Cross"),
    "Ready": ("Pistol_Idle_Loop",), "Aim": ("Pistol_Aim_Neutral",),
}


def _names() -> dict:
    out = {"Hips": "DEF-hips", "Spine": "DEF-spine.001", "Chest": "DEF-spine.002", "UpperChest": "DEF-spine.003",
           "Neck": "DEF-neck", "Head": "DEF-head"}
    parts = {"Shoulder": "shoulder", "UpperArm": "upper_arm", "LowerArm": "forearm", "Hand": "hand",
             "UpperLeg": "thigh", "LowerLeg": "shin", "Foot": "foot", "Toes": "toe"}
    fingers = dict(zip(FINGERS, ("thumb", "f_index", "f_middle", "f_ring", "f_pinky")))
    for side, s in (("Left", "L"), ("Right", "R")):
        out |= {side + k: f"DEF-{v}.{s}" for k, v in parts.items()}
        out |= {f"{side}{k}{i}": f"DEF-{v}.0{i}.{s}" for k, v in fingers.items() for i in (1, 2, 3)}
    return out


class Library:
    def __init__(self, path):
        from backend.services.image_to_3d import read_glb
        self.gltf, self.binary = read_glb(path)
        self.nodes = self.gltf["nodes"]
        self.above = {c: i for i, n in enumerate(self.nodes) for c in n.get("children", [])}
        ids = {n.get("name"): i for i, n in enumerate(self.nodes)}
        self.bones = [ids[_names()[n]] for n in NAMES]
        skin = self.gltf["skins"][0]
        inverse = read_accessor(self.gltf, self.binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
        bind = {j: np.linalg.inv(m.astype(float)) for j, m in zip(skin["joints"], inverse)}
        self.rest = np.stack([bind[b][:3, 3] for b in self.bones])
        self.rest_turns = Rotation.from_matrix(np.stack([bind[b][:3, :3] for b in self.bones]))

    def clip(self, name: str):
        """(frames, bones, 4) turns against rest and (frames, 3) hip shifts."""
        anim = next(a for a in self.gltf["animations"] if a["name"] == name)
        tracks, end = {}, 0.0
        for ch in anim["channels"]:
            s = anim["samplers"][ch["sampler"]]
            times = read_accessor(self.gltf, self.binary, s["input"])[:, 0].astype(float)
            tracks[ch["target"]["node"], ch["target"]["path"]] = times, read_accessor(self.gltf, self.binary, s["output"]).astype(float)
            end = max(end, times[-1])
        turns, shifts = [], []
        for t in np.arange(0, end + 1e-6, 1 / FPS):
            world = {}

            def place(i):
                if i not in world:
                    node = self.nodes[i]
                    move, turn = np.array(node.get("translation", (0, 0, 0)), float), np.array(node.get("rotation", (0, 0, 0, 1)), float)
                    if (i, "translation") in tracks:
                        times, v = tracks[i, "translation"]
                        move = np.array([np.interp(t, times, v[:, k]) for k in range(3)])
                    if (i, "rotation") in tracks:
                        times, v = tracks[i, "rotation"]
                        turn = Slerp(times, Rotation.from_quat(v))(min(max(t, times[0]), times[-1])).as_quat() if len(times) > 1 else v[0]
                    r = Rotation.from_quat(turn)
                    if i in self.above:
                        p, q = place(self.above[i])
                        world[i] = p + q.apply(move), q * r
                    else:
                        world[i] = move, r
                return world[i]
            got = [place(b) for b in self.bones]
            turns.append((Rotation.concatenate([r for _, r in got]) * self.rest_turns.inv()).as_quat())
            shifts.append(got[0][0] - self.rest[0])
        return np.stack(turns), np.stack(shifts)


def _wall(rest: np.ndarray, aim: np.ndarray, turn_head: float, breaths: int = 90):
    """Back flat to a wall, the pistol held up in front of the chest in both
    hands, the head turned toward ``turn_head`` degrees (left is positive)."""
    tall = rest[INDEX["Head"]][1] - min(rest[INDEX["LeftToes"]][1], rest[INDEX["RightToes"]][1])
    held = Pose(rest, aim)
    grip, places = Rotation.from_quat(held.turns), held.places()
    right, left = INDEX["RightHand"], INDEX["LeftHand"]
    lift = Rotation.from_euler("x", -74, degrees=True)
    pose = Pose(rest)
    for side in ("Left", "Right"):
        for bone, by in (("UpperLeg", -7), ("LowerLeg", 13), ("Foot", -6)):
            pose.turn(side + bone, Rotation.from_euler("x", by, degrees=True))
    chest = pose.places()[INDEX["UpperChest"]]
    hold = np.array((0.0, chest[1] + 0.045 * tall, chest[2] + 0.17 * tall))
    for side, hand in (("Right", right), ("Left", left)):
        pose.reach(side, hold + lift.apply(places[hand] - places[right]), (0.45 * (1 if side == "Left" else -1), -1.0, 0.1))
        for bone in range(COUNT):
            if NAMES[bone].startswith(side) and (bone == hand or NAMES[bone][-1].isdigit()):
                pose.turns[bone] = (lift * grip[bone]).as_quat()
    pose.turn("Neck", Rotation.from_euler("y", turn_head * 0.45, degrees=True))
    pose.turn("Head", Rotation.from_euler("y", turn_head * 0.55, degrees=True))
    down = min(pose.places()[INDEX[s + "Toes"]][1] - rest[INDEX[s + "Toes"]][1] for s in ("Left", "Right"))
    turns, shifts = [], []
    for f in range(breaths + 1):
        one = Pose(rest, pose.turns)
        one.turn("UpperChest", Rotation.from_euler("x", -0.9 * np.sin(2 * np.pi * f / breaths), degrees=True))
        turns.append(one.turns)
        shifts.append((0.0, -down, 0.0))
    return np.stack(turns), np.array(shifts)


def main(argv) -> int:
    lib = Library(argv[0])
    # Stand the recorded body with its soles on y = 0 and its hips at x = z = 0.
    floor = min(lib.rest[INDEX[s + "Toes"]][1] for s in ("Left", "Right"))
    tall = lib.rest[0][1] - floor
    out = {"rest": lib.rest.astype(np.float32), "fps": np.int32(FPS)}
    moves = {}
    for name, clips in CLIPS.items():
        parts = [lib.clip(c) for c in clips]
        moves[name] = tuple(np.concatenate([p[i] for p in parts]) for i in (0, 1))
    aim = moves["Aim"][0][0]
    for name, angle in (("Cover", 0), ("CoverLeft", 62), ("CoverRight", -62)):
        moves[name] = _wall(lib.rest, aim, angle)
    for name, (turns, shifts) in moves.items():
        out[name + ".turns"] = np.round(turns * 32767).astype(np.int16)
        out[name + ".shift"] = (shifts / tall).astype(np.float32)
    target = Path(__file__).with_name("moves.npz")
    np.savez_compressed(target, **out)
    print(target, target.stat().st_size, {n: len(m[0]) for n, m in moves.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
