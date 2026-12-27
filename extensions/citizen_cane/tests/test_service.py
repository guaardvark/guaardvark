"""cane.service: what the tools, the job process and Guaardvark's API all call. Listing and
checking run anywhere; render(), project() and full() are marked `render` and draw real frames.
The client half is run against the real sidecar on a free port."""
import functools
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

from cane import config, jobs, service
from cane.style import ROOT, STYLES_DIR, load_style, style_files

from conftest import FFMPEG, FFPROBE, RENDER_PYTHON, ffprobe, free_port

render = pytest.mark.render
TITLE = {"preset": "title", "text": "HI", "at": 0.1, "until": 0.4}


@pytest.fixture
def cfg(tmp_path):
    return config.load({"CANE_OUT": str(tmp_path / "out")})


# --------------------------------------------------------------------------- styles

def test_every_style_file_is_listed_with_what_an_edit_may_name():
    listed = service.list_styles()
    assert [s["id"] for s in listed] == [p.stem for p in style_files()]
    for summary, path in zip(listed, style_files()):
        gx = load_style(path)["gx_style"]
        assert summary["default_export"] in summary["exports"]
        assert set(summary["exports"]) == set(gx["export"]["presets"])
        assert all(set(e) == {"w", "h", "fps"} for e in summary["exports"].values())
        assert summary["presets"] == sorted(gx["graphics"].get("presets", {}))
        assert summary["name"] and summary["description"]
        json.dumps(summary)


def test_the_car_wash_summary():
    car = next(s for s in service.list_styles() if s["id"] == "car-wash-infomercial")
    assert car["default_export"] == "short-4k60"
    assert car["exports"]["short-1080p30"] == {"w": 1080, "h": 1920, "fps": 30}
    assert {"title", "badge", "stamp", "price", "ff"} <= set(car["presets"])
    assert {"open", "pop", "slam"} <= set(car["cues"])
    assert next(s for s in service.list_styles() if s["id"] == "walkthrough")["cues"] == []


def test_a_style_is_fetched_by_its_id_only():
    assert service.get_style("walkthrough") == json.loads((STYLES_DIR / "walkthrough.json").read_text())
    for bad in ("no-such-style", "../styles/walkthrough", "walkthrough.json", ""):
        with pytest.raises(service.NotFound):
            service.get_style(bad)


# --------------------------------------------------------------------------- check

def test_check_passes_an_edit_whose_footage_exists(cfg, edit_for, tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"")
    assert service.check(edit_for(1.0), base=tmp_path, cfg=cfg) == {"ok": True, "problems": []}


def test_check_reports_every_error_and_no_warnings_with_them(cfg, edit_for, tmp_path):
    edit = edit_for(1.0, overlays=[{"preset": "nope", "at": 0.0, "until": 0.5}], flashes=[9.0])
    result = service.check(edit, base=tmp_path, cfg=cfg)
    assert result["ok"] is False
    assert [(p["where"], p["severity"]) for p in result["problems"]] == [
        ("edit:shots/0/src", "error"), ("edit:overlays/0/preset", "error")]


def test_check_can_skip_the_footage_and_still_warns(cfg, edit_for, tmp_path):
    result = service.check(edit_for(1.0, flashes=[9.0]), base=tmp_path, media=False, cfg=cfg)
    assert result["ok"] is True
    assert [(p["where"], p["severity"]) for p in result["problems"]] == [("edit:flashes/0", "warning")]


def test_check_reports_a_misspelled_key(cfg, edit_for, tmp_path):
    result = service.check({**edit_for(1.0), "overlay": []}, base=tmp_path, cfg=cfg)
    assert result["ok"] is False and "overlay" in result["problems"][0]["message"]


def test_check_starts_relative_paths_at_the_configs_base_and_keeps_to_its_media_roots(edit_for, tmp_path):
    host = tmp_path / "gv"
    host.mkdir()
    (host / "a.mp4").write_bytes(b"")
    cfg = config.load({"GUAARDVARK_ROOT": str(host), "CANE_OUT": str(tmp_path / "out")})
    assert service.check(edit_for(1.0), cfg=cfg)["ok"] is True
    (tmp_path / "b.mp4").write_bytes(b"")
    outside = edit_for(1.0)
    outside["shots"][0]["src"] = str(tmp_path / "b.mp4")
    result = service.check(outside, cfg=cfg)
    assert result["ok"] is False and "outside the folders" in result["problems"][0]["message"]


