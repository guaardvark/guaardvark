"""cane.server: the sidecar, started for real (python -m cane.server) on a free port with its own
jobs folder, and called over HTTP on 127.0.0.1. Nothing here talks to the service on port 8208.

Jobs that must render to the end need a Python with skia; they skip where there is none.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cane import config
from cane.style import ROOT, STYLES_DIR

from conftest import FFMPEG, FFPROBE, RENDER_PYTHON, Sidecar, ffprobe, free_port, needs_render_python

pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg and ffprobe are not installed")
STYLE = "hybrid-proof"   # its short-1080p30 preset is the smallest, fastest export a real style has


@pytest.fixture
def edit(media):
    """A third of a second of one clip in a real style: enough to render, quick to finish."""
    def make(src="red.mov", dur=0.3, **extra):
        e = {"schema": "gx.edit/1", "name": "t", "style": STYLE, "export": "short-1080p30",
             "shots": [{"src": str(media / src), "dur": dur}]}
        e.update(extra)
        return e
    return make


@pytest.fixture
def queued(sidecar):
    """Queue a job on the shared sidecar. Whatever a test leaves waiting or running is cancelled
    when it ends, so a long render never holds up the tests that come after a failure."""
    ids = []

    def post(body):
        job = sidecar.call("POST", "/jobs", body)[1]
        ids.append(job["id"])
        return job
    yield post
    for job_id in ids:
        sidecar.call("POST", f"/jobs/{job_id}/cancel", {})


def raw_request(port, text, body=b""):
    """One request written by hand, for headers urllib will not send."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(text.replace("\n", "\r\n").encode() + b"\r\n" + body)
        s.shutdown(socket.SHUT_WR)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    head, _, payload = data.partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(payload)


# --------------------------------------------------------------------------- reading

def test_health_names_the_service_its_programs_and_its_jobs_folder(sidecar):
    status, body = sidecar.call("GET", "/health")
    assert status == 200
    assert (body["status"], body["service"], body["version"]) == ("healthy", "citizen-cane", config.VERSION)
    assert body["pid"] == sidecar.proc.pid   # plugin/scripts/stop.sh asks this when its pid file is gone
    assert body["programs"]["ffmpeg"] and body["programs"]["ffprobe"]
    assert body["out_dir"] == str(sidecar.out_dir)
    assert set(body["jobs"]) == {"queued", "running"}
    assert body["kinds"] == ["render", "project", "full", "arrange"]


def test_health_is_degraded_without_ffmpeg(tmp_path):
    s = Sidecar(tmp_path / "jobs", RENDER_PYTHON or sys.executable, env={"CANE_FFMPEG": "no-such-ffmpeg"}).start()
    try:
        status, body = s.call("GET", "/health")
    finally:
        s.stop()
    assert status == 503
    assert body["status"] == "degraded" and body["programs"]["ffmpeg"] is False


def test_styles_lists_every_style_file(sidecar):
    status, body = sidecar.call("GET", "/styles")
    assert status == 200
    assert [s["id"] for s in body["styles"]] == sorted(p.stem for p in STYLES_DIR.glob("*.json"))


def test_one_style_is_its_file_as_it_is(sidecar):
    status, body = sidecar.call("GET", "/styles/car-wash-infomercial")
    assert status == 200
    assert body == json.loads((STYLES_DIR / "car-wash-infomercial.json").read_text())


@pytest.mark.parametrize("path", ["/styles/no-such-style", "/styles/..", "/styles/car-wash-infomercial/x",
                                  "/styles/Car-Wash-Infomercial", "/schema/ledger", "/", "/jobs/zzzz", "/nothing"])
def test_what_is_not_there_is_a_404_with_a_reason(sidecar, path):
    status, body = sidecar.call("GET", path)
    assert status == 404 and body["error"]


@pytest.mark.parametrize("which", ["edit", "style"])
def test_schemas_are_served_as_the_files(sidecar, which):
    status, body = sidecar.call("GET", f"/schema/{which}")
    assert status == 200
    assert body == json.loads((ROOT / "schema" / f"gx.{which}-1.schema.json").read_text())


def test_a_query_string_is_ignored(sidecar):
    assert sidecar.call("GET", "/health?verbose=1")[0] == 200


# --------------------------------------------------------------------------- what the service refuses

def test_it_listens_on_loopback_only(sidecar):
    """127.0.0.1 answers. Another loopback address, and this machine's own LAN address, are
    refused, which a service bound to every interface would not do."""
    socket.create_connection(("127.0.0.1", sidecar.port), timeout=5).close()
    others = ["127.0.0.2"]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # picks the outgoing interface; a UDP connect sends nothing
            others.append(probe.getsockname()[0])
        except OSError:
            pass
    for host in others:
        with pytest.raises(OSError):
            socket.create_connection((host, sidecar.port), timeout=2).close()


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8208", "localhost", "LocalHost:80", "[::1]", "[::1]:8208"])
def test_a_request_addressed_to_this_machine_is_answered(sidecar, host):
    status, body = raw_request(sidecar.port, f"GET /health HTTP/1.1\nHost: {host}\n")
    assert status == 200 and body["service"] == "citizen-cane"


@pytest.mark.parametrize("host", ["example.org", "example.org:8208", "127.0.0.1.example.org", "localhost.example.org",
                                  "127.0.0.1:x", "[::1]x", "10.0.0.5", ""])
