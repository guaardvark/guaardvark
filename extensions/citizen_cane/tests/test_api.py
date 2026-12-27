"""api/cane_api.py: the /api/cane blueprint Guaardvark mounts.

The blueprint is imported the way Guaardvark's extension loader binds it (as the package
extensions.citizen_cane), registered on a real Flask app and called through Flask's test client;
its job routes talk to a real sidecar on a free port.

Importing Guaardvark's real `backend` package would start half the backend (Socket.IO, the index
manager). So `backend` and `backend.utils` are empty packages here, and `backend.utils` reads its
modules from the Guaardvark checkout named by GUAARDVARK_ROOT: the response helpers and the
access guard (auth_guard) the blueprint calls are the real files. The library and the app's settings are stood in for, because the real ones need the database: the lookup of a file by its id (backend.services.document_path_resolver.resolve_by_id), the name an entry is shown under (backend.models), adding a file (backend.services.output_registration.register_file) and backend.config.OUTPUT_DIR.
Without GUAARDVARK_ROOT or without Flask, these tests skip.
"""
import functools
import http.server
import importlib
import importlib.util
import json
import os
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from cane.style import ROOT, STYLES_DIR

from conftest import FFMPEG, FFPROBE, free_port, needs_render_python

pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg and ffprobe are not installed")
PACKAGE = "extensions.citizen_cane"
ELSEWHERE = {"REMOTE_ADDR": "203.0.113.9"}   # a caller that is not this machine (a documentation address)
KEY = "k-3f9a1c"


def _load(name, path, monkeypatch, **spec_kw):
    spec = importlib.util.spec_from_file_location(name, path, **spec_kw)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def host(monkeypatch, tmp_path):
    """What the blueprint imports from Guaardvark. `library` maps a document id to its file and
    `outputs` is the output folder Long Takes are kept under."""
    pytest.importorskip("flask")
    if not os.environ.get("GUAARDVARK_ROOT"):
        pytest.skip("GUAARDVARK_ROOT is not set: it names the Guaardvark checkout whose backend/utils these tests read")
    checkout = Path(os.environ["GUAARDVARK_ROOT"])
    if not (checkout / "backend" / "utils" / "auth_guard.py").is_file():
        pytest.skip(f"GUAARDVARK_ROOT ({checkout}) has no backend/utils/auth_guard.py")
    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # nothing is written into the checkout
    for name in [n for n in sys.modules if n == "backend" or n.startswith("backend.")]:
        monkeypatch.delitem(sys.modules, name)
    packages = {"backend": [], "backend.utils": [str(checkout / "backend" / "utils")], "backend.services": [],
                "extensions": []}
    for name, path in packages.items():
        package = types.ModuleType(name)
        package.__path__ = path
        monkeypatch.setitem(sys.modules, name, package)
    library = {}
    names = {}       # document id -> the name the library shows
    registered = []  # what the blueprint asked the library to take

    def resolve_by_id(doc_id):
        return library.get(int(doc_id))

    resolver = types.ModuleType("backend.services.document_path_resolver")
    resolver.resolve_by_id = resolve_by_id
    monkeypatch.setitem(sys.modules, resolver.__name__, resolver)
    models = types.ModuleType("backend.models")
    models.Document = object()
    models.db = types.SimpleNamespace(session=types.SimpleNamespace(
        get=lambda _model, doc_id: types.SimpleNamespace(filename=names[doc_id]) if doc_id in names else None))
    monkeypatch.setitem(sys.modules, models.__name__, models)

    def register_file(**asked):
        registered.append(asked)
        if not names.get("taken", True):
            return None
        return types.SimpleNamespace(id=500 + len(registered), filename=asked["filename"])

    registration = types.ModuleType("backend.services.output_registration")
    registration.register_file = register_file
    monkeypatch.setitem(sys.modules, registration.__name__, registration)
    settings = types.ModuleType("backend.config")
    settings.OUTPUT_DIR = str(tmp_path / "outputs")
    monkeypatch.setitem(sys.modules, settings.__name__, settings)
    for name in ("GUAARDVARK_API_KEY", "GUAARDVARK_TRUST_LOCAL_NETWORK", "GUAARDVARK_NETWORK_ACCESS"):
        monkeypatch.delenv(name, raising=False)
    yield types.SimpleNamespace(library=library, names=names, registered=registered, outputs=tmp_path / "outputs")
    for name in [n for n in sys.modules if n.startswith("backend.")]:
        monkeypatch.delitem(sys.modules, name, raising=False)