def test_check_takes_a_style_id_over_the_edits_own(cfg, edit_for, tmp_path):
    edit = edit_for(1.0, overlays=[{"preset": "title", "text": "X", "at": 0.0, "until": 0.5}])
    assert service.check(edit, base=tmp_path, media=False, cfg=cfg)["ok"] is True
    other = service.check(edit, style_id="walkthrough", base=tmp_path, media=False, cfg=cfg)
    assert other["ok"] is False and {p["where"] for p in other["problems"]} == {"edit:export", "edit:overlays/0/preset"}


# --------------------------------------------------------------------------- render and project

@render
def test_render_returns_what_it_made_and_reports_progress(tiny_style, tiny_edit, media, tmp_path):
    edit = tiny_edit(("ramp.mov", 1.5), overlays=[TITLE], audio={"bed": {"path": str(media / "tone.wav")}})
    seen = []
    result = service.render(edit, tiny_style, tmp_path, workers=2, progress=lambda *a: seen.append(a))
    assert result["out"] == str(tmp_path / "t.mp4")
    assert {k: result[k] for k in ("kind", "name", "style", "seconds", "frames", "export", "size", "fps")} == {
        "kind": "render", "name": "t", "style": "car-wash-infomercial", "seconds": 1.5, "frames": 45, "export": "tiny",
        "size": [180, 320], "fps": 30}
    assert set(result["audio"]) == {"input_lufs", "gain_db"} and "alpha_clips" not in result
    assert all(stage == "frames" and total == 45 for stage, _, total in seen)
    assert [n for _, n, _ in seen] == [0, 32, 45]   # the total is told before the first frames come back
    assert int(ffprobe(result["out"], "stream=nb_read_frames", "v:0")["streams"][0]["nb_read_frames"]) == 45
    json.dumps(result, allow_nan=False)


@render
def test_render_can_choose_the_export_and_add_the_alpha_clips(tiny_style, tiny_edit, tmp_path):
    seen = []
    result = service.render(tiny_edit(("ramp.mov", 0.5), overlays=[TITLE]), tiny_style, tmp_path, export="tiny-wide",
                            alpha_clips=True, workers=2, progress=lambda *a: seen.append(a))
    assert (result["export"], result["size"]) == ("tiny-wide", [320, 180])
    assert seen[-1] == ("alpha clips", 0, 0)
    assert [r["path"] for r in result["alpha_clips"]] == [str(tmp_path / "alpha" / "t_ov00_title.mov")]
    video = ffprobe(result["alpha_clips"][0]["path"], "stream=width,height", "v:0")["streams"][0]
    assert (video["width"], video["height"]) == (320, 180)


@render
def test_an_edit_with_a_frame_of_its_own_is_named_by_that_frame_in_both_results(tiny_style, tiny_edit, tmp_path, cfg):
    own = {"like": "tiny", "w": 96, "h": 64, "fps": 16}
    edit = {**tiny_edit(("ramp.mov", 0.5)), "export": own, "layout": [96, 64]}
    made = service.full(edit, tiny_style, tmp_path, workers=2, cfg=cfg)
    assert (made["export"], made["size"], made["fps"], made["frames"]) == (own, [96, 64], 16, 8)
    video = ffprobe(made["out"], "stream=width,height,avg_frame_rate", "v:0")["streams"][0]
    assert (video["width"], video["height"], video["avg_frame_rate"]) == (96, 64, "16/1")
    assert service.project(edit, tiny_style, tmp_path / "p", workers=2, cfg=cfg)["export"] == own