@pytest.mark.parametrize("method, path", [("GET", "/health"), ("GET", "/jobs"), ("POST", "/jobs"),
                                          ("DELETE", "/jobs/20260101-000000-abcd")])
def test_a_request_addressed_to_another_name_is_refused_whatever_it_asks(sidecar, edit, host, method, path):
    """A page whose DNS name was pointed at 127.0.0.1 arrives with that name in its Host header."""
    before = sorted(p.name for p in sidecar.out_dir.iterdir())
    body = json.dumps({"kind": "render", "edit": edit()}).encode() if method == "POST" else b""
    head = f"{method} {path} HTTP/1.1\nHost: {host}\n"
    if body:
        head += f"Content-Type: application/json\nContent-Length: {len(body)}\n"
    status, reply = raw_request(sidecar.port, head, body)
    assert status == 403 and "this machine" in reply["error"]
    assert sorted(p.name for p in sidecar.out_dir.iterdir()) == before


def test_a_request_with_no_host_header_is_refused(sidecar):
    status, reply = raw_request(sidecar.port, "GET /health HTTP/1.0\n")
    assert status == 403 and "this machine" in reply["error"]


@pytest.mark.parametrize("content_type", [None, "text/plain", "application/x-www-form-urlencoded",
                                          "multipart/form-data; boundary=x", "application/jsonx"])
def test_a_post_that_is_not_json_is_refused_before_anything_is_read(sidecar, edit, content_type):
    """The three content types a web page can send across origins without a preflight are among them."""
    headers = {"Content-Type": content_type} if content_type else {}
    before = sidecar.call("GET", "/jobs")[1]
    raw = json.dumps({"kind": "render", "edit": edit()}).encode()
    for path in ("/jobs", "/check"):
        status, body = sidecar.call("POST", path, raw=raw, headers=headers)
        assert status == 415 and "application/json" in body["error"]
    assert sidecar.call("GET", "/jobs")[1] == before


def test_a_charset_on_the_content_type_is_fine(sidecar, edit):
    status, body = sidecar.call("POST", "/check", raw=json.dumps({"edit": edit()}).encode(),
                                headers={"Content-Type": "Application/JSON; charset=utf-8"})
    assert status == 200 and body["ok"] is True


@pytest.mark.parametrize("raw, reason", [(b"{not json", "not JSON"), (b"[1, 2]", "JSON object"), (b'"edit"', "JSON object")])
def test_a_body_that_is_not_a_json_object_is_a_400(sidecar, raw, reason):
    status, body = sidecar.call("POST", "/check", raw=raw, headers={"Content-Type": "application/json"})
    assert status == 400 and reason in body["error"]


def test_a_body_over_the_limit_is_refused_by_its_length_alone(sidecar):
    status, body = raw_request(sidecar.port, "POST /check HTTP/1.1\nHost: 127.0.0.1\nContent-Type: application/json\n"
                                             f"Content-Length: {(4 << 20) + 1}\n")
    assert status == 413 and "4 MB" in body["error"]


@pytest.mark.parametrize("length", ["abc", "-5"])
def test_a_content_length_that_is_not_a_size_is_a_400(sidecar, length):
    status, body = raw_request(sidecar.port, "POST /check HTTP/1.1\nHost: 127.0.0.1\nContent-Type: application/json\n"
                                             f"Content-Length: {length}\n", b"{}")
    assert status == 400 and "Content-Length" in body["error"]


def test_the_service_still_answers_after_bad_requests(sidecar):
    assert sidecar.call("GET", "/health")[0] == 200


# --------------------------------------------------------------------------- check

def test_check_passes_a_good_edit_without_rendering(sidecar, edit):
    before = sidecar.call("GET", "/jobs")[1]
    status, body = sidecar.call("POST", "/check", {"edit": edit()})
    assert (status, body) == (200, {"ok": True, "problems": []})
    assert sidecar.call("GET", "/jobs")[1] == before


def test_check_lists_every_problem_at_once(sidecar, edit, media):
    bad = edit(overlays=[{"preset": "nope", "text": "X", "at": 0.0, "until": 0.2}],
               audio={"bed": {"path": str(media / "missing.wav")}})
    status, body = sidecar.call("POST", "/check", {"edit": bad})
    assert status == 200 and body["ok"] is False
    assert sorted(p["where"] for p in body["problems"]) == ["edit:audio/bed/path", "edit:overlays/0/preset"]


def test_check_reports_warnings_on_an_edit_that_passes(sidecar, edit):
    status, body = sidecar.call("POST", "/check", {"edit": edit(flashes=[5.0])})
    assert body["ok"] is True
    assert [(p["where"], p["severity"]) for p in body["problems"]] == [("edit:flashes/0", "warning")]


def test_check_takes_the_style_from_the_body_over_the_edits_own(sidecar, edit):
    e = edit(overlays=[{"preset": "title", "text": "X", "at": 0.0, "until": 0.2}])  # a car wash preset
    assert sidecar.call("POST", "/check", {"edit": e})[1]["ok"] is False
    assert sidecar.call("POST", "/check", {"edit": e, "style": "car-wash-infomercial"})[1]["ok"] is True


@pytest.mark.parametrize("style", ["no-such-style", "../styles/hybrid-proof", 5, ["hybrid-proof"]])
def test_check_refuses_a_style_that_is_not_a_style_id(sidecar, edit, style):
    status, body = sidecar.call("POST", "/check", {"edit": edit(), "style": style})
    assert status == 200 and body["ok"] is False
    assert "no style" in body["problems"][0]["message"]


