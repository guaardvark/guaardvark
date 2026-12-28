"""Give a 3D figure a skeleton and the shipped moves.

    python -m backend.services.figure_moves.runner <model.glb> <out.glb> --weights <checkpoint> [--device cuda] [--lighter <model_vc.glb> <out_vc.glb>]

runs the skeleton network once, then plain numpy, and prints one JSON line:
{"moves", "seconds", "device", "peak_vram_mib"} or {"error", "reason"}.
``add_moves`` starts it as a child process and is what the backend calls.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

MODEL_ID = "figure-skeleton"
# Under a minute on a card; a processor shared with other work can need ten.
TIMEOUT_S = 1800
# Exit code of a model that cannot be given the moves (its JSON says why).
NOT_A_FIGURE = 4


def skeleton_weights() -> Optional[Path]:
    """Path of the installed checkpoint, or None when it is not installed."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_model_installed, resolve_entry_dir
    if not is_model_installed(MODEL_ID):
        return None
    entry = VIDEO_MODEL_REGISTRY[MODEL_ID]
    return resolve_entry_dir(entry) / entry["files"][0]["dst"]


def add_moves(source, target, *, lighter=None, device: str = "cuda", should_stop=None, timeout_s: int = TIMEOUT_S) -> dict:
    """Write ``target``, the model of ``source`` with a skeleton and every move.
    ``lighter`` is a (source, target) pair for the same figure in another file.
    Raises NotAFigure when the model is not a standing person with free arms."""
    from backend.services.figure_moves.fit import NotAFigure
    from backend.services.gpu_resource_policy import RenderStopped
    weights = skeleton_weights()
    if weights is None:
        raise RuntimeError("The skeleton model is not installed.")
    root = Path(__file__).resolve().parents[3]
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    proc = subprocess.Popen([sys.executable, "-m", "backend.services.figure_moves.runner", str(source), str(target),
                             "--weights", str(weights), "--device", device,
                             *(["--lighter", *map(str, lighter)] if lighter else [])],
                            cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ends = time.monotonic() + timeout_s
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=1)
            break
        except subprocess.TimeoutExpired:
            stopped = bool(should_stop and should_stop())
            if stopped or time.monotonic() > ends:
                proc.kill()
                proc.communicate()
                if stopped:
                    raise RenderStopped("stopped while the moves were being made") from None
                raise RuntimeError("Adding moves took too long and was stopped.") from None
    result = next((json.loads(ln) for ln in reversed((stdout or "").splitlines()) if ln.startswith("{")), None)
    if proc.returncode == NOT_A_FIGURE and result:
        raise NotAFigure(result["error"])
    if proc.returncode != 0 or not result:
        raise RuntimeError(f"Adding moves failed: {((stderr or '').strip().splitlines() or ['no output'])[-1]}")
    return result