@render
def test_project_writes_the_project_its_lettering_and_the_mix_it_measured(tiny_style, tiny_edit, media, tmp_path, cfg):
    edit = tiny_edit(("ramp.mov", 1.0), ("tall.mov", 0.5), overlays=[TITLE], flashes=[1.0],
                     audio={"bed": {"path": str(media / "tone.wav")}, "stings": [{"cue": "pop", "at": 0.5}]})
    seen = []
    result = service.project(edit, tiny_style, tmp_path, workers=2, cfg=cfg, progress=lambda *a: seen.append(a))
    assert result == {"kind": "project", "name": "t", "style": "car-wash-infomercial",
                      "project": str(tmp_path / "t.mlt"), "frames": 45, "export": "tiny", "size": [180, 320],
                      "fps": 30, "video_tracks": 3, "audio_tracks": 2, "alpha_clips": 1,
                      "master_gain_db": result["master_gain_db"]}
    assert [s for s, _, _ in seen] == ["alpha clips", "audio"]
    assert (tmp_path / "alpha" / "t_ov00_title.mov").is_file() and (tmp_path / "work" / "t_mix.wav").is_file()
    info = json.loads((tmp_path / "work" / "t_mlt.json").read_text())
    assert info["path"] == result["project"] and len(info["shots"]) == 2
    # The gain that brings the direct mix to the style's loudness rides on every clip in the project.
    text = (tmp_path / "t.mlt").read_text()
    music = tiny_style["gx_style"]["audio"]["music_gain_db"]
    assert f'<property name="level">0={music + result["master_gain_db"]:.2f}</property>' in text


@render
def test_project_with_melt_render_adds_melts_video(tiny_style, tiny_edit, tmp_path):
    melt = shutil.which(config.load({}).melt) or shutil.which("melt")
    if not melt:
        pytest.skip("melt is not installed")
    cfg = config.load({"CANE_MELT": melt, "CANE_OUT": str(tmp_path / "out")})
    seen = []
    result = service.project(tiny_edit(("ramp.mov", 0.5)), tiny_style, tmp_path, melt_render=True, workers=2, cfg=cfg,
                             progress=lambda *a: seen.append(a))
    assert (result["out"], result["melt"]) == (str(tmp_path / "t_melt.mp4"), melt)
    assert seen[-1] == ("melt", 0, 0)
    streams = {s["codec_type"]: s for s in ffprobe(result["out"], "stream=codec_type,codec_name,width,height,nb_read_frames")["streams"]}
    assert (streams["video"]["codec_name"], streams["video"]["width"], streams["video"]["nb_read_frames"]) == ("h264", 180, "15")
    assert streams["audio"]["codec_name"] == "aac"


@render
def test_a_melt_that_fails_is_reported_with_its_exit_code(tiny_style, tiny_edit, tmp_path):
    """/bin/false stands in for a melt that cannot render: it is a real program that exits 1."""
    false = shutil.which("false")
    if not false:
        pytest.skip("no 'false' program on this machine")
    cfg = config.load({"CANE_MELT": false, "CANE_OUT": str(tmp_path / "out")})
    with pytest.raises(RuntimeError, match=r"melt \(.*false\) failed with exit 1"):
        service.project(tiny_edit(("ramp.mov", 0.2)), tiny_style, tmp_path, melt_render=True, workers=2, cfg=cfg)
    assert (tmp_path / "t.mlt").is_file()   # the project itself was written


@render
def test_full_makes_the_video_and_the_project_of_the_same_cut_in_one_folder(tiny_style, tiny_edit, media, tmp_path, cfg):
    edit = tiny_edit(("ramp.mov", 1.0), overlays=[TITLE], audio={"bed": {"path": str(media / "tone.wav")}})
    seen = []
    result = service.full(edit, tiny_style, tmp_path, workers=2, cfg=cfg, progress=lambda *a: seen.append(a))
    assert (result["kind"], result["out"], result["project"]) == ("full", str(tmp_path / "t.mp4"), str(tmp_path / "t.mlt"))
    assert {k: result[k] for k in ("name", "style", "frames", "size", "fps", "video_tracks", "audio_tracks", "alpha_clips")} == {
        "name": "t", "style": "car-wash-infomercial", "frames": 30, "size": [180, 320], "fps": 30, "video_tracks": 2,
        "audio_tracks": 1, "alpha_clips": 1}
    assert list(dict.fromkeys(stage for stage, _, _ in seen)) == ["frames", "alpha clips", "audio"]
    kinds = sorted(st["codec_type"] for st in ffprobe(result["out"], "stream=codec_type")["streams"])
    assert kinds == ["audio", "video"]
    assert "<mlt" in (tmp_path / "t.mlt").read_text()
    # Each output was made under another name and moved into place: only whole files carry the names callers read.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["alpha", "t.mlt", "t.mp4", "work"]
    json.dumps(result, allow_nan=False)


# --------------------------------------------------------------------------- arrange