@pytest.mark.parametrize("body", [{}, {"edit": "sample.edit.json"}, {"edit": None}])
def test_check_needs_an_edit_object(sidecar, body):
    status, reply = sidecar.call("POST", "/check", body)
    assert status == 400 and "'edit' object" in reply["error"]


# --------------------------------------------------------------------------- jobs that are refused

@pytest.mark.parametrize("change, reason", [
    ({"kind": "upload"}, "'kind' must be one of"),
    ({"kind": None}, "'kind' must be one of"),
    ({"output": "/tmp/x"}, "unknown key(s) ['output']"),
    ({"workers": 0}, "'workers'"), ({"workers": 65}, "'workers'"), ({"workers": "4"}, "'workers'"),
    ({"workers": True}, "'workers'"), ({"workers": 2.5}, "'workers'"),
    ({"edit": []}, "'edit' object"),
    ({"from": "20260101-000000-abcd"}, "'edit' or 'from', not both"),
    ({"notify": "http://example.org/told"}, "'notify'"), ({"notify": "https://127.0.0.1/told"}, "'notify'"),
    ({"notify": "http://127.0.0.1.example.org/told"}, "'notify'"), ({"notify": 5}, "'notify'"),
    ({"title": ""}, "'title'"), ({"title": "x" * 201}, "'title'"), ({"title": 5}, "'title'"),
    ({"source": {"kind": "folder"}}, "'source' belongs to an arrange job"),
    ({"local": True}, "'local' belongs to an arrange job"),
    ({"kind": "arrange"}, "an arrange job takes"),
])
def test_a_malformed_job_is_a_400_and_nothing_is_queued(sidecar, edit, change, reason):
    before = sorted(p.name for p in sidecar.out_dir.iterdir())
    status, body = sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(), **change})
    assert status == 400 and reason in body["error"]
    assert sorted(p.name for p in sidecar.out_dir.iterdir()) == before


@pytest.mark.parametrize("body, status, reason", [
    ({}, 400, "'source' object with a 'kind'"),
    ({"source": "clips/"}, 400, "'source' object with a 'kind'"),
    ({"source": {"folder": "clips/"}}, 400, "'source' object with a 'kind'"),
    ({"source": {"kind": "folder"}, "options": [1]}, 400, "'options' must be an object"),
    ({"source": {"kind": "folder"}, "local": "yes"}, 400, "'local' must be true or false"),
    ({"source": {"kind": "folder"}, "workers": 2}, 400, "not 'workers'"),
    ({"source": {"kind": "folder"}, "style": "no-such-style"}, 422, "no style 'no-such-style'"),
    ({"source": {"kind": "folder"}, "style": None}, 422, "needs the id of one"),
])
def test_a_malformed_arrange_job_is_refused_and_nothing_is_queued(sidecar, body, status, reason):
    before = sorted(p.name for p in sidecar.out_dir.iterdir())
    got, reply = sidecar.call("POST", "/jobs", {"kind": "arrange", "style": STYLE, **body})
    assert got == status and reason in reply["error"]
    if status == 422:
        assert STYLE in reply["styles"]
    assert sorted(p.name for p in sidecar.out_dir.iterdir()) == before


def test_from_needs_a_job_that_is_there(sidecar):
    status, body = sidecar.call("POST", "/jobs", {"kind": "full", "from": "20260101-000000-abcd"})
    assert status == 404 and "no job '20260101-000000-abcd' to take the cut from" in body["error"]
    status, body = sidecar.call("POST", "/jobs", {"kind": "full", "from": 7})
    assert status == 404


def test_from_takes_an_arrange_job_only(sidecar, edit):
    other = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(src="junk.mp4")})[1]["id"])
    status, body = sidecar.call("POST", "/jobs", {"kind": "full", "from": other["id"]})
    assert status == 409 and "is a render job" in body["error"]


def test_a_bad_edit_is_refused_at_once_with_every_problem(sidecar, edit, media):
    before = sorted(p.name for p in sidecar.out_dir.iterdir())
    bad = edit(src="missing.mov", overlays=[{"preset": "nope", "text": "X", "at": 0.0, "until": 0.2}])
    status, body = sidecar.call("POST", "/jobs", {"kind": "render", "edit": bad})
    assert status == 422
    assert sorted(p["where"] for p in body["problems"]) == ["edit:overlays/0/preset", "edit:shots/0/src"]
    assert sorted(p.name for p in sidecar.out_dir.iterdir()) == before


def test_an_export_the_style_lacks_is_refused(sidecar, edit):
    status, body = sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(), "export": "cinema-8k"})
    assert status == 422 and body["problems"][0]["where"] == "edit:export"


def test_footage_outside_the_media_roots_is_refused(tmp_path, edit, media):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    s = Sidecar(tmp_path / "jobs", RENDER_PYTHON or sys.executable, env={"CANE_MEDIA_ROOTS": str(allowed)}).start()
    try:
        status, body = s.call("POST", "/jobs", {"kind": "render", "edit": edit()})
        check = s.call("POST", "/check", {"edit": edit()})[1]
    finally:
        s.stop()
    assert status == 422 and "outside the folders" in body["problems"][0]["message"]
    assert check["ok"] is False


@pytest.mark.parametrize("method, path", [("GET", "/jobs/20260101-000000-abcd"),
                                          ("POST", "/jobs/20260101-000000-abcd/cancel"),
                                          ("POST", "/jobs/20260101-000000-abcd"), ("POST", "/styles")])
