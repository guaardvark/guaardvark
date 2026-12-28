"""Moves for 3D figures: the fit, the refusals, the file written, and the 3D page's route."""
from __future__ import annotations

import contextlib
import json
import types

import numpy as np
import pytest
from flask import Flask
from scipy.spatial.transform import Rotation

from backend.services import image_to_3d, tool_jobs
from backend.services.figure_moves import fit, mesh, runner
from backend.services.figure_moves.pose import Pose
from backend.services.figure_moves.skeleton import INDEX, NAMES, PARENTS


def _figure(height=1.0, arms_down=50.0):
    """The library's own skeleton at another size, arms lowered as a model's are."""
    pose = Pose(fit.library()["rest"])
    for side, sign in (("Left", -1), ("Right", 1)):
        pose.turn(side + "UpperArm", Rotation.from_euler("z", sign * arms_down, degrees=True))
    rest = pose.places()
    rest[:, 1] -= rest[:, 1].min()
    return rest * height / rest[:, 1].max()


def _body(rest):
    """A small box around every joint: vertices, faces and one-bone weights."""
    corners = np.array([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * 0.004
    box = np.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])
    vertices = np.concatenate([corners + p for p in rest])
    faces = np.concatenate([box + 8 * i for i in range(len(rest))])
    weights = np.repeat(np.eye(len(rest), dtype=np.float32), 8, axis=0)
    return vertices, faces, weights


def test_every_move_keeps_the_soles_on_the_floor():
    rest = _figure(height=1.7)
    moves = fit.fit_moves(rest, 0.0, names={"Idle", "Walk", "Crouch", "Aim", "Cover"})
    soles = [INDEX[s + n] for s in ("Left", "Right") for n in ("Foot", "Toes")]
    for name, (turns, hips) in moves.items():
        assert np.allclose(np.linalg.norm(turns, axis=-1), 1, atol=1e-6)
        lowest = []
        for frame in range(0, len(turns), 7):
            world = [None] * len(rest)
            at = np.empty_like(rest)
            for bone, parent in enumerate(PARENTS):
                own = Rotation.from_quat(turns[frame, bone])
                world[bone] = own if parent < 0 else world[parent] * own
                at[bone] = hips[frame] if parent < 0 else at[parent] + world[parent].apply(rest[bone] - rest[parent])
            lowest.append(min(at[i][1] - rest[i][1] for i in soles))
        assert -0.03 < min(lowest) < 0.05, name


def test_a_standing_figure_passes_and_others_are_told_why():
    rest = _figure()
    vertices, faces, weights = _body(rest)
    fit.check_figure(rest, vertices, faces, weights)
    with pytest.raises(fit.NotAFigure, match="standing person"):
        fit.check_figure(rest * (1, 0.2, 1), vertices, faces, weights)
    hand, hip = INDEX["LeftHand"] * 8, INDEX["LeftUpperLeg"] * 8
    bridge = np.array([(hand + i % 8, hip + i % 8, hand + (i + 1) % 8) for i in range(60)])
    with pytest.raises(fit.NotAFigure, match="left arm"):
        fit.check_figure(rest, vertices, np.concatenate((faces, bridge)), weights)


def test_strongest_keeps_four_joints_that_add_up():
    weights = np.random.default_rng(0).random((50, len(NAMES)), dtype=np.float32)
    joints, kept = fit.strongest(weights)
    assert joints.shape == kept.shape == (50, 4)
    assert (kept.astype(int).sum(1) == 65535).all()
    assert (joints[:, 0] == weights.argmax(1)).all()