@pytest.fixture
def api(monkeypatch, sidecar, host):
    _load(PACKAGE, ROOT / "__init__.py", monkeypatch, submodule_search_locations=[str(ROOT)])
    for name in ("GUAARDVARK_ROOT", "CANE_MEDIA_ROOTS", "CANE_PORT", "CANE_SHOTCUT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CANE_SERVICE_URL", sidecar.url)
    module = importlib.import_module(f"{PACKAGE}.api.cane_api")
    yield module
    for name in [n for n in sys.modules if n.startswith(PACKAGE + ".")]:
        del sys.modules[name]


@pytest.fixture
def client(api):
    from flask import Flask
    app = Flask("cane-test")
    app.register_blueprint(api.cane_bp)
    return app.test_client()


@pytest.fixture
def sidecar_down(api, monkeypatch):
    monkeypatch.setenv("CANE_SERVICE_URL", f"http://127.0.0.1:{free_port()}")


@pytest.fixture
def with_key(api, monkeypatch):
    """A key is set, so a device that is not this machine can be let in by sending it."""
    monkeypatch.setenv("GUAARDVARK_API_KEY", KEY)
    return {"X-API-Key": KEY}


@pytest.fixture
def edit(media):
    def make(src="red.mov", **extra):
        return {"schema": "gx.edit/1", "name": "t", "style": "hybrid-proof", "export": "short-1080p30",
                "shots": [{"src": str(media / src), "dur": 0.2}], **extra}
    return make