def test_unknown_jobs_and_routes_are_404(sidecar, method, path):
    status, body = sidecar.call(method, path, {} if method == "POST" else None)
    assert status == 404 and body["error"]


def test_deleting_a_job_that_is_not_there_is_a_404(sidecar):
    status, body = sidecar.call("DELETE", "/jobs/20260101-000000-abcd")
    assert status == 404 and "no job" in body["error"]
    assert sidecar.call("DELETE", "/jobs")[0] == 404


@pytest.mark.parametrize("wait_s", ["soon", "1s", "nan"])
def test_a_wait_that_is_not_a_number_of_seconds_is_a_400_or_no_wait(sidecar, edit, wait_s):
    job = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(src="junk.mp4")})[1]["id"])
    status, body = sidecar.call("GET", f"/jobs/{job['id']}?wait_s={wait_s}")
    if wait_s == "nan":
        assert (status, body) == (200, job)
    else:
        assert status == 400 and "'wait_s'" in body["error"]


# --------------------------------------------------------------------------- jobs that run

def test_a_finished_job_is_answered_at_once_however_long_the_wait(sidecar, edit):
    job = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(src="junk.mp4")})[1]["id"])
    began = time.monotonic()
    assert sidecar.call("GET", f"/jobs/{job['id']}?wait_s=25")[1] == job
    assert sidecar.call("GET", f"/jobs/{job['id']}?wait_s=9999")[1] == job
    assert time.monotonic() - began < 3


def test_a_read_with_wait_s_is_held_until_the_job_moves(sidecar, edit):
    body = {"kind": "render", "edit": edit(src="junk.mp4")}
    ahead = [sidecar.call("POST", "/jobs", body)[1] for _ in range(2)]
    job = sidecar.call("POST", "/jobs", body)[1]
    assert job["status"] == "queued"
    seen, reads = ["queued"], 0
    deadline = time.time() + 90
    while seen[-1] != "failed" and time.time() < deadline:
        now = sidecar.call("GET", f"/jobs/{job['id']}?wait_s=25", timeout=40)[1]["status"]
        reads += 1
        if now != seen[-1]:
            seen.append(now)
    assert seen[-1] == "failed" and seen[0] == "queued"
    assert reads <= 4   # one answer per change (plus slack for a stage), not a poll
    for j in ahead:
        sidecar.wait(j["id"])


def test_a_finished_job_is_deleted_with_its_folder(sidecar, edit):
    job = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(src="junk.mp4")})[1]["id"])
    folder = sidecar.out_dir / job["id"]
    assert folder.is_dir()
    assert sidecar.call("DELETE", f"/jobs/{job['id']}") == (200, {"removed": [job["id"]]})
    assert not folder.exists()
    assert sidecar.call("GET", f"/jobs/{job['id']}")[0] == 404
    assert job["id"] not in [j["id"] for j in sidecar.call("GET", "/jobs")[1]["jobs"]]
    assert sidecar.call("DELETE", f"/jobs/{job['id']}")[0] == 404


def test_title_and_notify_are_kept_on_the_job_and_every_change_is_posted(sidecar, edit, listener):
    body = {"kind": "render", "edit": edit(src="junk.mp4"), "title": "  First look  ", "notify": listener.url}
    status, job = sidecar.call("POST", "/jobs", body)
    assert status == 202 and (job["title"], job["notify"]) == ("First look", listener.url)
    done = sidecar.wait(job["id"])
    posts = listener.wait_for("failed")
    statuses = [p["status"] for p in posts]
    assert statuses[:2] == ["queued", "running"] and statuses[-1] == "failed"
    assert set(statuses[2:-1]) <= {"running"}   # progress told in between: the frame count, before the footage failed
    assert all(p["id"] == job["id"] for p in posts) and posts[-1]["error"] == done["error"]


def test_a_notify_address_nobody_listens_on_does_not_fail_the_job(sidecar, edit):
    body = {"kind": "render", "edit": edit(src="junk.mp4"), "notify": f"http://localhost:{free_port()}/told"}
    job = sidecar.wait(sidecar.call("POST", "/jobs", body)[1]["id"])
    assert job["status"] == "failed" and "notify" not in job["error"]
    if RENDER_PYTHON:
        assert "ffprobe failed" in job["error"]   # its own reason
    assert sidecar.call("GET", "/health")[0] == 200


def test_an_arrange_job_is_queued_and_ends_with_the_arrangers_word(sidecar, tmp_path):
    """Whatever the arranger makes of a source it cannot use, the job says so in words: a plan
    that is not ok when the arranger is there, a plain failure when this copy has none."""
    body = {"kind": "arrange", "source": {"kind": "no-such-kind"}, "style": STYLE, "options": {"name": "first-look"},
            "title": "First look"}
    status, job = sidecar.call("POST", "/jobs", body)
    assert status == 202
    assert (job["kind"], job["name"], job["title"], job["style"], job["from"]) == ("arrange", "first-look", "First look", STYLE, None)
    request = json.loads((sidecar.out_dir / job["id"] / "request.json").read_text())
    assert request == {"kind": "arrange", "source": {"kind": "no-such-kind"}, "style": STYLE,
                       "options": {"name": "first-look"}, "local": False}
    job = sidecar.wait(job["id"])
    if (ROOT / "cane" / "arrange.py").is_file():
        assert job["status"] == "done", job
        assert job["result"]["ok"] is False and job["result"]["problems"]
        status, body = sidecar.call("POST", "/jobs", {"kind": "full", "from": job["id"]})
        assert status == 422 and body["problems"] == job["result"]["problems"]
    else:
        assert job["status"] == "failed" and "cane/arrange.py" in job["error"]