def test_the_file_holds_the_skeleton_and_stands_as_the_model_did(tmp_path):
    rest = _figure()
    vertices, faces, weights = _body(rest)
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {}}]}]}
    out = mesh.Writer(gltf, b"")
    prim = gltf["meshes"][0]["primitives"][0]
    prim["attributes"]["POSITION"] = out.add(vertices.astype(np.float32), "VEC3", bounds=True)
    prim["indices"] = out.add(faces.astype(np.uint32).reshape(-1, 1), "SCALAR")
    binary = out.binary()
    parts = mesh.primitives(gltf, binary)
    moves = fit.fit_moves(rest, 0.0, names={"Idle", "Aim"})
    target = tmp_path / "out.glb"
    runner._write(gltf, binary, parts, vertices, weights, rest, np.eye(4), moves, 0.5, target)

    made, body = image_to_3d.read_glb(target)
    stats = image_to_3d.mesh_stats(made)
    assert stats["skinned"] and stats["animated"]
    assert [a["name"] for a in made["animations"]] == list(moves)
    skin = made["skins"][0]
    assert [made["nodes"][i]["name"] for i in skin["joints"]] == list(NAMES)
    bind = mesh.read_accessor(made, body, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    # Standing still, every joint undoes its own bind matrix.
    assert np.allclose(bind[:, :3, 3], -rest, atol=1e-6)
    # The pistol is only there in a move that holds it.
    pistol = next(i for i, n in enumerate(made["nodes"]) if n.get("name") == "Pistol")
    for move in made["animations"]:
        channel = next(c for c in move["channels"] if c["target"]["node"] == pistol)
        size = mesh.read_accessor(made, body, move["samplers"][channel["sampler"]]["output"])
        assert (size[0, 0] == 1) == (move["name"] in fit.HELD)


STEM = "model3d_20260101_000000_abc123"


@pytest.fixture()
def model(tmp_path, monkeypatch):
    monkeypatch.setattr(image_to_3d, "output_dir", lambda: tmp_path)
    image_to_3d.write_glb(tmp_path / f"{STEM}.glb", {"asset": {"version": "2.0"}}, b"")
    (tmp_path / f"{STEM}.json").write_text(json.dumps({"stem": STEM, "files": {"glb": f"{STEM}.glb"}}))
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    monkeypatch.setattr(ComfyUIImageGenerator, "_edit_gpu_session", staticmethod(lambda *a, **k: contextlib.nullcontext()))
    return tmp_path


def _made(source, target, *, lighter=None, device="cuda", should_stop=None):
    target.write_bytes(b"glb")
    if lighter:
        assert lighter[0].is_file()
        lighter[1].write_bytes(b"vc")
    return {"moves": [{"name": "Walk", "seconds": 1.0}], "seconds": 20.0, "device": device, "peak_vram_mib": 2209}


def test_moves_are_recorded_beside_the_model_and_go_with_it(model, monkeypatch):
    monkeypatch.setattr(runner, "add_moves", _made)
    record = image_to_3d.add_moves(STEM)
    assert record["urls"]["glb_moves"].endswith(f"{STEM}_moves.glb")
    assert record["moves"] == [{"name": "Walk", "seconds": 1.0}]
    assert record["sizes"]["glb_moves"] == 3
    assert f"{STEM}_moves.glb" in image_to_3d.delete_result(STEM)
    assert not list(model.iterdir())


def test_the_vertex_color_file_gets_the_moves_too(model, monkeypatch):
    (model / f"{STEM}_vc.glb").write_bytes(b"glb")
    monkeypatch.setattr(runner, "add_moves", _made)
    record = image_to_3d.add_moves(STEM)
    assert record["urls"]["glb_vertexcolor_moves"].endswith(f"{STEM}_vc_moves.glb")
    assert record["sizes"]["glb_vertexcolor_moves"] == 2
    assert not list(model.glob("*.part"))
    image_to_3d.delete_result(STEM)
    assert not list(model.iterdir())


def test_a_card_too_small_for_it_uses_the_processor(model, monkeypatch):
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.job_operation_gate import GpuCapacityError

    def full(*a, **k):
        raise GpuCapacityError("too small")

    monkeypatch.setattr(ComfyUIImageGenerator, "_edit_gpu_session", staticmethod(full))
    monkeypatch.setattr(runner, "add_moves", _made)
    assert image_to_3d.add_moves(STEM)["moves_made"]["device"] == "cpu"


def test_a_refused_model_leaves_nothing_behind(model, monkeypatch):
    def refuse(source, target, **k):
        target.write_bytes(b"half")
        raise fit.NotAFigure("The left arm of this model is joined to the body.")

    monkeypatch.setattr(runner, "add_moves", refuse)
    from backend.tools.image_tools import run_add_moves
    result = run_add_moves(STEM)
    assert not result.success and result.metadata["error_kind"] == "not_a_figure"
    assert "left arm" in result.error
    assert sorted(p.name for p in model.iterdir()) == [f"{STEM}.glb", f"{STEM}.json"]


@pytest.fixture()
def client():
    from backend.api.image_to_3d_api import image_to_3d_bp
    app = Flask(__name__)
    app.register_blueprint(image_to_3d_bp)
    return app.test_client()


def _rows(installed):
    return lambda: {"figure-skeleton": {"id": "figure-skeleton", "installed": installed, "download_gb": 1.05}}


def test_the_route_asks_for_the_install_first(client, model, monkeypatch):
    from backend.api import image_to_3d_api
    monkeypatch.setattr(image_to_3d_api, "_pack_rows", _rows(False))
    resp = client.post(f"/api/image-to-3d/models/{STEM}/moves")
    assert resp.status_code == 409
    error = resp.get_json()["error"]
    assert error["code"] == "MODEL_NOT_INSTALLED"
    assert error["details"]["install"]["id"] == "figure-skeleton"
    assert client.post("/api/image-to-3d/models/none/moves").status_code == 404


def test_the_route_starts_a_job_that_ends_with_the_file(client, model, monkeypatch):
    from backend.api import image_to_3d_api
    monkeypatch.setattr(image_to_3d_api, "_pack_rows", _rows(True))
    monkeypatch.setattr(runner, "add_moves", _made)
    resp = client.post(f"/api/image-to-3d/models/{STEM}/moves")
    assert resp.status_code == 202
    job_id = resp.get_json()["data"]["job_id"]
    snapshot = tool_jobs.wait(job_id, 60)
    assert snapshot["status"] == "done", snapshot
    assert snapshot["result"]["metadata"]["stem"] == STEM
    assert snapshot["result"]["metadata"]["glb_moves_url"].endswith("_moves.glb")
    listed = client.get(f"/api/image-to-3d/models/{STEM}").get_json()["data"]
    assert listed["moves"][0]["name"] == "Walk"


def test_the_job_installs_the_model_first_when_asked(client, model, monkeypatch):
    """The download, its progress and the moves are one job, so nobody has to stay for the second half."""
    from backend.api import batch_image_generation_api, batch_video_generation_api, image_to_3d_api
    from backend.services import image_editing_packs as packs
    monkeypatch.setattr(image_to_3d_api, "_pack_rows", _rows(False))
    monkeypatch.setattr(packs, "require_pack_network", lambda pack_id: None)
    monkeypatch.setattr(runner, "add_moves", _made)
    # Another model is coming down first; then this one, in two reads; then it is there.
    other = {"is_downloading": True, "current_model": "other", "progress": 90}
    ours = {"is_downloading": True, "current_model": "figure-skeleton", "progress": 40}
    states = [other, {"is_downloading": False, "error": "an older download failed"}, ours, ours]
    started, stages = [], []
    monkeypatch.setattr(batch_video_generation_api, "get_video_model_download_state", lambda: states.pop(0))
    monkeypatch.setattr(packs, "pack_installed", lambda pack: not states)
    monkeypatch.setattr(packs, "time", types.SimpleNamespace(
        sleep=lambda s: stages.append([(j.stage, j.progress) for j in tool_jobs._jobs.values()][-1])))

    def start(pack_id):
        started.append(pack_id)
        return types.SimpleNamespace(status_code=200)
    monkeypatch.setattr(batch_image_generation_api, "_start_image_model_download", start)
    resp = client.post(f"/api/image-to-3d/models/{STEM}/moves", json={"install": True})
    assert resp.status_code == 202
    snapshot = tool_jobs.wait(resp.get_json()["data"]["job_id"], 60)
    assert snapshot["status"] == "done", snapshot
    assert started == ["figure-skeleton"]
    assert stages[0] == ("installing", None) and stages[-1] == ("installing", 40.0)
    assert snapshot["stage"] is None and snapshot["progress"] is None


def test_a_download_that_fails_ends_the_job_with_its_reason(model, monkeypatch):
    from backend.api import batch_video_generation_api
    from backend.services import image_editing_packs as packs
    from backend.tools.image_tools import run_add_moves
    states = [{"is_downloading": True, "current_model": "figure-skeleton", "progress": 3},
              {"is_downloading": False, "error": "No room on this disk."}]
    monkeypatch.setattr(batch_video_generation_api, "get_video_model_download_state", lambda: states.pop(0))
    monkeypatch.setattr(packs, "pack_installed", lambda pack: False)
    monkeypatch.setattr(packs, "time", types.SimpleNamespace(sleep=lambda s: None))
    result = run_add_moves(STEM, install="figure-skeleton")
    assert not result.success and result.error == "No room on this disk."
    assert result.metadata["error_kind"] == "model_not_installed"