def finished(client, job_id, timeout=120):
    """The job once it has ended, read through the API with the wait the page uses."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/cane/jobs/{job_id}?wait_s=20").json["data"]
        if job["status"] not in ("queued", "running"):
            return job
    raise AssertionError(f"job {job_id} is still {job['status']}")


@pytest.fixture
def failed_job(client, edit):
    """A finished job with a folder: its footage is not a video, so it fails as soon as it runs."""
    job_id = client.post("/api/cane/jobs", json={"kind": "render", "edit": edit(src="junk.mp4")}).json["data"]["id"]
    return finished(client, job_id)


def test_the_blueprint_mounts_under_api_cane_and_reads_the_sidecar_address_from_the_environment(api, sidecar, monkeypatch):
    assert api.cane_bp.url_prefix == "/api/cane"
    assert json.loads((ROOT / "extension.json").read_text())["url_prefixes"] == ["/api/cane"]
    assert api.service.service_url() == sidecar.url
    monkeypatch.delenv("CANE_SERVICE_URL")
    monkeypatch.setenv("CANE_PORT", "9001")
    assert api.service.service_url() == "http://127.0.0.1:9001"


def test_the_blueprint_talks_to_the_sidecar_through_the_packs_client_alone(api):
    text = (ROOT / "api" / "cane_api.py").read_text()
    assert "import requests" not in text and not hasattr(api, "_sidecar") and not hasattr(api, "requests")


def test_the_routes(api, client):
    rules = sorted((r.rule, sorted(r.methods - {"HEAD", "OPTIONS"})) for r in client.application.url_map.iter_rules()
                   if r.endpoint.startswith("citizen_cane."))
    assert rules == [
        ("/api/cane/check", ["POST"]), ("/api/cane/health", ["GET"]),
        ("/api/cane/jobs", ["GET"]), ("/api/cane/jobs", ["POST"]),
        ("/api/cane/jobs/<job_id>", ["DELETE"]), ("/api/cane/jobs/<job_id>", ["GET"]),
        ("/api/cane/jobs/<job_id>/cancel", ["POST"]), ("/api/cane/jobs/<job_id>/file/<path:name>", ["GET"]),
        ("/api/cane/jobs/<job_id>/library", ["POST"]),
        ("/api/cane/jobs/<job_id>/open-in-shotcut", ["POST"]),
        ("/api/cane/schema/<which>", ["GET"]), ("/api/cane/styles", ["GET"]), ("/api/cane/styles/<style_id>", ["GET"])]


# --------------------------------------------------------------------------- answered in the backend

def test_styles_schemas_and_check_work_with_the_sidecar_stopped(client, sidecar_down, edit):
    r = client.get("/api/cane/styles")
    assert r.status_code == 200 and r.json["success"] is True
    assert [s["id"] for s in r.json["data"]["styles"]] == sorted(p.stem for p in STYLES_DIR.glob("*.json"))

    r = client.get("/api/cane/styles/walkthrough")
    assert r.json["data"] == json.loads((STYLES_DIR / "walkthrough.json").read_text())

    for which in ("edit", "style"):
        r = client.get(f"/api/cane/schema/{which}")
        assert r.json["data"] == json.loads((ROOT / "schema" / f"gx.{which}-1.schema.json").read_text())

    r = client.post("/api/cane/check", json={"edit": edit()})
    assert r.status_code == 200 and r.json["data"] == {"ok": True, "problems": []}


@pytest.mark.parametrize("path", ["/api/cane/styles/no-such-style", "/api/cane/schema/ledger"])
def test_an_unknown_style_or_schema_is_a_404(client, path):
    r = client.get(path)
    assert r.status_code == 404
    assert r.json["success"] is False and r.json["error"]["code"] == "NOT_FOUND"


def test_check_lists_problems_and_takes_a_style_override(client, edit):
    e = edit(overlays=[{"preset": "title", "text": "X", "at": 0.0, "until": 0.1}])
    r = client.post("/api/cane/check", json={"edit": e})
    assert r.json["data"]["ok"] is False
    assert r.json["data"]["problems"][0]["where"] == "edit:overlays/0/preset"
    assert client.post("/api/cane/check", json={"edit": e, "style": "car-wash-infomercial"}).json["data"]["ok"] is True
    assert client.post("/api/cane/check", json={"edit": e, "style": 7}).json["data"]["ok"] is False


@pytest.mark.parametrize("kwargs", [{"json": {}}, {"json": {"edit": "x"}}, {"data": "edit=1"}, {"json": [1]}])
def test_check_without_an_edit_object_is_a_400(client, kwargs):
    r = client.post("/api/cane/check", **kwargs)
    assert r.status_code == 400 and "'edit' object" in r.json["error"]["message"]


def test_inside_guaardvark_check_refuses_footage_outside_its_folders(client, edit, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    r = client.post("/api/cane/check", json={"edit": edit()})
    assert r.json["data"]["ok"] is False
    assert "outside the folders" in r.json["data"]["problems"][0]["message"]
    (tmp_path / "clip.mov").write_bytes(b"")
    inside = edit()
    inside["shots"][0]["src"] = "clip.mov"   # relative paths start at Guaardvark's folder
    assert client.post("/api/cane/check", json={"edit": inside}).json["data"]["ok"] is True


# --------------------------------------------------------------------------- passed on to the sidecar

@pytest.mark.parametrize("method, path", [("get", "/health"), ("get", "/jobs"), ("post", "/jobs"),
                                          ("get", "/jobs/20260101-000000-abcd"),
                                          ("get", "/jobs/20260101-000000-abcd?wait_s=5"),
                                          ("post", "/jobs/20260101-000000-abcd/cancel"),
                                          ("delete", "/jobs/20260101-000000-abcd"),
                                          ("get", "/jobs/20260101-000000-abcd/file/t.mp4"),
                                          ("post", "/jobs/20260101-000000-abcd/open-in-shotcut")])
def test_job_routes_say_the_service_is_not_running(client, sidecar_down, api, method, path):
    r = getattr(client, method)("/api/cane" + path, **({"json": {}} if method == "post" else {}))
    assert r.status_code == 503
    assert r.json["error"] == {"code": "SERVICE_DOWN", "message": api.DOWN}


def test_health_and_the_job_list_come_from_the_sidecar(client, sidecar):
    r = client.get("/api/cane/health")
    assert r.status_code == 200
    assert r.json["data"]["service"] == "citizen-cane" and r.json["data"]["out_dir"] == str(sidecar.out_dir)
    assert client.get("/api/cane/jobs").json["data"] == sidecar.call("GET", "/jobs")[1]


def test_the_sidecars_refusals_keep_their_status_and_their_details(client, edit):
    r = client.post("/api/cane/jobs", json={"kind": "upload", "edit": edit()})
    assert r.status_code == 400 and "'kind'" in r.json["error"]["message"]

    r = client.post("/api/cane/jobs", json={"kind": "render", "edit": edit(src="missing.mov")})
    assert r.status_code == 422
    assert r.json["error"]["details"]["problems"][0]["where"] == "edit:shots/0/src"

    r = client.get("/api/cane/jobs/20260101-000000-abcd")
    assert r.status_code == 404 and "no job" in r.json["error"]["message"]
    assert client.post("/api/cane/jobs/20260101-000000-abcd/cancel").status_code == 404
    for call, path in ((client.delete, ""), (client.get, "/file/t.mp4"), (client.post, "/open-in-shotcut")):
        r = call("/api/cane/jobs/20260101-000000-abcd" + path)
        assert r.status_code == 404 and "no job" in r.json["error"]["message"]


def test_a_job_is_submitted_followed_and_cancelled_through_the_api(client, edit, sidecar):
    r = client.post("/api/cane/jobs", json={"kind": "render", "edit": edit(src="junk.mp4")})
    assert r.status_code == 202 and r.json["success"] is True
    job_id = r.json["data"]["id"]
    assert r.json["data"]["dir"] == str(sidecar.out_dir / job_id)

    deadline = time.time() + 60
    while time.time() < deadline:
        job = client.get(f"/api/cane/jobs/{job_id}").json["data"]
        if job["status"] == "failed":
            break
        time.sleep(0.05)
    assert job["status"] == "failed" and job["error"]
    assert job_id in [j["id"] for j in client.get("/api/cane/jobs").json["data"]["jobs"]]
    r = client.post(f"/api/cane/jobs/{job_id}/cancel")
    assert r.status_code == 200 and r.json["data"]["status"] == "failed"   # too late to cancel


def test_a_reply_that_is_not_json_is_a_502(client, api, monkeypatch, tmp_path):
    """Something else on the sidecar's port: a plain file server stands in for it."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("CANE_SERVICE_URL", f"http://127.0.0.1:{other.server_address[1]}")
        r = client.get("/api/cane/health")
    finally:
        other.shutdown()
        other.server_close()
    assert r.status_code == 502 and "not JSON (HTTP 404)" in r.json["error"]["message"]