def test_a_job_whose_footage_cannot_be_decoded_fails_and_the_service_carries_on(sidecar, edit):
    status, job = sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(src="junk.mp4")})
    assert status == 202 and job["status"] in ("queued", "running")
    job = sidecar.wait(job["id"])
    assert job["status"] == "failed" and job["error"] and job["log_tail"]
    if RENDER_PYTHON:
        assert "ffprobe failed" in job["error"]
    assert sidecar.call("GET", "/health")[0] == 200


@needs_render_python
def test_a_render_job_runs_to_done_and_leaves_its_video_in_its_own_folder(sidecar, edit, media):
    body = {"kind": "render", "edit": edit(audio={"bed": {"path": str(media / "tone.wav")}}), "workers": 2}
    status, job = sidecar.call("POST", "/jobs", body)
    assert status == 202
    assert (job["kind"], job["name"], job["style"]) == ("render", "t", STYLE)
    folder = sidecar.out_dir / job["id"]
    assert job["dir"] == str(folder)

    job = sidecar.wait(job["id"])
    assert job["status"] == "done" and job["error"] is None
    assert job["created"] <= job["started"] <= job["finished"]
    result = job["result"]
    assert result["out"] == str(folder / "t.mp4")
    assert (result["frames"], result["size"], result["fps"], result["export"]) == (9, [1080, 1920], 30, "short-1080p30")
    video = ffprobe(result["out"], "stream=width,height,nb_read_frames", "v:0")["streams"][0]
    assert (video["width"], video["height"], int(video["nb_read_frames"])) == (1080, 1920, 9)

    request = json.loads((folder / "request.json").read_text())
    assert request["options"] == {"alpha_clips": False, "melt_render": False, "workers": 2}
    assert json.loads((folder / "job.json").read_text())["status"] == "done"
    assert json.loads((folder / "result.json").read_text()) == {"ok": True, "result": result}
    assert json.loads((folder / "progress.json").read_text())["stage"] == "frames"
    assert job["id"] in [j["id"] for j in sidecar.call("GET", "/jobs")[1]["jobs"]]


@needs_render_python
def test_relative_footage_starts_at_the_packs_folder_and_export_can_be_overridden(sidecar, media, tmp_path):
    """Outside Guaardvark a relative path in an edit sent over the API starts at the pack's root."""
    rel = os.path.relpath(media / "red.mov", ROOT)
    e = {"schema": "gx.edit/1", "name": "wide", "style": STYLE, "shots": [{"src": rel, "dur": 0.1}]}
    status, job = sidecar.call("POST", "/jobs", {"kind": "render", "edit": e, "export": "wide-1080p30"})
    assert status == 202
    job = sidecar.wait(job["id"])
    assert job["status"] == "done", job
    assert job["result"]["size"] == [1920, 1080]
    request = json.loads((Path(job["dir"]) / "request.json").read_text())
    assert request["edit"]["shots"][0]["src"] == str(media / "red.mov")
    assert request["edit"]["export"] == "wide-1080p30"


@needs_render_python
def test_a_project_job_writes_a_shotcut_project_and_its_lettering_clips(sidecar, edit):
    e = edit(overlays=[{"preset": "hook", "text": "HI", "at": 0.0, "until": 0.2}])
    job = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "project", "edit": e})[1]["id"])
    assert job["status"] == "done", job
    result = job["result"]
    folder = Path(job["dir"])
    assert result["project"] == str(folder / "t.mlt")
    assert (result["frames"], result["video_tracks"], result["audio_tracks"], result["alpha_clips"]) == (9, 2, 0, 1)
    root = ET.parse(result["project"]).getroot()
    assert root.find("tractor").get("out") == "8"
    assert (folder / "alpha" / "t_ov00_hook.mov").is_file()
    assert "out" not in result  # no melt render unless asked for


