"""Background model installs (service/downloads.py) against a local HTTP server.

The server stands in for the registry hosts: each test points a registry entry
at it, so nothing leaves the machine. A gate lets a test hold a body half-sent
and read the status mid-download.
"""
import io
import os
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import service.model_manager as mm_module
from service.downloads import DownloadBusy, ModelDownloads
from service.model_manager import ModelManager


def _zip_checkpoint(size: int = 300_000) -> bytes:
    """A whole zip archive, the container torch.save writes. Stored, not
    compressed, so the body is about ``size`` bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("archive/data.pkl", b"\x80\x02}q\x00.")
        z.writestr("archive/data/0", os.urandom(size))
    return buf.getvalue()


class _Files:
    """What the fake server answers, by path."""

    def __init__(self):
        self.bodies = {}
        # path -> Content-Length to claim instead of the body's own length
        self.claimed = {}
        # path -> Event the second half of the body waits for
        self.gates = {}
        self.requests = []


class _Handler(BaseHTTPRequestHandler):
    files: _Files = None

    def log_message(self, *_args):
        pass

    def do_GET(self):
        files = self.files
        files.requests.append(self.path)
        body = files.bodies.get(self.path)
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(files.claimed.get(self.path, len(body))))
        self.end_headers()
        gate = files.gates.get(self.path)
        if gate is None:
            self.wfile.write(body)
            return
        half = len(body) // 2
        self.wfile.write(body[:half])
        self.wfile.flush()
        gate.wait(10)
        try:
            self.wfile.write(body[half:])
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture
def server():
    files = _Files()
    handler = type("Handler", (_Handler,), {"files": files})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    files.base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield files
    for gate in files.gates.values():
        gate.set()
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def registry(monkeypatch, server):
    """One registry model, "tiny", served by the fake server."""
    body = _zip_checkpoint()
    server.bodies["/tiny.pth"] = body
    entry = {
        "name": "tiny",
        "scale": 4,
        "size_mb": 1,
        "size_bytes": len(body),
        "url": f"{server.base}/tiny.pth",
    }
    monkeypatch.setattr(mm_module, "MODEL_REGISTRY", [entry])
    # Small reads, so a half-sent body shows as progress.
    monkeypatch.setattr(mm_module, "FETCH_CHUNK", 16 * 1024)
    monkeypatch.setattr(mm_module, "FETCH_TIMEOUT_S", 5)
    return entry


@pytest.fixture
def downloads(tmp_path):
    manager = ModelManager(models_dir=str(tmp_path / "models"), precision="fp32", compile_enabled=False)
    runner = ModelDownloads(manager)
    yield manager, runner
    runner.cancel()
    runner.wait(10)


def _wait_for(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_an_install_reports_progress_then_completes(server, registry, downloads, tmp_path):
    manager, runner = downloads
    gate = server.gates["/tiny.pth"] = threading.Event()
    total = registry["size_bytes"]

    started = runner.start("tiny")
    assert started == {"status": "started", "model": "tiny", "total_bytes": total}

    assert _wait_for(lambda: runner.status()["downloaded_bytes"] >= total // 2 - 16 * 1024)
    mid = runner.status()
    assert mid["is_downloading"] is True
    assert mid["status"] == "downloading"
    assert mid["current_model"] == "tiny"
    assert mid["current_file"] == "tiny.pth"
    assert mid["total_bytes"] == total
    assert 0 < mid["downloaded_bytes"] < total
    assert 0 < mid["progress"] < 100
    # Not under its final name until the whole file is in and checked.
    assert not manager.is_downloaded("tiny")
    assert os.path.exists(tmp_path / "models" / "tiny.pth.part")

    gate.set()
    assert runner.wait(10)
    done = runner.status()
    assert done["is_downloading"] is False
    assert done["status"] == "completed"
    assert done["progress"] == 100
    assert done["downloaded_bytes"] == done["total_bytes"] == total
    assert done["error"] is None
    assert manager.is_downloaded("tiny")
    assert sorted(os.listdir(tmp_path / "models")) == ["tiny.pth"]


def test_a_second_install_is_refused_while_one_runs(server, registry, downloads):
    _manager, runner = downloads
    gate = server.gates["/tiny.pth"] = threading.Event()
    runner.start("tiny")
    assert _wait_for(lambda: runner.status()["downloaded_bytes"] > 0)

    with pytest.raises(DownloadBusy, match="tiny"):
        runner.start("tiny")
    assert server.requests == ["/tiny.pth"]

    gate.set()
    assert runner.wait(10)
    assert runner.status()["status"] == "completed"


def test_an_installed_model_is_not_fetched_again(server, registry, downloads):
    manager, runner = downloads
    runner.start("tiny")
    assert runner.wait(10)
    assert runner.start("tiny") == {"already_installed": True, "model": "tiny"}
    assert server.requests == ["/tiny.pth"]


def test_an_unknown_model_is_refused(registry, downloads):
    _manager, runner = downloads
    with pytest.raises(ValueError, match="Unknown model"):
        runner.start("not-in-the-registry")
    assert runner.status()["status"] == "idle"


def test_cancel_stops_the_install_and_keeps_nothing(server, registry, downloads, tmp_path):
    manager, runner = downloads
    gate = server.gates["/tiny.pth"] = threading.Event()
    runner.start("tiny")
    assert _wait_for(lambda: runner.status()["downloaded_bytes"] > 0)

    assert runner.cancel() is True
    gate.set()
    assert runner.wait(10)

    status = runner.status()
    assert status["status"] == "cancelled"
    assert status["is_downloading"] is False
    assert not manager.is_downloaded("tiny")
    assert os.listdir(tmp_path / "models") == []
    assert runner.cancel() is False


def test_a_server_error_fails_the_install(server, registry, downloads, tmp_path):
    manager, runner = downloads
    del server.bodies["/tiny.pth"]
    runner.start("tiny")
    assert runner.wait(10)

    status = runner.status()
    assert status["status"] == "failed"
    assert status["is_downloading"] is False
    assert "HTTP 404" in status["error"]
    assert os.listdir(tmp_path / "models") == []
    # The service takes the next install.
    server.bodies["/tiny.pth"] = _zip_checkpoint()
    runner.start("tiny")
    assert runner.wait(10)
    assert runner.status()["status"] == "completed"


def test_a_body_shorter_than_its_content_length_is_not_kept(server, registry, downloads, tmp_path):
    manager, runner = downloads
    server.claimed["/tiny.pth"] = registry["size_bytes"] + 4096
    runner.start("tiny")
    assert runner.wait(20)

    status = runner.status()
    assert status["status"] == "failed"
    assert status["error"].startswith("truncated")
    assert not manager.is_downloaded("tiny")
    assert os.listdir(tmp_path / "models") == []


def test_a_file_that_fails_the_model_check_is_not_kept(server, registry, downloads, tmp_path):
    """A zip with its end record cut off arrives whole by Content-Length but
    is not a whole checkpoint."""
    manager, runner = downloads
    server.bodies["/tiny.pth"] = _zip_checkpoint()[:-30]
    runner.start("tiny")
    assert runner.wait(10)

    status = runner.status()
    assert status["status"] == "failed"
    assert "tiny.pth is not a whole model file" in status["error"]
    assert not manager.is_downloaded("tiny")
    assert os.listdir(tmp_path / "models") == []


def test_a_legacy_pickle_shorter_than_its_published_size_is_not_kept(server, registry, downloads, tmp_path):
    """A non-zip .pth has no length of its own; the registry's published size
    decides, as it does for a copy already on disk."""
    manager, runner = downloads
    server.bodies["/tiny.pth"] = b"\x80\x02\x8a\nlegacy front part"
    runner.start("tiny")
    assert runner.wait(10)

    status = runner.status()
    assert status["status"] == "failed"
    assert "truncated" in status["error"]
    assert os.listdir(tmp_path / "models") == []


def test_face_enhancement_installs_every_missing_file(server, downloads, monkeypatch, tmp_path):
    _manager, runner = downloads
    face_dir = tmp_path / "face_enhance"
    bodies = {name: _zip_checkpoint(50_000 + i * 1000) for i, name in enumerate(
        ("GFPGANv1.4.pth", "detection_Resnet50_Final.pth", "parsing_parsenet.pth"))}
    specs = []
    for name, body in bodies.items():
        server.bodies[f"/{name}"] = body
        spec = {"file": name, "size_mb": 1, "url": f"{server.base}/{name}"}
        if name != "GFPGANv1.4.pth":
            spec["size_bytes"] = len(body)
        specs.append(spec)
    monkeypatch.setattr(mm_module, "FACE_ENHANCE_FILES", specs)
    monkeypatch.setattr(mm_module, "FACE_ENHANCE_DIR", face_dir)
    # facexlib's own weights folder on this machine must not count as installed.
    monkeypatch.setattr(mm_module, "_package_dir", lambda _package: None)

    seen_files = set()
    runner.start(mm_module.FACE_ENHANCE_MODEL)
    while not runner.wait(0.005):
        current = runner.status()["current_file"]
        if current:
            seen_files.add(current)

    status = runner.status()
    assert status["status"] == "completed", status
    assert status["current_model"] == "GFPGANv1.4"
    assert status["total_bytes"] == sum(len(b) for b in bodies.values())
    assert sorted(os.listdir(face_dir)) == sorted(bodies)
    assert mm_module.face_enhance_missing() == []
    assert seen_files <= set(bodies)
    assert server.requests == [f"/{name}" for name in bodies]


def test_the_routes_start_report_refuse_and_cancel(server, registry, downloads, monkeypatch):
    """POST /models/download answers at once; the status route follows it; a
    second start is a 409; cancel stops it. All behind the service's token."""
    from fastapi.testclient import TestClient

    import service.app as app_module
    from service.auth import auth_token

    manager, runner = downloads
    gate = server.gates["/tiny.pth"] = threading.Event()
    auth = {"Authorization": f"Bearer {auth_token()}"}
    with TestClient(app_module.app, base_url="http://127.0.0.1:8202") as client:
        monkeypatch.setattr(app_module, "_model_manager", manager)
        monkeypatch.setattr(app_module, "_downloads", runner)

        assert client.get("/models/download/status").status_code == 401
        assert client.post("/models/download", json={"model": "tiny"}).status_code == 401

        resp = client.post("/models/download", json={"model": "tiny"}, headers=auth)
        assert resp.status_code == 202
        assert resp.json()["status"] == "started"

        assert _wait_for(lambda: client.get("/models/download/status", headers=auth).json()["downloaded_bytes"] > 0)
        status = client.get("/models/download/status", headers=auth).json()
        assert status["is_downloading"] is True and status["current_model"] == "tiny"

        again = client.post("/models/download", json={"model": "tiny"}, headers=auth)
        assert again.status_code == 409
        assert "Already downloading: tiny" in again.json()["detail"]

        unknown = client.post("/models/download", json={"model": "nope"}, headers=auth)
        assert unknown.status_code == 409  # busy is checked first

        assert client.post("/models/download/cancel", headers=auth).json() == {"cancelled": True}
        gate.set()
        assert runner.wait(10)
        assert client.get("/models/download/status", headers=auth).json()["status"] == "cancelled"

        unknown = client.post("/models/download", json={"model": "nope"}, headers=auth)
        assert unknown.status_code == 400
