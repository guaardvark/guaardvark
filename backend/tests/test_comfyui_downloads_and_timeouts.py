"""ComfyUI result downloads give up on a stalled transfer instead of hanging
with the GPU held, and an image prompt the caller stops waiting for is
removed from ComfyUI. Uses a throwaway local HTTP server, not ComfyUI."""
import http.server
import threading
import time

import pytest
import requests

from backend.services import comfyui_video_generator as cvg
from backend.services.comfyui_image_generator import ComfyUIImageGenerator


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if "stall" in self.path:
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"x" * 10)
            self.wfile.flush()
            time.sleep(3)
            return
        body = b"PNGDATA"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_download_saves_the_file(server, tmp_path):
    dest = tmp_path / "out.png"
    cvg.download_comfyui_view(f"{server}/view", {"filename": "a.png"}, dest)
    assert dest.read_bytes() == b"PNGDATA"


def test_stalled_download_raises_and_leaves_no_file(server, tmp_path, monkeypatch):
    monkeypatch.setattr(cvg, "VIEW_DOWNLOAD_TIMEOUT", (2, 1))
    dest = tmp_path / "out.png"
    with pytest.raises(requests.exceptions.RequestException):
        cvg.download_comfyui_view(f"{server}/stall", {"filename": "a.png"}, dest)
    assert list(tmp_path.iterdir()) == []


def test_timed_out_image_prompt_is_cancelled(monkeypatch):
    gen = ComfyUIImageGenerator.__new__(ComfyUIImageGenerator)
    gen.comfy_url = "http://127.0.0.1:1"
    cancelled = []
    monkeypatch.setattr(gen, "_cancel", cancelled.append, raising=False)
    monkeypatch.setattr("backend.services.comfyui_image_generator.time.sleep", lambda s: None)
    assert gen._wait("p-1", timeout=0) is None
    assert cancelled == ["p-1"]


class _Bridge:
    def __init__(self, last_step_at):
        self.last_step_at = last_step_at


def _waiting(monkeypatch, finishes_after):
    """A generator whose prompt finishes at the given poll, on a clock that
    moves 100 s per poll."""
    from types import SimpleNamespace
    from backend.services import comfyui_image_generator as cig
    gen = ComfyUIImageGenerator.__new__(ComfyUIImageGenerator)
    gen.comfy_url = "http://127.0.0.1:1"
    clock, polls, cancelled = [1000.0], [0], []
    monkeypatch.setattr(cig, "time", SimpleNamespace(
        time=lambda: clock[0], monotonic=lambda: clock[0],
        sleep=lambda s: clock.__setitem__(0, clock[0] + 100)))

    def history(url, timeout):
        polls[0] += 1
        done = {"p-1": {"outputs": {"9": {}}, "status": {}}} if polls[0] >= finishes_after else {}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: done)

    monkeypatch.setattr(cig.requests, "get", history)
    monkeypatch.setattr(gen, "_prompt_pending", lambda pid: False, raising=False)
    monkeypatch.setattr(gen, "_cancel", cancelled.append, raising=False)
    return gen, clock, cancelled


def test_a_slow_render_that_keeps_stepping_is_not_cut_off(monkeypatch):
    gen, clock, cancelled = _waiting(monkeypatch, finishes_after=20)

    class Stepping:
        last_step_at = property(lambda self: clock[0] - 60)

    assert gen._wait("p-1", timeout=900, bridge=Stepping()) == {"9": {}}
    assert cancelled == []


def test_a_render_that_stopped_stepping_ends_ten_minutes_after_its_last_step(monkeypatch):
    gen, clock, cancelled = _waiting(monkeypatch, finishes_after=10**6)
    assert gen._wait("p-1", timeout=900, bridge=_Bridge(1000.0 + 800)) is None
    assert clock[0] - 1000.0 == 1400 and cancelled == ["p-1"]


def test_a_render_with_no_steps_heard_keeps_its_plain_limit(monkeypatch):
    gen, clock, cancelled = _waiting(monkeypatch, finishes_after=10**6)
    assert gen._wait("p-1", timeout=900, bridge=_Bridge(None)) is None
    assert clock[0] - 1000.0 == 900 and cancelled == ["p-1"]


def test_a_render_that_steps_forever_ends_at_the_ceiling(monkeypatch):
    gen, clock, cancelled = _waiting(monkeypatch, finishes_after=10**6)

    class Stepping:
        last_step_at = property(lambda self: clock[0])

    assert gen._wait("p-1", timeout=900, bridge=Stepping()) is None
    assert clock[0] - 1000.0 == gen.RENDER_CEILING_S and cancelled == ["p-1"]