def test_health_of_a_service_that_cannot_render_is_a_503_that_names_the_program(client, monkeypatch, tmp_path):
    from conftest import RENDER_PYTHON, Sidecar
    s = Sidecar(tmp_path / "jobs", RENDER_PYTHON or sys.executable, env={"CANE_FFMPEG": "no-such-ffmpeg"}).start()
    try:
        monkeypatch.setenv("CANE_SERVICE_URL", s.url)
        r = client.get("/api/cane/health")
    finally:
        s.stop()
    assert r.status_code == 503 and "ffmpeg was not found" in r.json["error"]["message"]
    assert r.json["error"]["details"]["programs"]["ffmpeg"] is False


# --------------------------------------------------------------------------- waiting and deleting

def test_reading_a_job_forwards_the_wait(client, edit):
    body = {"kind": "render", "edit": edit(src="junk.mp4")}
    ahead = [client.post("/api/cane/jobs", json=body).json["data"]["id"] for _ in range(2)]
    job = client.post("/api/cane/jobs", json=body).json["data"]
    assert job["status"] == "queued"
    reads, status = 0, "queued"
    while status in ("queued", "running") and reads < 10:
        status = client.get(f"/api/cane/jobs/{job['id']}?wait_s=25").json["data"]["status"]
        reads += 1
    assert status == "failed" and reads <= 4          # held by the sidecar until a change: nothing polled
    began = time.monotonic()
    assert client.get(f"/api/cane/jobs/{job['id']}?wait_s=25").json["data"]["status"] == "failed"
    assert time.monotonic() - began < 3               # a finished job is answered at once
    r = client.get(f"/api/cane/jobs/{job['id']}?wait_s=soon")
    assert r.status_code == 400 and "'wait_s'" in r.json["error"]["message"]
    for j in ahead:
        finished(client, j)