@needs_render_python
def test_a_running_job_shows_progress_then_cancel_ends_its_processes(sidecar, edit, queued):
    long = {"kind": "render", "edit": edit(dur=600), "workers": 1}
    first = queued(long)
    second = queued(long)

    job = sidecar.wait(first["id"], states=("running",))
    while not job.get("progress"):   # the total is told as the render begins, before any frame is back
        job = sidecar.call("GET", f"/jobs/{first['id']}?wait_s=25", timeout=40)[1]
        assert job["status"] == "running"
    assert job["progress"]["stage"] == "frames" and job["progress"]["total"] == 18000
    deadline = time.time() + 300             # the first frames come back together, a batch at a time
    while not job["progress"]["done"] and time.time() < deadline:
        time.sleep(0.2)
        job = sidecar.call("GET", f"/jobs/{first['id']}")[1]
    assert 0 < job["progress"]["done"] < 18000
    assert sidecar.call("GET", f"/jobs/{second['id']}")[1]["status"] == "queued"
    assert sidecar.call("GET", "/health")[1]["jobs"] == {"queued": 1, "running": 1}
    assert sidecar.job_pids()                # the job and the workers it forked
    assert len(sidecar.job_groups()) == 1
    record = json.loads((sidecar.out_dir / first["id"] / "job.json").read_text())
    assert record["attempt"] == 1 and record["pid"] in sidecar.job_pids()
    for job_id in (first["id"], second["id"]):   # neither a running job nor a waiting one can be deleted
        status, refused = sidecar.call("DELETE", f"/jobs/{job_id}")
        assert status == 409 and refused["busy"] == [job_id] and "cancel it first" in refused["error"]
        assert (sidecar.out_dir / job_id).is_dir()

    status, waiting = sidecar.call("POST", f"/jobs/{second['id']}/cancel", {})
    assert status == 200 and waiting["status"] == "cancelled" and waiting["started"] is None
    status, running = sidecar.call("POST", f"/jobs/{first['id']}/cancel", {})
    assert status == 200 and running["status"] == "cancelled"

    deadline = time.time() + 20
    while sidecar.job_pids() and time.time() < deadline:
        time.sleep(0.05)
    assert sidecar.job_pids() == []          # the job, its workers and its ffmpeg are gone
    time.sleep(0.3)
    for job_id in (first["id"], second["id"]):
        job = sidecar.call("GET", f"/jobs/{job_id}")[1]
        assert job["status"] == "cancelled" and job["result"] is None
        assert json.loads((Path(job["dir"]) / "job.json").read_text())["status"] == "cancelled"
    assert not (sidecar.out_dir / second["id"] / "log.txt").exists()
    assert sidecar.call("GET", "/health")[1]["jobs"] == {"queued": 0, "running": 0}
    # Cancelling again changes nothing, and the next job still runs.
    assert sidecar.call("POST", f"/jobs/{first['id']}/cancel", {})[1]["status"] == "cancelled"
    after = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=0.1)})[1]["id"])
    assert after["status"] == "done"


@needs_render_python
def test_a_full_job_makes_the_video_and_the_shotcut_project_and_tells_the_listener_as_frames_advance(sidecar, edit, media,
                                                                                                     listener):
    e = edit(dur=1.0, audio={"bed": {"path": str(media / "tone.wav")}},
             overlays=[{"preset": "hook", "text": "HI", "at": 0.0, "until": 0.5}])
    status, job = sidecar.call("POST", "/jobs", {"kind": "full", "edit": e, "workers": 1, "notify": listener.url})
    assert status == 202 and job["kind"] == "full"
    folder = sidecar.out_dir / job["id"]
    seen = set()
    while job["status"] in ("queued", "running"):
        job = sidecar.call("GET", f"/jobs/{job['id']}?wait_s=25", timeout=40)[1]
        seen.add((job["status"], (job.get("progress") or {}).get("stage")))
    assert job["status"] == "done", job
    assert {("running", "frames"), ("done", None)} <= seen   # the held reads saw the stages go by

    result = job["result"]
    assert (result["kind"], result["out"], result["project"]) == ("full", str(folder / "t.mp4"), str(folder / "t.mlt"))
    assert (result["frames"], result["size"], result["fps"]) == (30, [1080, 1920], 30)
    kinds = [st["codec_type"] for st in ffprobe(result["out"], "stream=codec_type")["streams"]]
    assert sorted(kinds) == ["audio", "video"]
    root = ET.parse(result["project"]).getroot()
    assert root.find("tractor").get("out") == "29"
    assert (folder / "alpha" / "t_ov00_hook.mov").is_file()
    assert not list(folder.glob("*.part")) and not (folder / "work" / "t.mlt").exists()   # nothing left half named

    posts = listener.wait_for("done")
    statuses = [p["status"] for p in posts]
    assert statuses[:2] == ["queued", "running"] and statuses[-1] == "done" and set(statuses[2:-1]) <= {"running"}
    assert posts[-1]["result"] == result and posts[-1]["error"] is None
    moving = [p["progress"] for p in posts if p["status"] == "running" and p["progress"]]
    assert moving and all(set(m) == {"stage", "done", "total", "at"} for m in moving)
    came = [t for t, p in zip(listener.times, posts) if p["status"] == "running"][1:]   # after the change to running
    assert all(b - a >= 0.3 for a, b in zip(came, came[1:]))   # progress at most twice a second, give or take the wire


@needs_render_python
def test_a_cut_is_rendered_from_the_arrange_job_that_made_it_and_deleted_with_it(tmp_path, edit, media):
    """The arrange job is written by hand, as the arranger leaves one: a plan that is ok, the edit
    and the folders it reads. Those folders are outside the media roots, so only `from` reaches them."""
    out = tmp_path / "jobs"
    cut = edit(dur=0.2)
    for job_id, carried in (("20260101-000000-aaaa", cut), ("20260101-000001-bbbb", "edit.json")):
        folder = out / job_id
        folder.mkdir(parents=True)
        (folder / "edit.json").write_text(json.dumps(cut))
        plan = {"kind": "arrange", "ok": True, "edit": carried if isinstance(carried, dict) else str(folder / carried),
                "roots": [str(media)], "problems": []}
        (folder / "job.json").write_text(json.dumps({
            "id": job_id, "kind": "arrange", "name": "t", "style": STYLE, "status": "done", "created": 1.0, "started": 2.0,
            "finished": 3.0, "dir": str(folder), "result": plan, "error": None}))
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    s = Sidecar(out, RENDER_PYTHON, env={"CANE_MEDIA_ROOTS": str(allowed)}).start()
    try:
        assert s.call("POST", "/jobs", {"kind": "full", "edit": cut})[0] == 422   # not reachable on its own
        status, full = s.call("POST", "/jobs", {"kind": "full", "from": "20260101-000000-aaaa", "workers": 2})
        assert status == 202 and (full["from"], full["style"]) == ("20260101-000000-aaaa", STYLE)
        assert json.loads((out / full["id"] / "request.json").read_text())["roots"] == [str(media)]
        status, project = s.call("POST", "/jobs", {"kind": "project", "from": "20260101-000001-bbbb"})
        assert status == 202 and project["from"] == "20260101-000001-bbbb"

        status, refused = s.call("DELETE", "/jobs/20260101-000000-aaaa")   # the job made from it is not finished
        assert status == 409 and refused["busy"] == [full["id"]]
        full, project = s.wait(full["id"]), s.wait(project["id"])
        assert full["status"] == "done", full
        assert project["status"] == "done", project
        assert Path(full["result"]["out"]).is_file() and Path(full["result"]["project"]).is_file()

        status, removed = s.call("DELETE", "/jobs/20260101-000000-aaaa")
        assert status == 200 and removed == {"removed": ["20260101-000000-aaaa", full["id"]]}
        assert sorted(p.name for p in out.iterdir()) == sorted(["20260101-000001-bbbb", project["id"]])
    finally:
        s.stop()