def test_arrange_says_plainly_when_this_copy_has_no_arranger(tmp_path, cfg, monkeypatch):
    monkeypatch.setitem(sys.modules, "cane.arrange", None)   # how a missing cane/arrange.py imports
    with pytest.raises(service.Unavailable, match=r"the arranger \(cane/arrange.py\) is not in this copy"):
        service.arrange({"kind": "folder", "folder": str(tmp_path)}, "walkthrough", {}, out_dir=tmp_path / "cut", cfg=cfg)


def test_arrange_does_not_hide_an_import_the_arranger_itself_lacks(tmp_path, cfg, monkeypatch):
    """Only the arranger being absent is 'not in this copy'; a module it needs is its own error."""
    import builtins
    real = builtins.__import__

    def without_a_dependency(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 1 and fromlist == ("arrange",):
            raise ModuleNotFoundError("No module named 'librosa'", name="librosa")
        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", without_a_dependency)
    with pytest.raises(ModuleNotFoundError, match="librosa"):
        service.arrange({"kind": "folder"}, "walkthrough", {}, out_dir=tmp_path / "cut", cfg=cfg)


def test_arrange_calls_the_arranger_as_the_contract_says_and_marks_the_plan(tmp_path, cfg, monkeypatch):
    """The arranger is another module's; a stand-in records the call this side of the seam makes."""
    import types
    calls = []
    stand_in = types.ModuleType("cane.arrange")
    stand_in.build = lambda *a, **kw: (calls.append((a, kw)), {"ok": True, "edit": {"name": "t"}})[1]
    monkeypatch.setitem(sys.modules, "cane.arrange", stand_in)
    monkeypatch.setattr("cane.arrange", stand_in, raising=False)
    progress = lambda *a: None  # noqa: E731
    source = {"kind": "long_take", "id": "latest"}
    plan = service.arrange(source, "walkthrough", None, out_dir=tmp_path / "cut", cfg=cfg, progress=progress)
    assert plan == {"ok": True, "edit": {"name": "t"}, "kind": "arrange"}
    assert calls == [((source, "walkthrough", {}), {"out_dir": tmp_path / "cut", "cfg": cfg, "progress": progress})]
    assert (tmp_path / "cut").is_dir()


# --------------------------------------------------------------------------- the sidecar's client

needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg and ffprobe are not installed")


@pytest.fixture
def running(sidecar, monkeypatch):
    """The client pointed at the real sidecar on its free port."""
    monkeypatch.delenv("CANE_PORT", raising=False)
    monkeypatch.setenv("CANE_SERVICE_URL", sidecar.url)
    return sidecar


@pytest.fixture
def nothing_there(monkeypatch):
    monkeypatch.delenv("CANE_SERVICE_URL", raising=False)
    monkeypatch.setenv("CANE_PORT", str(free_port()))


@pytest.fixture
def junk_job(media):
    """A job that passes every check and fails at once when it runs: its footage is not a video."""
    return {"kind": "render", "edit": {"schema": "gx.edit/1", "name": "t", "style": "hybrid-proof",
                                       "export": "short-1080p30", "shots": [{"src": str(media / "junk.mp4"), "dur": 0.2}]}}


def test_the_address_is_the_url_variable_then_the_port_variable_then_the_packs_own_port():
    assert service.service_url({}) == f"http://127.0.0.1:{config.DEFAULT_PORT}"
    assert service.service_url({"CANE_PORT": "9001"}) == "http://127.0.0.1:9001"
    assert service.service_url({"CANE_PORT": "9001", "CANE_SERVICE_URL": "http://localhost:9002/"}) == "http://localhost:9002"


def test_the_client_needs_nothing_outside_the_standard_library():
    """Any Python can call the sidecar: Guaardvark's backend, an MCP server, a script."""
    code = ("import sys; before = set(sys.modules); from cane import service; "
            "third = sorted(m for m in set(sys.modules) - before if m.split('.')[0] in ('requests', 'urllib3', 'httpx', 'skia', 'numpy')); "
            "print(third)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout.strip() == "[]", r.stderr[-800:]
    text = (ROOT / "cane" / "service.py").read_text()
    assert "import requests" not in text and "urllib.request" in text


@needs_ffmpeg
def test_about_is_the_sidecars_health(running):
    about = service.about()
    assert (about["service"], about["status"], about["version"]) == ("citizen-cane", "healthy", config.VERSION)
    assert about["out_dir"] == str(running.out_dir) and "full" in about["kinds"] and "arrange" in about["kinds"]


def test_about_answers_for_a_service_that_runs_but_cannot_render(tmp_path, monkeypatch):
    from conftest import Sidecar
    s = Sidecar(tmp_path / "jobs", RENDER_PYTHON or sys.executable, env={"CANE_FFMPEG": "no-such-ffmpeg"}).start()
    try:
        monkeypatch.setenv("CANE_SERVICE_URL", s.url)
        about = service.about()
    finally:
        s.stop()
    assert about["status"] == "degraded" and about["programs"]["ffmpeg"] is False


@needs_ffmpeg
def test_a_job_is_submitted_read_listed_cancelled_and_removed(running, junk_job):
    job = service.submit({**junk_job, "title": "A look"})
    assert job["status"] in ("queued", "running") and job["title"] == "A look"
    assert job["dir"] == str(running.out_dir / job["id"])
    while job["status"] in ("queued", "running"):
        job = service.job(job["id"], wait_s=20)   # held by the sidecar until it changes
    assert job["status"] == "failed" and job["error"]
    assert service.job(job["id"]) == job
    assert job["id"] in [j["id"] for j in service.jobs()]
    assert service.cancel(job["id"]) == job      # too late to cancel: nothing changes
    assert service.remove(job["id"]) == {"removed": [job["id"]]}
    assert not (running.out_dir / job["id"]).exists()
    assert job["id"] not in [j["id"] for j in service.jobs()]


@needs_ffmpeg
def test_a_refusal_carries_the_sidecars_status_and_everything_it_said(running, junk_job, media):
    with pytest.raises(service.Refused) as r:
        service.job("20260101-000000-abcd")
    assert r.value.status == 404 and "no job" in str(r.value) and r.value.body == {"error": str(r.value)}
    with pytest.raises(service.Refused) as r:
        service.submit({"kind": "upload"})
    assert r.value.status == 400 and "'kind'" in str(r.value)
    bad = {"kind": "full", "edit": {**junk_job["edit"], "shots": [{"src": str(media / "missing.mov"), "dur": 0.2}]}}
    with pytest.raises(service.Refused) as r:
        service.submit(bad)
    assert r.value.status == 422 and r.value.body["problems"][0]["where"] == "edit:shots/0/src"
    for call in (service.cancel, service.remove):
        with pytest.raises(service.Refused) as r:
            call("20260101-000000-abcd")
        assert r.value.status == 404
    with pytest.raises(service.Refused) as r:
        service.job("../health")                  # an id is one path segment, whatever is in it
    assert r.value.status == 404


@needs_ffmpeg
def test_removing_a_job_that_is_waiting_is_refused_with_its_id(running, junk_job):
    ahead = [service.submit(junk_job) for _ in range(2)]
    last = service.submit(junk_job)
    with pytest.raises(service.Refused) as r:
        service.remove(last["id"])
    assert r.value.status == 409 and r.value.body["busy"] == [last["id"]]
    for j in (*ahead, last):
        running.wait(j["id"])


def test_every_call_says_service_down_when_nothing_answers(nothing_there):
    for call in (service.about, service.jobs, lambda: service.submit({"kind": "render"}),
                 lambda: service.job("20260101-000000-abcd"), lambda: service.cancel("20260101-000000-abcd"),
                 lambda: service.remove("20260101-000000-abcd")):
        with pytest.raises(service.ServiceDown, match="nothing answers at http://127.0.0.1:"):
            call()


def test_a_reply_that_is_not_json_is_refused_as_a_502(tmp_path, monkeypatch):
    """Something else on the sidecar's port: a plain file server stands in for it."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("CANE_SERVICE_URL", f"http://127.0.0.1:{other.server_address[1]}")
        with pytest.raises(service.Refused) as r:
            service.about()
    finally:
        other.shutdown()
        other.server_close()
    assert r.value.status == 502 and "not JSON (HTTP 404)" in str(r.value)


def test_a_service_that_accepts_and_never_answers_is_a_504_not_a_hang(monkeypatch):
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        monkeypatch.setenv("CANE_SERVICE_URL", f"http://127.0.0.1:{silent.getsockname()[1]}")
        began = time.monotonic()
        with pytest.raises(service.Refused) as r:
            service.about()                       # about() allows five seconds
    assert r.value.status == 504 and "did not answer within 5 seconds" in str(r.value)
    assert time.monotonic() - began < 15


@needs_ffmpeg
def test_ensure_running_is_about_when_the_service_is_up(running):
    assert service.ensure_running() == service.about()


def test_ensure_running_does_not_start_what_is_not_on_this_machine_or_has_no_start_script(nothing_there, monkeypatch, tmp_path):
    monkeypatch.setattr(service, "ROOT", tmp_path)   # a copy with no plugin/scripts/start.sh
    with pytest.raises(service.ServiceDown, match="can't be started from here"):
        service.ensure_running()


def start_script(root, body):
    script = root / "plugin" / "scripts" / "start.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\n" + body)
    return script


def test_ensure_running_reports_a_start_script_that_fails_in_its_own_words(nothing_there, monkeypatch, tmp_path):
    start_script(tmp_path, 'echo "ERROR: the render dependencies are not installed." >&2\nexit 1\n')
    monkeypatch.setattr(service, "ROOT", tmp_path)
    with pytest.raises(service.ServiceDown, match="did not start: ERROR: the render dependencies are not installed."):
        service.ensure_running()


@needs_ffmpeg
def test_ensure_running_runs_the_start_script_with_the_port_and_then_answers(nothing_there, monkeypatch, tmp_path):
    """The script here starts the real sidecar the way plugin/scripts/start.sh does, minus its
    pid file, which belongs to the one service a machine runs."""
    python = RENDER_PYTHON or sys.executable
    start_script(tmp_path, f'cd "{ROOT}"\nCANE_OUT="{tmp_path}/jobs" nohup "{python}" -m cane.server > "{tmp_path}/log" 2>&1 &\n'
                           f'echo $! > "{tmp_path}/pid"\n'
                           'for _ in $(seq 1 100); do\n'
                           f'  "{python}" -c "import socket, sys; socket.create_connection((\'127.0.0.1\', int(sys.argv[1])), 1)" '
                           '"$CANE_PORT" 2>/dev/null && exit 0\n  sleep 0.1\ndone\nexit 1\n')
    monkeypatch.setattr(service, "ROOT", tmp_path)
    try:
        about = service.ensure_running()
        assert about["service"] == "citizen-cane" and about["out_dir"] == str(tmp_path / "jobs")
        assert service.ensure_running() == service.about()   # already up: nothing is started twice
    finally:
        pid = tmp_path / "pid"
        if pid.is_file():
            subprocess.run(["kill", pid.read_text().strip()], capture_output=True)


# --------------------------------------------------------------------------- the job process, to the end

@render
@pytest.mark.parametrize("kind", ["render", "project", "full"])
def test_the_job_process_renders_and_records_its_result(kind, media, tmp_path, monkeypatch):
    folder = tmp_path / "job"
    folder.mkdir()
    edit = {"schema": "gx.edit/1", "name": "clip", "style": "hybrid-proof", "export": "short-1080p30",
            "shots": [{"src": str(media / "red.mov"), "dur": 0.2}],
            "overlays": [{"preset": "hook", "text": "HI", "at": 0.0, "until": 0.2}]}
    jobs.write_json(folder / "request.json", {"kind": kind, "edit": edit, "style": "hybrid-proof",
                                              "options": {"workers": 2, "alpha_clips": True}})
    env = {k: v for k, v in os.environ.items() if not k.startswith("CANE_") and k != "GUAARDVARK_ROOT"}
    r = subprocess.run([sys.executable, "-m", "cane.job_run", str(folder)], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    record = jobs.read_json(folder / "result.json")
    assert record["ok"] is True and record["result"]["kind"] == kind
    progress = jobs.read_json(folder / "progress.json")
    assert set(progress) == {"stage", "done", "total", "at"}
    if kind == "render":
        assert record["result"]["out"] == str(folder / "clip.mp4") and (folder / "clip.mp4").is_file()
        assert len(record["result"]["alpha_clips"]) == 1 and progress["stage"] == "alpha clips"
    elif kind == "full":
        assert record["result"]["out"] == str(folder / "clip.mp4") and (folder / "clip.mp4").is_file()
        assert record["result"]["project"] == str(folder / "clip.mlt") and (folder / "clip.mlt").is_file()
        assert progress["stage"] == "audio"
    else:
        assert record["result"]["project"] == str(folder / "clip.mlt") and (folder / "clip.mlt").is_file()
        assert "out" not in record["result"] and progress["stage"] == "audio"