def test_a_finished_job_is_deleted_with_its_folder_and_a_waiting_one_is_not(client, edit, sidecar, failed_job):
    folder = sidecar.out_dir / failed_job["id"]
    assert folder.is_dir()
    r = client.delete(f"/api/cane/jobs/{failed_job['id']}")
    assert r.status_code == 200 and r.json["data"] == {"removed": [failed_job["id"]]}
    assert not folder.exists()
    assert client.get(f"/api/cane/jobs/{failed_job['id']}").status_code == 404

    body = {"kind": "render", "edit": edit(src="junk.mp4")}
    ids = [client.post("/api/cane/jobs", json=body).json["data"]["id"] for _ in range(3)]
    r = client.delete(f"/api/cane/jobs/{ids[-1]}")
    assert r.status_code == 409 and "cancel it first" in r.json["error"]["message"]
    assert r.json["error"]["details"] == {"busy": [ids[-1]]}
    assert (sidecar.out_dir / ids[-1]).is_dir()
    for i in ids:
        finished(client, i)


# --------------------------------------------------------------------------- who may do what

WRITES = [("post", "/check"), ("post", "/jobs"), ("post", "/jobs/{id}/cancel"), ("delete", "/jobs/{id}"),
          ("get", "/jobs/{id}/file/request.json"), ("post", "/jobs/{id}/open-in-shotcut")]


@pytest.mark.parametrize("method, path", WRITES)
def test_a_device_that_is_not_this_machine_and_has_no_key_may_not_write_or_fetch_files(client, edit, sidecar, failed_job,
                                                                                       method, path):
    before = sidecar.call("GET", "/jobs")[1]
    kw = {"json": {"kind": "render", "edit": edit()}} if method == "post" else {}
    r = getattr(client, method)("/api/cane" + path.format(id=failed_job["id"]), environ_overrides=ELSEWHERE, **kw)
    assert r.status_code == 403 and r.json["error"]["code"] == "FORBIDDEN"
    assert sidecar.call("GET", "/jobs")[1] == before
    assert (sidecar.out_dir / failed_job["id"]).is_dir()


@pytest.mark.parametrize("path", ["/health", "/styles", "/styles/walkthrough", "/schema/edit", "/jobs", "/jobs/{id}"])
def test_reads_are_left_to_cores_own_gates(client, failed_job, path):
    """Network Access decides who reaches an extension's GET routes; the blueprint adds nothing to them."""
    assert client.get("/api/cane" + path.format(id=failed_job["id"]), environ_overrides=ELSEWHERE).status_code == 200


def test_a_wrong_key_is_refused_and_the_right_one_lets_another_device_write(client, edit, with_key):
    body = {"kind": "render", "edit": edit(src="junk.mp4")}
    r = client.post("/api/cane/jobs", json=body, headers={"X-API-Key": "not-it"}, environ_overrides=ELSEWHERE)
    assert r.status_code == 403
    r = client.post("/api/cane/jobs", json=body, headers=with_key, environ_overrides=ELSEWHERE)
    assert r.status_code == 202
    finished(client, r.json["data"]["id"])


# --------------------------------------------------------------------------- arrange: footage as the page names it

def request_of(sidecar, job_id):
    return json.loads((sidecar.out_dir / job_id / "request.json").read_text())


def test_library_clips_become_files_and_a_caller_on_this_machine_is_local(client, sidecar, host, media):
    host.library.update({11: media / "red.mov", 12: media / "tall.mov", 30: media / "tone.wav"})
    body = {"kind": "arrange", "style": "hybrid-proof", "options": {"name": "two-clips"},
            "source": {"kind": "library", "ids": [12, "11"], "song_id": 30}}
    r = client.post("/api/cane/jobs", json=body)
    assert r.status_code == 202 and r.json["data"]["kind"] == "arrange"
    assert request_of(sidecar, r.json["data"]["id"]) == {
        "kind": "arrange", "style": "hybrid-proof", "options": {"name": "two-clips"}, "local": True,
        "source": {"kind": "files", "files": [str(media / "tall.mov"), str(media / "red.mov")], "song": str(media / "tone.wav"),
                   "names": {}}}
    assert finished(client, r.json["data"]["id"])["status"] in ("done", "failed")   # the arranger's to say

    body["source"] = {"kind": "library", "ids": [11], "song": str(media / "tone.wav")}   # a song by its path
    r = client.post("/api/cane/jobs", json=body)
    assert request_of(sidecar, r.json["data"]["id"])["source"] == {
        "kind": "files", "files": [str(media / "red.mov")], "song": str(media / "tone.wav"), "names": {}}
    finished(client, r.json["data"]["id"])


