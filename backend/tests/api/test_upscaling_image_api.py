"""Tests for the image-upscale proxy routes.

Covers the staging rules for uploaded images (nothing the caller sends reaches
the filesystem as a path), the containment of the output route, and the payload
the proxy hands to the plugin.
"""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path

import pytest
from flask import Flask

import backend.api.upscaling_api as m
from backend.api.upscaling_api import _contained_file


# ---- _contained_file -------------------------------------------------------
def test_contained_file_accepts_plain_name(tmp_path):
    (tmp_path / "still_upscaled.png").write_bytes(b"\x89PNG")
    assert _contained_file(tmp_path, "still_upscaled.png") is not None


@pytest.mark.parametrize("bad", ["", ".", "..", "../x", "a/b", "a\\b", "/etc/passwd", "x\x00y"])
def test_contained_file_rejects_escapes(tmp_path, bad):
    assert _contained_file(tmp_path, bad) is None


def test_contained_file_rejects_symlink_escape(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    images = tmp_path / "images"
    images.mkdir()
    os.symlink(outside, images / "link.png")
    assert _contained_file(images, "link.png") is None


# ---- routes ----------------------------------------------------------------
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_get_upload_dir", lambda: tmp_path)
    # Sources and results stay under the output folders; here that is tmp_path.
    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    # Never start the real plugin or book the real GPU from a test.
    monkeypatch.setattr(m, "_start_upscaling_for_job", lambda: None)
    monkeypatch.setattr(m, "_gpu_turn", lambda _model: contextlib.nullcontext())
    monkeypatch.setenv(m.upscale_supervisor.ENV, "0")
    (tmp_path / "secret.txt").write_text("TOPSECRET-CONTENT-7731")

    app = Flask(__name__)
    app.register_blueprint(m.upscaling_bp)
    return app.test_client(), tmp_path


def _png(name="shot.png"):
    return (io.BytesIO(b"\x89PNG\r\n\x1a\n"), name)


def test_single_upscale_stages_upload_and_returns_output_url(client, monkeypatch):
    c, root = client
    captured = {}

    def fake_post(path, payload, timeout=None):
        captured["path"] = path
        captured["payload"] = payload
        Path(payload["output_path"]).write_bytes(b"\x89PNG")
        return {"status": "completed", "output_path": payload["output_path"]}, 200

    monkeypatch.setattr(m, "_proxy_post", fake_post)

    resp = c.post(
        "/api/upscaling/upscale/image",
        data={"file": _png(), "model": "4x-UltraSharp", "scale": "2"},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    body = resp.get_json()["data"]
    assert body["url"] == f"/api/upscaling/output/image/{body['output_file']}"

    assert captured["path"] == "/upscale/image"
    payload = captured["payload"]
    assert payload["model"] == "4x-UltraSharp"
    assert payload["scale"] == 2.0
    # Both sides of the job stay inside the plugin's own directories.
    assert Path(payload["input_path"]).parent == (root / "input" / "images")
    assert Path(payload["output_path"]).parent == (root / "output" / "images")


def test_single_upscale_rejects_non_image(client):
    c, _ = client
    resp = c.post(
        "/api/upscaling/upscale/image",
        data={"file": (io.BytesIO(b"MZ"), "payload.exe")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400


def test_upload_name_cannot_traverse(client, monkeypatch):
    c, root = client
    monkeypatch.setattr(
        m, "_proxy_post",
        lambda path, payload, timeout=None: ({"status": "completed"}, 200),
    )
    resp = c.post(
        "/api/upscaling/upscale/image",
        data={"file": (io.BytesIO(b"\x89PNG"), "../../secret.png")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    staged = list((root / "input" / "images").iterdir())
    assert len(staged) == 1
    assert staged[0].parent == (root / "input" / "images")
    assert (root / "secret.txt").read_text() == "TOPSECRET-CONTENT-7731"


def test_batch_upscale_submits_one_job_for_every_file(client, monkeypatch):
    c, root = client
    captured = {}

    def fake_post(path, payload, timeout=None):
        captured["path"] = path
        captured["payload"] = payload
        return {"job_id": "abc123", "status": "pending"}, 202

    monkeypatch.setattr(m, "_proxy_post", fake_post)

    resp = c.post(
        "/api/upscaling/upscale/images",
        data={"files": [_png("a.png"), _png("b.jpg")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["queued"] == 2

    assert captured["path"] == "/upscale/images"
    payload = captured["payload"]
    assert len(payload["inputs"]) == 2
    assert payload["output_dir"] == str(root / "output" / "images")


def test_batch_upscale_reports_rejected_files(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(
        m, "_proxy_post",
        lambda path, payload, timeout=None: ({"job_id": "abc123"}, 202),
    )
    resp = c.post(
        "/api/upscaling/upscale/images",
        data={"files": [_png("a.png"), (io.BytesIO(b"MZ"), "payload.exe")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["queued"] == 1
    assert len(data["rejected"]) == 1


def test_batch_upscale_without_usable_files_is_rejected(client):
    c, _ = client
    resp = c.post(
        "/api/upscaling/upscale/images",
        data={"files": [(io.BytesIO(b"MZ"), "payload.exe")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400


_REFUSAL = (
    "Upscaling model 'HAT-L_SRx4' is not installed. Install it from the Upscaling "
    "page (Manage Upscaling Models), then try again."
)


def test_video_submit_relays_the_plugins_refusal(client, monkeypatch):
    """FastAPI puts the refusal under ``detail``; the caller must still read it."""
    c, root = client
    monkeypatch.setattr(m, "_proxy_post", lambda path, payload, timeout=None: ({"detail": _REFUSAL}, 409))

    resp = c.post("/api/upscaling/upscale/video", json={"input_path": str(root / "videos" / "clip.mp4")})

    assert resp.status_code == 409
    assert resp.get_json()["error"]["message"] == _REFUSAL


def test_video_upload_relays_the_plugins_refusal(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(m, "_proxy_post", lambda path, payload, timeout=None: ({"detail": _REFUSAL}, 409))

    resp = c.post(
        "/api/upscaling/upload",
        data={"file": (io.BytesIO(b"\x00\x00\x00\x18ftypmp42"), "clip.mp4")},
        content_type="multipart/form-data",
    )

    assert resp.status_code == 409
    assert resp.get_json()["error"]["message"] == _REFUSAL


def test_serve_image_output_is_contained(client):
    c, root = client
    out = root / "output" / "images"
    out.mkdir(parents=True)
    (out / "ok.png").write_bytes(b"\x89PNG")

    assert c.get("/api/upscaling/output/image/ok.png").status_code == 200
    escape = c.get("/api/upscaling/output/image/..%252F..%252Fsecret.txt")
    assert escape.status_code == 404
    assert b"TOPSECRET-CONTENT-7731" not in escape.data


# ---- one picture that waits its turn, and what it lacks --------------------
def _wait(**more):
    return {"wait_s": 60.0, "on_wait": lambda reason: None, "should_stop": lambda: False, **more}


def test_a_picture_waits_behind_the_services_own_job(monkeypatch, tmp_path):
    """A watch-folder job holds another model; the picture is sent again once it is through."""
    answers = [({"detail": "A queued upscale job is using 4x-UltraSharp"}, 409), ({"status": "completed"}, 200)]
    heard, began = [], []
    monkeypatch.setattr(m, "_gpu_turn", lambda model, **wait: contextlib.nullcontext())
    monkeypatch.setattr(m, "_why_not_started", lambda: None)
    monkeypatch.setattr(m, "_proxy_get", lambda path, **k: ({"running_job": "watch1"}, 200))
    monkeypatch.setattr(m, "_proxy_post", lambda path, payload, timeout=None: answers.pop(0))
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    m.upscale_picture(tmp_path / "a.png", tmp_path / "b.png", {"model": "x"}, wait=_wait(on_wait=heard.append),
                      begun=lambda: began.append(1))
    assert not answers and len(heard) == 1 and len(began) == 2


def test_a_refusal_is_not_waited_out(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "_gpu_turn", lambda model, **wait: contextlib.nullcontext())
    monkeypatch.setattr(m, "_why_not_started", lambda: None)
    monkeypatch.setattr(m, "_proxy_get", lambda path, **k: ({"running_job": None}, 200))
    monkeypatch.setattr(m, "_proxy_post", lambda path, payload, timeout=None: ({"detail": _REFUSAL}, 409))
    for wait in (None, _wait()):
        with pytest.raises(m.PictureNotUpscaled) as refused:
            m.upscale_picture(tmp_path / "a.png", tmp_path / "b.png", {}, wait=wait)
        assert refused.value.message == _REFUSAL and refused.value.status == 409


@pytest.fixture
def lacking(monkeypatch):
    """A stopped service with neither its model nor Face Enhancement's weights, which installs what it is asked."""
    listing = {"downloaded": [], "available": [{"name": "four", "scale": 4, "size_mb": 9}], "default_model": "four",
               "face_enhance": {"name": "faces", "supported": True, "installed": False, "size_mb": 5, "licenses": []}}
    state = {"up": False, "asked": [], "progress": [], "cancelled": False}
    monkeypatch.setattr(m, "_upscaling_up", lambda: state["up"])
    monkeypatch.setattr(m, "_why_not_started", lambda: state.update(up=True))
    monkeypatch.setattr(m, "models_listing", lambda: (listing, state["up"]))
    monkeypatch.setattr("backend.utils.network_access.get_mode", lambda: "internet")
    monkeypatch.setattr(m.time, "sleep", lambda s: None)

    def download(path, body):
        state["asked"].append(body["model"])
        state["progress"] = [10, 60]
        return {"status": "started"}, 202

    def status(path, **k):
        if state["cancelled"]:
            return {"is_downloading": False, "status": "cancelled"}, 200
        if state["progress"]:
            return {"is_downloading": True, "progress": state["progress"].pop(0)}, 200
        return {"is_downloading": False, "status": "completed"}, 200

    monkeypatch.setattr(m, "_proxy_post_download", download)
    monkeypatch.setattr(m, "_proxy_get", status)
    monkeypatch.setattr(m, "_proxy_post", lambda path, body: state.update(cancelled=path.endswith("/cancel")) or ({}, 200))
    return state


def test_a_press_starts_the_service_and_fetches_what_is_missing(lacking):
    steps = []
    m.make_ready({"face_enhance": True}, note=lambda *step: steps.append(step), should_stop=lambda: False)
    assert steps[0] == ("starting", None, None)
    assert lacking["asked"] == ["four", "faces"]
    assert [s for s in steps if s[1] == "four"] == [("installing", "four", p) for p in (0, 10, 60)]


def test_a_stop_ends_the_download(lacking):
    from backend.services.gpu_resource_policy import RenderStopped
    steps = []
    with pytest.raises(RenderStopped):
        m.make_ready({}, note=lambda *step: steps.append(step), should_stop=lambda: len(steps) > 2)
    assert lacking["cancelled"] and lacking["asked"] == ["four"]


def test_the_models_are_listed_while_the_service_is_stopped(monkeypatch, tmp_path):
    """The same rows and the same pick the service gives, from its catalog and the models folder."""
    from backend.services import model_library
    monkeypatch.setattr(model_library, "UPSCALING_MODELS_DIR", tmp_path)
    monkeypatch.setattr(m, "_proxy_get", lambda path, **k: ({"error": "not running"}, 503))
    listing, up = m.models_listing()
    assert not up and not listing["downloaded"] and listing["request_default"] is None
    assert listing["default_model"] == "4x_foolhardy_Remacri"
    assert m.missing_for({}, listing) == [{"name": "4x_foolhardy_Remacri", "size_mb": 67}]
    # A file of the published size stands in for a whole model; one dropped in by hand is listed too.
    sizes = {r["name"]: r["size_bytes"] for r in model_library._upscaling_catalog().MODEL_REGISTRY}
    for name, size in (("realesr-general-x4v3", sizes["realesr-general-x4v3"]), ("my-own", 2_000_000)):
        with open(tmp_path / f"{name}.pth", "wb") as f:
            f.write(b"\x80\x02")
            f.truncate(size)
    listing, _up = m.models_listing()
    assert {(r["name"], r["scale"]) for r in listing["downloaded"]} == {("realesr-general-x4v3", 4), ("my-own", None)}
    assert listing["request_default"] == "realesr-general-x4v3" and m.missing_for({}, listing) == []


@pytest.mark.parametrize("reason, says", [
    ("GPU held by video_render:upscale:up_1", "an upscale is under way"),
    ("GPU cooling down — try again in 5.0s", "it is being cleared after the last job"),
    ("Not enough free VRAM for upscale:single_1: need ~2431MB (est 800 + 1631)", "something else is using its memory"),
])
def test_what_a_picture_waits_for_is_said_in_words(monkeypatch, reason, says):
    from backend.services import gpu_resource_policy, upscale_supervisor

    @contextlib.contextmanager
    def waits_once(kind, op_id, *, on_wait, **_kw):
        on_wait(reason)
        yield True

    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", waits_once)
    monkeypatch.setattr(upscale_supervisor.UpscaleSupervisor, "_restore", lambda self: None)
    supervisor, heard = upscale_supervisor.UpscaleSupervisor(), []
    monkeypatch.setattr(supervisor, "resolve", lambda model: ("x", 800, None))
    with supervisor.single_gpu_turn("x", wait_s=60, on_wait=heard.append):
        assert heard == [says]
    # Without a listener the turn is taken as before.
    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", lambda *a, on_wait, **k: contextlib.nullcontext(heard.append(on_wait)))
    with supervisor.single_gpu_turn("x"):
        assert heard[-1] is None