@needs_render_python
def test_a_job_cut_off_by_the_service_dying_runs_again_and_finishes(tmp_path, edit):
    out = tmp_path / "jobs"
    s = Sidecar(out, RENDER_PYTHON).start()
    try:
        running = s.call("POST", "/jobs", {"kind": "full", "edit": edit(dur=1.0), "workers": 1})[1]
        waiting = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=0.1), "workers": 1})[1]
        deadline = time.time() + 60
        while time.time() < deadline:
            job = s.call("GET", f"/jobs/{running['id']}")[1]
            if job["status"] == "running" and (job.get("progress") or {}).get("done"):
                break
            time.sleep(0.05)
        first_pid = json.loads((out / running["id"] / "job.json").read_text())["pid"]
        assert first_pid in s.job_pids()
        s.kill()                            # kill -9: the job's own process is left drawing frames
        assert first_pid in s.job_pids()

        s.start()
        most = 0
        deadline = time.time() + 300
        while time.time() < deadline:
            most = max(most, len(s.job_groups()))
            jobs = {j["id"]: j for j in s.call("GET", "/jobs")[1]["jobs"]}
            if all(jobs[j["id"]]["status"] not in ("queued", "running") for j in (running, waiting)):
                break
            time.sleep(0.05)
        assert first_pid not in s.job_pids()
        assert most == 1                    # the leftover was ended before the job started again
        again, after = jobs[running["id"]], jobs[waiting["id"]]
        assert (again["status"], again["attempt"], again["pid"]) == ("done", 2, None), again
        assert Path(again["result"]["out"]).is_file() and Path(again["result"]["project"]).is_file()
        assert (after["status"], after["attempt"]) == ("done", 1), after   # it had not started; it kept its place
        assert again["finished"] <= after["started"]
    finally:
        s.stop()
    assert s.job_pids() == []


@needs_render_python
def test_a_job_cut_off_twice_is_listed_as_interrupted_and_left_alone(tmp_path, edit):
    out = tmp_path / "jobs"
    s = Sidecar(out, RENDER_PYTHON).start()
    try:
        done = s.wait(s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=0.1)})[1]["id"])
        long = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=600), "workers": 1})[1]
        for attempt in (1, 2):
            job = s.wait(long["id"], states=("running",))
            assert job["attempt"] == attempt
            s.stop() if attempt == 1 else s.kill()   # a stop that takes the job with it, then a crash that does not
            s.start()
        time.sleep(0.5)
        jobs = {j["id"]: j for j in s.call("GET", "/jobs")[1]["jobs"]}
        counts = s.call("GET", "/health")[1]["jobs"]
        assert s.job_pids() == []           # what the crash left was ended, and nothing was started
    finally:
        s.stop()
    assert jobs[done["id"]]["status"] == "done" and jobs[done["id"]]["result"] == done["result"]
    assert jobs[long["id"]]["status"] == "interrupted" and jobs[long["id"]]["attempt"] == 2
    assert "the service stopped 2 times" in jobs[long["id"]]["error"]
    assert counts == {"queued": 0, "running": 0}


@needs_render_python
@pytest.mark.parametrize("same_port", [True, False])
def test_a_second_copy_of_the_service_stops_without_touching_the_running_job(tmp_path, edit, same_port):
    """Started by mistake beside the one that is running, on its port or on another with the same
    jobs folder: it says why it stops, and the job the first one is running is still running."""
    out = tmp_path / "jobs"
    s = Sidecar(out, RENDER_PYTHON).start()
    try:
        job = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=600), "workers": 1})[1]
        s.wait(job["id"], states=("running",))
        record = json.loads((out / job["id"] / "job.json").read_text())
        env = {k: v for k, v in os.environ.items() if not k.startswith("CANE_") and k != "GUAARDVARK_ROOT"}
        env.update(CANE_PORT=str(s.port if same_port else free_port()), CANE_OUT=str(out))
        second = subprocess.run([RENDER_PYTHON, "-m", "cane.server"], cwd=str(ROOT), env=env, capture_output=True,
                                text=True, timeout=120)
        assert second.returncode == 1
        assert ("cannot listen on" if same_port else "is already using") in second.stderr
        assert "Traceback" not in second.stderr
        time.sleep(0.5)
        assert record["pid"] in s.job_pids() and len(s.job_groups()) == 1
        after = s.call("GET", f"/jobs/{job['id']}")[1]
        assert (after["status"], after["attempt"], after["pid"]) == ("running", 1, record["pid"])
        assert s.call("POST", f"/jobs/{job['id']}/cancel", {})[1]["status"] == "cancelled"
    finally:
        s.stop()
    assert s.job_pids() == []