def test_the_plan_is_given_the_names_the_library_shows(client, sidecar, host, media):
    host.library.update({11: media / "red.mov", 12: media / "tall.mov", 30: media / "tone.wav"})
    host.names.update({11: "Harbor clip 01.mp4", 30: "Night drive.wav"})   # 12 has no entry of its own name
    r = client.post("/api/cane/jobs", json={"kind": "arrange", "style": "hybrid-proof",
                                            "source": {"kind": "library", "ids": [12, 11], "song_id": 30}})
    assert request_of(sidecar, r.json["data"]["id"])["source"]["names"] == {
        str(media / "red.mov"): "Harbor clip 01.mp4", str(media / "tone.wav"): "Night drive.wav"}
    finished(client, r.json["data"]["id"])


def test_a_job_without_a_finished_video_is_not_added_to_the_library(client, host, failed_job):
    r = client.post(f"/api/cane/jobs/{failed_job['id']}/library", json={"name": "x"})
    assert r.status_code == 409 and "Make the video first" in r.json["error"]["message"]
    assert host.registered == []


@pytest.mark.parametrize("source, status, reason", [
    ({"kind": "library", "ids": [11, 99]}, 422, "clip with id 99 is not in the library"),
    ({"kind": "library", "ids": ["eleven"]}, 422, "clip with id 'eleven' is not in the library"),
    ({"kind": "library", "ids": [11], "song_id": 98}, 422, "song with id 98 is not in the library"),
    ({"kind": "library", "ids": []}, 400, "needs 'ids'"),
    ({"kind": "library"}, 400, "needs 'ids'"),
])
def test_a_library_source_that_cannot_be_found_is_refused_before_anything_is_queued(client, sidecar, host, media, source,
                                                                                    status, reason):
    host.library[11] = media / "red.mov"
    before = sidecar.call("GET", "/jobs")[1]
    r = client.post("/api/cane/jobs", json={"kind": "arrange", "style": "hybrid-proof", "source": source})
    assert r.status_code == status and reason in r.json["error"]["message"]
    assert sidecar.call("GET", "/jobs")[1] == before


def test_a_long_take_is_given_its_record_and_latest_the_folder_takes_are_kept_in(client, sidecar, host):
    takes = host.outputs / "long_shots"
    sent = {"kind": "long_take", "id": "ls_08aace5fcb53", "record": "/etc/passwd", "folder": "/etc"}
    r = client.post("/api/cane/jobs", json={"kind": "arrange", "style": "walkthrough", "source": sent})
    assert r.status_code == 202
    assert request_of(sidecar, r.json["data"]["id"])["source"] == {
        "kind": "long_take", "id": "ls_08aace5fcb53", "record": str(takes / "ls_08aace5fcb53" / "project.json")}
    finished(client, r.json["data"]["id"])

    r = client.post("/api/cane/jobs", json={"kind": "arrange", "style": "walkthrough",
                                            "source": {"kind": "long_take", "id": "latest"}})
    assert request_of(sidecar, r.json["data"]["id"])["source"] == {"kind": "long_take", "id": "latest", "folder": str(takes)}
    finished(client, r.json["data"]["id"])

    # An id that is not a take's names no file at all; the arranger says what to pick instead.
    r = client.post("/api/cane/jobs", json={"kind": "arrange", "style": "walkthrough",
                                            "source": {"kind": "long_take", "id": "../../etc", "record": "/etc/passwd"}})
    assert request_of(sidecar, r.json["data"]["id"])["source"] == {"kind": "long_take", "id": "../../etc"}
    finished(client, r.json["data"]["id"])


def test_local_and_notify_are_this_machines_to_give(client, sidecar, media, with_key, listener):
    """A device let in by the key may queue a cut, but it cannot claim to be this machine, and
    it cannot tell the sidecar where to post."""
    source = {"kind": "folder", "folder": str(media), "song": str(media / "tone.wav")}
    body = {"kind": "arrange", "style": "hybrid-proof", "source": source, "local": True, "notify": listener.url}
    r = client.post("/api/cane/jobs", json=body, headers=with_key, environ_overrides=ELSEWHERE)
    assert r.status_code == 202 and r.json["data"]["notify"] is None
    assert request_of(sidecar, r.json["data"]["id"])["local"] is False
    finished(client, r.json["data"]["id"])
    assert listener.seen == []

    r = client.post("/api/cane/jobs", json={**body, "local": False}, headers=with_key)   # this machine: local whatever was sent
    assert r.status_code == 202 and r.json["data"]["notify"] == listener.url
    assert request_of(sidecar, r.json["data"]["id"])["local"] is True
    finished(client, r.json["data"]["id"])
    assert listener.wait_for("queued")


