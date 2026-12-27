"""The takes queue: planning is checked offline; queueing is checked against a stand-in Guaardvark on a free
port that records what it receives (the real night shift is the owner's live queue)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from cane.takes import MAX_TAKES, Guaardvark, TakesError, manifest, plan


@pytest.fixture
def still(tmp_path):
    p = tmp_path / "start.png"
    p.write_bytes(b"\x89PNG")
    return p


def spec(still=None, **extra):
    scene = {"id": "dusk", "prompt": "a red roadster at dusk"}
    if still:
        scene["image"] = str(still)
    s = {"name": "mv", "model": "wan22-14b-i2v", "takes": 3, "seed": 500, "scenes": [scene]}
    s.update(extra)
    return s


def test_every_take_gets_its_own_seed_and_name(still):
    takes = plan(spec(still))
    assert [t.seed for t in takes] == [500, 501, 502]
    assert takes[1].name == "mv · dusk · take 2/3 · seed 501"
    assert all(t.variant == "image" for t in takes)
    assert takes[0].request["image_paths"] == [str(still)] and takes[0].request["prompt"] == "a red roadster at dusk"


def test_text_scenes_use_the_text_route():
    t = plan(spec())[0]
    assert t.variant == "text" and t.request["prompts"] == ["a red roadster at dusk"]
    assert "image_paths" not in t.request


def test_scene_takes_and_settings_override_the_file(still):
    s = spec(still, settings={"aspect_ratio": "16:9", "duration_frames": 49})
    s["scenes"][0].update(takes=1, settings={"duration_frames": 81})
    (t,) = plan(s)
    assert t.request["aspect_ratio"] == "16:9" and t.request["duration_frames"] == 81
    assert t.request["enhance_prompt"] == "false"


def test_the_file_can_turn_prompt_rewriting_back_on():
    assert plan(spec(settings={"enhance_prompt": "true"}))[0].request["enhance_prompt"] == "true"


def test_all_problems_are_listed_at_once(tmp_path):
    bad = {"name": "", "model": "", "takes": 0, "scenes": [
        {"id": "a b", "prompt": ""},
        {"id": "x", "prompt": "p", "image": "relative.png"},
        {"id": "x", "prompt": "p", "image": str(tmp_path / "missing.png")},
        {"id": "y", "prompt": "p", "settings": {"seed": 1, "model": "m"}},
    ]}
    with pytest.raises(TakesError) as e:
        plan(bad)
    msg = str(e.value)
    for part in ("name is required", "model is required", "takes must be", "id must be", "prompt is required",
                 "absolute path", "does not exist", "used twice", "model, seed"):
        assert part in msg


def test_unknown_model_is_refused_when_the_machine_list_is_known():
    with pytest.raises(TakesError, match="not one of this machine's"):
        plan(spec(), models=["wan22-5b"])


def test_take_count_is_capped():
    with pytest.raises(TakesError):
        plan(spec(takes=MAX_TAKES + 1))


class _Recorder(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"data": {"models": [{"id": "wan22-14b-i2v"}, {"id": "wan22-5b"}]}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, self.headers.get("X-API-Key"), body))
        if body["name"].endswith("seed 502"):
            self._send(400, {"message": "a time is required"})
        else:
            self._send(200, {"data": {"task_id": len(type(self).seen), "when": body["when"]}})


@pytest.fixture
def stand_in():
    _Recorder.seen = []
    srv = HTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_queue_posts_each_take_to_the_night_shift(stand_in, still):
    gx = Guaardvark(stand_in, api_key="k")
    assert gx.video_models() == ["wan22-14b-i2v", "wan22-5b"]
    takes = plan(spec(still), models=gx.video_models())
    first = gx.queue(takes[0])
    path, key, body = _Recorder.seen[0]
    assert path == "/api/night-shift/jobs" and key == "k"
    assert body["type"] == "video_batch" and body["variant"] == "image" and body["when"] == "night_shift"
    assert body["request"]["seed"] == 500
    assert first["task_id"] == 1
    gx.queue(takes[1], "at", "2026-11-21T02:00:00Z")
    assert _Recorder.seen[1][2]["at"] == "2026-11-21T02:00:00Z"
    with pytest.raises(RuntimeError, match="400 a time is required"):
        gx.queue(takes[2])
    m = manifest(spec(still), takes[:2], [first, {"task_id": 2}])
    assert [(r["take"], r["seed"], r["task_id"]) for r in m["takes"]] == [(1, 500, 1), (2, 501, 2)]