@needs_render_python
def test_a_stop_that_ends_the_job_first_and_the_service_second_leaves_the_job_to_run_again(tmp_path, edit):
    """The order plugin/scripts/stop.sh works in. The job must not be recorded as failed in the
    moment between the two, and the job waiting behind it must not be started by a service on its way out."""
    out = tmp_path / "jobs"
    s = Sidecar(out, RENDER_PYTHON).start()
    try:
        long = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=600), "workers": 1})[1]
        behind = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=0.1), "workers": 1})[1]
        s.wait(long["id"], states=("running",))
        first_pid = json.loads((out / long["id"] / "job.json").read_text())["pid"]
        os.killpg(first_pid, signal.SIGTERM)
        s.proc.terminate()
        s.proc.wait(10)
        deadline = time.time() + 10
        while s.job_pids() and time.time() < deadline:
            time.sleep(0.05)
        on_disk = {j: json.loads((out / j / "job.json").read_text()) for j in (long["id"], behind["id"])}
        assert (on_disk[long["id"]]["status"], on_disk[long["id"]]["attempt"]) == ("running", 1)
        assert (on_disk[behind["id"]]["status"], on_disk[behind["id"]]["attempt"]) == ("queued", 0)
        assert not (out / behind["id"] / "log.txt").exists()

        s.start()
        again = s.wait(long["id"], states=("running",))
        assert again["attempt"] == 2 and again["pid"] != first_pid
        assert s.call("GET", f"/jobs/{behind['id']}")[1]["status"] == "queued"
        s.call("POST", f"/jobs/{long['id']}/cancel", {})
        after = s.wait(behind["id"])
        assert (after["status"], after["attempt"]) == ("done", 1), after
    finally:
        s.stop()
    assert s.job_pids() == []


PACK_PYTHON = ROOT / ".venv" / "bin" / "python"


@needs_render_python
@pytest.mark.skipif(not PACK_PYTHON.is_file(), reason="plugin/scripts/stop.sh asks the service who it is with the pack's .venv Python")
def test_the_stop_script_stops_the_service_on_its_port_and_no_other(tmp_path, edit):
    """plugin/scripts/stop.sh itself, with no pid file to go by: it ends the service that answers
    on its port and that service's job, leaves that job to run again, and touches neither a
    second service on this machine nor its job."""
    mine, other = Sidecar(tmp_path / "mine" / "jobs", RENDER_PYTHON), Sidecar(tmp_path / "other" / "jobs", RENDER_PYTHON)
    env = {k: v for k, v in os.environ.items() if not k.startswith("CANE_")}
    env["GUAARDVARK_ROOT"] = str(tmp_path / "host")   # where the script looks for its pid file: there is none

    def stop_script(port):
        script = subprocess.Popen(["bash", str(ROOT / "plugin" / "scripts" / "stop.sh")], env={**env, "CANE_PORT": str(port)},
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return script, script.communicate

    try:
        mine.start(), other.start()
        jobs = {}
        for s in (mine, other):
            jobs[s] = s.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=600), "workers": 1})[1]["id"]
            s.wait(jobs[s], states=("running",))
        script, said = stop_script(mine.port)
        mine.proc.wait(15)   # reaped here, as its parent; the script is waiting for it to be gone
        assert said(timeout=30)[0].strip() == f"citizen-cane stopped (pid {mine.proc.pid})" and script.returncode == 0
        deadline = time.time() + 10
        while mine.job_pids() and time.time() < deadline:
            time.sleep(0.05)
        assert mine.job_pids() == []
        left = json.loads((mine.out_dir / jobs[mine] / "job.json").read_text())
        assert (left["status"], left["attempt"]) == ("running", 1)   # not failed: the next start runs it again

        assert other.proc.poll() is None and len(other.job_groups()) == 1
        assert other.call("GET", f"/jobs/{jobs[other]}")[1]["status"] == "running"
        script, said = stop_script(mine.port)   # nothing answers there now
        assert said(timeout=30)[0].strip() == "citizen-cane not running" and script.returncode == 0
        assert other.proc.poll() is None and len(other.job_groups()) == 1

        mine.start()
        assert mine.wait(jobs[mine], states=("running",))["attempt"] == 2
    finally:
        mine.stop(), other.stop()
    assert mine.job_pids() == [] and other.job_pids() == []


@needs_render_python
def test_a_job_ended_from_outside_while_the_service_stays_fails_with_the_signal_named(sidecar, edit, queued):
    job = queued({"kind": "render", "edit": edit(dur=600), "workers": 1})
    sidecar.wait(job["id"], states=("running",))
    pid = json.loads((sidecar.out_dir / job["id"] / "job.json").read_text())["pid"]
    os.killpg(pid, signal.SIGKILL)   # as the system does when memory runs out
    job = sidecar.wait(job["id"])
    assert job["status"] == "failed" and job["error"] == "the job's process was ended by SIGKILL before it finished"
    after = sidecar.wait(sidecar.call("POST", "/jobs", {"kind": "render", "edit": edit(dur=0.1)})[1]["id"])
    assert after["status"] == "done"