def test_local_is_not_passed_on_with_a_job_that_is_not_an_arrange(client, edit):
    r = client.post("/api/cane/jobs", json={"kind": "render", "edit": edit(src="junk.mp4"), "local": True})
    assert r.status_code == 202
    finished(client, r.json["data"]["id"])


# --------------------------------------------------------------------------- a job's files

def test_a_file_in_the_jobs_folder_is_served_whole_or_in_the_part_asked_for(client, sidecar, failed_job):
    whole = (sidecar.out_dir / failed_job["id"] / "request.json").read_bytes()
    r = client.get(f"/api/cane/jobs/{failed_job['id']}/file/request.json")
    assert r.status_code == 200 and r.data == whole and r.headers["Accept-Ranges"] == "bytes"

    r = client.get(f"/api/cane/jobs/{failed_job['id']}/file/request.json", headers={"Range": "bytes=10-29"})
    assert r.status_code == 206 and r.data == whole[10:30]
    assert r.headers["Content-Range"] == f"bytes 10-29/{len(whole)}"
    r = client.get(f"/api/cane/jobs/{failed_job['id']}/file/request.json", headers={"Range": f"bytes={len(whole) - 5}-"})
    assert r.status_code == 206 and r.data == whole[-5:]
    r = client.get(f"/api/cane/jobs/{failed_job['id']}/file/request.json", headers={"Range": f"bytes={len(whole) + 10}-"})
    assert r.status_code == 416


def test_only_files_inside_the_jobs_folder_are_served(client, sidecar, failed_job, tmp_path):
    folder = sidecar.out_dir / failed_job["id"]
    secret = tmp_path / "secret.txt"
    secret.write_text("not for serving")
    (folder / "link.txt").symlink_to(secret)                    # a link out of the folder
    (folder / "work").mkdir(exist_ok=True)
    (folder / "work" / "inner.txt").write_text("inside")
    other = next(p for p in sidecar.out_dir.iterdir() if p.name != failed_job["id"] and (p / "job.json").is_file())
    base = f"/api/cane/jobs/{failed_job['id']}/file/"
    assert client.get(base + "work/inner.txt").data == b"inside"
    for name in ("link.txt", "nothing.mp4", "work", f"../{other.name}/job.json", f"%2e%2e/{other.name}/job.json",
                 "..%2f" + other.name + "%2fjob.json", str(secret).lstrip("/")):
        r = client.get(base + name)
        assert r.status_code == 404, name
        assert b"not for serving" not in r.data


# --------------------------------------------------------------------------- opening Shotcut