def _write(gltf, binary, parts, vertices, weights, rest, turn, moves, scale, target) -> None:
    """The skeleton, skin, prop and animations added to the parsed model."""
    import numpy as np

    from backend.services.figure_moves import fit, mesh, prop
    from backend.services.figure_moves.skeleton import BONES, INDEX, PARENTS
    from backend.services.image_to_3d import write_glb

    out = mesh.Writer(gltf, binary)
    nodes = gltf["nodes"]
    base = len(nodes)
    for bone, (name, _) in enumerate(BONES):
        above = rest[PARENTS[bone]] if PARENTS[bone] >= 0 else 0
        nodes.append({"name": name, "translation": (rest[bone] - above).tolist(),
                      "children": [base + c for c, p in enumerate(PARENTS) if p == bone]})
        if not nodes[-1]["children"]:
            del nodes[-1]["children"]
    place, hold = fit.grip(rest)
    pistol = len(nodes)
    small = [1e-4] * 3
    nodes.append({"name": "Pistol", "mesh": prop.add_prop(out, scale), "translation": place.tolist(),
                  "rotation": hold.tolist(), "scale": small})
    nodes[base + INDEX["RightHand"]].setdefault("children", []).append(pistol)
    gltf["scenes"][gltf.get("scene", 0)]["nodes"].append(base)

    at, skins = 0, {}
    for part in parts:
        count, node, prim = len(part["vertices"]), part["node"], part["primitive"]
        joints, kept = fit.strongest(weights[at:at + count])
        prim["attributes"]["JOINTS_0"] = out.add(joints, "VEC4", target=mesh.ARRAY_BUFFER)
        prim["attributes"]["WEIGHTS_0"] = out.add(kept, "VEC4", target=mesh.ARRAY_BUFFER, normalized=True)
        at += count
        if node not in skins:
            # A skinned mesh ignores its node's own transform, so the bind
            # matrices carry it, and the turn that faces the figure forward.
            bind = np.tile(np.eye(4), (len(rest), 1, 1))
            bind[:, :3, 3] = -rest
            bind = (bind @ turn @ part["world"]).transpose(0, 2, 1)
            skins[node] = len(gltf.setdefault("skins", []))
            gltf["skins"].append({"joints": list(range(base, base + len(rest))), "skeleton": base,
                                  "inverseBindMatrices": out.add(bind.astype(np.float32).reshape(-1, 16), "MAT4")})
            nodes[node]["skin"] = skins[node]

    fps = fit.library()["fps"]
    clocks: dict = {}
    sizes = {on: out.add(np.array([[1.0 if on else 1e-4] * 3] * 2, np.float32), "VEC3") for on in (True, False)}
    for name, (turns, hips) in moves.items():
        frames = len(turns)
        if frames not in clocks:
            times = (np.arange(frames) / fps).astype(np.float32)[:, None]
            clocks[frames] = out.add(times, "SCALAR", bounds=True), out.add(times[[0, -1]], "SCALAR", bounds=True)
        clock, ends = clocks[frames]
        samplers = [{"input": clock, "output": out.add(hips.astype(np.float32), "VEC3")}]
        channels = [{"sampler": 0, "target": {"node": base, "path": "translation"}}]
        for bone in range(len(rest)):
            samplers.append({"input": clock, "output": out.add(turns[:, bone].astype(np.float32), "VEC4")})
            channels.append({"sampler": len(samplers) - 1, "target": {"node": base + bone, "path": "rotation"}})
        # Every move says whether the prop shows, so it never stays from the one before.
        samplers.append({"input": ends, "output": sizes[name in fit.HELD], "interpolation": "STEP"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": pistol, "path": "scale"}})
        gltf.setdefault("animations", []).append({"name": name, "samplers": samplers, "channels": channels})
    write_glb(target, gltf, out.binary())


def _open(source):
    """The parsed file, its binary, its parts, and all their vertices and faces."""
    import numpy as np

    from backend.services.figure_moves import fit, mesh
    from backend.services.image_to_3d import read_glb
    gltf, binary = read_glb(source)
    if gltf.get("skins") or gltf.get("animations"):
        raise fit.NotAFigure("This model already has a skeleton of its own.")
    parts = mesh.primitives(gltf, binary)
    if not parts:
        raise fit.NotAFigure("This model has no surface to put a skeleton in.")
    starts = np.cumsum([0] + [len(p["vertices"]) for p in parts])
    return (gltf, binary, parts, np.concatenate([p["vertices"] for p in parts]),
            np.concatenate([p["faces"] + s for p, s in zip(parts, starts)]))


def make(source: str, target: str, weights_path: str, device: str, lighter=None) -> dict:
    import numpy as np
    import torch

    from backend.services.figure_moves import fit, mesh
    from backend.services.figure_moves.skeleton import PARENTS
    from backend.services.figure_moves.skin_tokens import TokenRig

    began = time.monotonic()
    if device == "cuda" and not torch.cuda.is_available():
        device = "mps" if torch.backends.mps.is_available() else "cpu"
    gltf, binary, parts, vertices, faces = _open(source)

    # The network's cube: [-1, 1], up is Z and the figure faces -Y.
    low, high = vertices.min(0), vertices.max(0)
    middle, half = (low + high) / 2, float((high - low).max()) / 2
    points, normals = mesh.sample((vertices - middle) / half, faces)
    flip = np.array(((1, 0, 0), (0, 0, -1), (0, 1, 0)), float)
    network = TokenRig.load(weights_path, device)
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    if device == "cpu":
        # Threads that wait on each other for a busy core make every step slower.
        torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))
    # A processor spends most of its time copying memory between guesses; it follows one.
    joints, sampled = network.rig(points @ flip.T, normals @ flip.T, PARENTS, beams=1 if device == "cpu" else 4)
    peak = int(torch.cuda.max_memory_allocated() / 2**20) if device == "cuda" else 0
    del network
    joints = joints.astype(float) @ flip

    def weigh(vertices, faces):
        return fit.vertex_weights(points, normals, sampled, (vertices - middle) / half, faces, mesh.normals_of(vertices, faces)[0])

    weights = weigh(vertices, faces)
    rest = joints * half + middle
    fit.check_figure(rest, vertices, faces, weights)

    angle = fit.facing(rest)
    turn = np.eye(4)
    turn[0, 0] = turn[2, 2] = np.cos(-angle)
    turn[0, 2], turn[2, 0] = np.sin(-angle), -np.sin(-angle)
    rest = rest @ turn[:3, :3].T
    moves = fit.fit_moves(rest, float(low[1]))
    scale = float(rest[0][1] - low[1])
    _write(gltf, binary, parts, vertices, weights, rest, turn, moves, scale, target)
    if lighter:
        gltf, binary, parts, vertices, faces = _open(lighter[0])
        _write(gltf, binary, parts, vertices, weigh(vertices, faces), rest, turn, moves, scale, lighter[1])
    return {"moves": [{"name": n, "seconds": round((len(t) - 1) / fit.library()["fps"], 2)} for n, (t, _) in moves.items()],
            "bones": len(rest), "turned_deg": round(float(np.degrees(angle)), 1),
            "seconds": round(time.monotonic() - began, 1), "device": device, "peak_vram_mib": peak}


def main(argv=None) -> int:
    import argparse

    from backend.services.figure_moves.fit import NotAFigure
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("target")
    ap.add_argument("--weights", required=True)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--lighter", nargs=2, metavar=("SOURCE", "TARGET"))
    args = ap.parse_args(argv)
    try:
        print(json.dumps(make(args.source, args.target, args.weights, args.device, args.lighter)))
    except NotAFigure as e:
        print(json.dumps({"error": str(e), "reason": "not_a_figure"}))
        return NOT_A_FIGURE
    return 0


if __name__ == "__main__":
    sys.exit(main())