@pytest.fixture
def no_shotcut(api, monkeypatch, tmp_path):
    """A machine with no Shotcut anywhere the pack looks."""
    usual = os.environ.get("PATH", os.defpath)
    monkeypatch.delenv("CANE_SHOTCUT", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(api.config, "SYSTEM_ROOT", tmp_path / "system")
    return usual


def test_a_job_with_no_project_cannot_be_opened(client, failed_job):
    r = client.post(f"/api/cane/jobs/{failed_job['id']}/open-in-shotcut")
    assert r.status_code == 409 and "no Shotcut project yet" in r.json["error"]["message"]


def test_opening_shotcut_is_for_this_machine_even_with_the_key(client, failed_job, with_key):
    r = client.post(f"/api/cane/jobs/{failed_job['id']}/open-in-shotcut", headers=with_key, environ_overrides=ELSEWHERE)
    assert r.status_code == 403 and r.json["error"]["code"] == "THIS_MACHINE_ONLY"
    assert "only from that machine" in r.json["error"]["message"]


@needs_render_python
def test_a_full_job_through_the_api_plays_in_parts_and_opens_in_shotcut(client, api, edit, sidecar, media, monkeypatch,
                                                                       tmp_path, no_shotcut):
    r = client.post("/api/cane/jobs", json={"kind": "full", "edit": edit(audio={"bed": {"path": str(media / "tone.wav")}}),
                                            "title": "Red, briefly"})
    assert r.status_code == 202 and (r.json["data"]["kind"], r.json["data"]["title"]) == ("full", "Red, briefly")
    job = finished(client, r.json["data"]["id"])
    assert job["status"] == "done", job
    folder = sidecar.out_dir / job["id"]
    assert job["result"]["out"] == str(folder / "t.mp4") and job["result"]["project"] == str(folder / "t.mlt")

    video = (folder / "t.mp4").read_bytes()
    r = client.get(f"/api/cane/jobs/{job['id']}/file/t.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.data == video[:100] and r.mimetype == "video/mp4"
    assert r.headers["Content-Range"] == f"bytes 0-99/{len(video)}"
    assert client.get(f"/api/cane/jobs/{job['id']}/file/t.mlt").data == (folder / "t.mlt").read_bytes()

    r = client.post(f"/api/cane/jobs/{job['id']}/open-in-shotcut")          # no Shotcut on this machine
    assert r.status_code == 409 and r.json["error"]["code"] == "NO_SHOTCUT"
    assert "CANE_SHOTCUT" in r.json["error"]["message"] and "Install Shotcut" in r.json["error"]["message"]

    # A stand-in for Shotcut: a real program that writes down what it was started with and in which session.
    started = tmp_path / "started.txt"
    program = tmp_path / "shotcut"
    program.write_text(f'#!/bin/sh\nps -o sid= -p $$ > "{started}.part"\necho "$@" >> "{started}.part"\n'
                       f'mv "{started}.part" "{started}"\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", no_shotcut)   # the stand-in is a shell script: it needs ps and mv
    monkeypatch.setenv("CANE_SHOTCUT", str(program))
    r = client.post(f"/api/cane/jobs/{job['id']}/open-in-shotcut")
    assert r.status_code == 200 and r.json["data"] == {"opened": str(folder / "t.mlt"), "program": str(program)}
    deadline = time.time() + 10
    while not started.is_file() and time.time() < deadline:
        time.sleep(0.02)
    session, argv = started.read_text().splitlines()
    assert argv == str(folder / "t.mlt")
    assert int(session) != os.getsid(0)     # detached: it outlives the backend that started it

    # A Shotcut that cannot show a window (no desktop session, say) ends at once with an error: nothing was opened.
    broken = tmp_path / "shotcut-without-a-desktop"
    broken.write_text("#!/bin/sh\nexit 3\n")
    broken.chmod(0o755)
    monkeypatch.setenv("CANE_SHOTCUT", str(broken))
    r = client.post(f"/api/cane/jobs/{job['id']}/open-in-shotcut")
    assert r.status_code == 409 and r.json["error"]["code"] == "SHOTCUT_CLOSED"
    assert "closed as soon as it started (exit 3)" in r.json["error"]["message"]
    assert str(folder / "t.mlt") in r.json["error"]["message"]

    monkeypatch.setenv("CANE_SHOTCUT", str(tmp_path / "gone" / "shotcut"))   # set, and not a program
    r = client.post(f"/api/cane/jobs/{job['id']}/open-in-shotcut")
    assert r.status_code == 409 and "could not be started" in r.json["error"]["message"]


@needs_render_python
def test_a_finished_video_is_added_to_the_library_where_it_is(client, host, edit, sidecar):
    job = finished(client, client.post("/api/cane/jobs", json={"kind": "full", "edit": edit(), "title": "Red"}).json["data"]["id"])
    assert job["status"] == "done", job
    r = client.post(f"/api/cane/jobs/{job['id']}/library", json={"name": "Harbor/night: cut"})
    assert r.status_code == 200 and r.json["data"] == {"id": 501, "filename": "Harbor night: cut.mp4"}
    assert host.registered == [{"physical_path": str(sidecar.out_dir / job["id"] / "t.mp4"), "folder_name": "Videos",
                                "subfolder_name": "Cuts", "filename": "Harbor night: cut.mp4",
                                "file_metadata": {"source": "cut", "job": job["id"], "style": "hybrid-proof"}}]
    r = client.post(f"/api/cane/jobs/{job['id']}/library")          # no name: the job's title
    assert r.json["data"]["filename"] == "Red.mp4"
    assert client.post(f"/api/cane/jobs/{job['id']}/library", environ_overrides=ELSEWHERE).status_code == 403
    host.names["taken"] = False                                     # the library refuses the file
    r = client.post(f"/api/cane/jobs/{job['id']}/library")
    assert r.status_code == 500 and "the library did not take it" in r.json["error"]["message"]
