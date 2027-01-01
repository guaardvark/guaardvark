"""What a remote client reads from the VarkVid, Long Take, GIF and song routes.

Each test calls the real handler through the Flask test client, with the work
behind it (the planner, Celery, ffmpeg, the Audio Foundry service) replaced at
the service boundary, and pins the field names and status words of the answer.
A client built against these answers parses them by name, so a field may be
added to an answer, but one named here may not be renamed, retyped or dropped.
"""
from __future__ import annotations

import contextlib
import json
import sys
import time
import types
from pathlib import Path

import pytest
from flask import Flask, jsonify

from backend.models import Document, db
from backend.services import long_shot, tool_jobs
from backend.services.agent_tools import ToolResult

ENVELOPE = {"success", "timestamp", "status_code"}
TOOL_JOB = {"job_id", "tool", "status", "note", "progress", "stage", "created", "elapsed_s", "result"}
TOOL_RESULT = {"success", "output", "error", "metadata"}


def _data(resp, status=200):
    body = resp.get_json()
    assert resp.status_code == status, body
    assert ENVELOPE <= set(body) and body["success"] is True
    return body["data"]


def _refusal(resp, status, code):
    body = resp.get_json()
    assert resp.status_code == status, body
    assert body["success"] is False
    assert set(body["error"]) >= {"code", "message"} and body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


# ── VarkVid ──────────────────────────────────────────────────────────────

PLAN = {
    "title": "How a tide table works", "summary": "Reading high and low water from one page.",
    "mood": "calm", "look": "paper", "music": "calm", "seconds": 30, "estimated_seconds": 28,
    "shots": [
        {"template": "title", "heading": "How a tide table works", "highlight": ["tide"],
         "narration": "A tide table fits a whole day of water on one line."},
        {"template": "closing", "heading": "Read it before you launch", "highlight": [],
         "narration": "Check the table, then check the sky."},
    ],
    "notes": [], "repairs": 0,
    "asked": {"brief": "Explain how to read a tide table.", "facts": "", "seconds": 30, "shapes": ["wide"],
              "look": None, "voice": None, "track": None, "document": None, "seconds_auto": False},
}


@pytest.fixture
def varkvid(tmp_path, monkeypatch):
    import backend.api.tools_api as tools_api
    import backend.api.varkvid_api as api
    from backend.services.varkvid import render, service, voice

    monkeypatch.setattr(service, "outputs_root", lambda: tmp_path / "outputs")
    monkeypatch.setattr(service, "data_root", lambda: tmp_path / "data")
    monkeypatch.setattr(service, "planner_model", lambda: "planner-test")
    monkeypatch.setattr(service, "_shotcut", lambda: None)
    monkeypatch.setattr(render, "resolve_melt", lambda: None)
    monkeypatch.setattr(voice, "engines", lambda: {"kokoro": False, "piper": False})
    monkeypatch.setattr(voice, "piper_models", lambda: [])

    started = []

    def submit(tool, run, **kwargs):
        # The real snapshot of a job that has not started: no thread, no planner.
        job = tool_jobs._Job(job_id=f"{tool_jobs.JOB_ID_PREFIX}{tool_jobs._PROCESS_TOKEN}_0123456789ab", tool=tool)
        started.append((tool, kwargs))
        return job.snapshot()

    monkeypatch.setattr(tool_jobs, "submit", submit)

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(api.varkvid_bp)
    app.register_blueprint(tools_api.tools_bp)
    return app.test_client(), service, started, tmp_path / "outputs"


def _keep_run(outputs: Path, run_id: str, *, rendered: bool) -> None:
    folder = outputs / run_id
    folder.mkdir(parents=True)
    (folder / "plan.json").write_text(json.dumps(PLAN), encoding="utf-8")
    if rendered:
        (folder / "wide").mkdir()
        (folder / "wide" / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        (folder / "wide" / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nA tide table\n")


def test_varkvid_status_lists_what_a_plan_form_needs(varkvid):
    client = varkvid[0]
    data = _data(client.get("/api/varkvid/status"))
    assert set(data) >= {"melt", "shotcut", "engines", "voices", "saved_voices", "voice_groups", "model",
                         "mood_looks", "looks", "lengths", "templates", "tracks", "limits"}
    assert data["lengths"] == [30, 60, 90, 120]
    assert set(data["engines"]) == {"kokoro", "piper"}
    assert set(data["voices"]) == {"saved", "kokoro", "piper"}
    assert set(data["limits"]) == {"brief_min", "brief", "facts", "notes"}
    assert data["looks"] and set(data["looks"][0]) == {"id", "label", "dark", "base", "accent", "blurb"}
    assert data["model"] == "planner-test" and data["melt"] is False


def test_varkvid_plan_answers_with_a_tool_job(varkvid):
    client, _, started, _ = varkvid
    data = _data(client.post("/api/varkvid/plan", json={"brief": PLAN["asked"]["brief"], "seconds": 30}), 202)
    assert set(data) == TOOL_JOB
    assert data["job_id"].startswith("tooljob_") and data["status"] == "queued" and data["result"] is None
    assert started[0][0] == "varkvid_plan"
    _refusal(client.post("/api/varkvid/plan", json={"brief": ""}), 400, "BRIEF_TOO_SHORT")


def test_varkvid_make_revise_and_render_name_the_run_and_its_progress_key(varkvid):
    client, _, started, outputs = varkvid
    made = _data(client.post("/api/varkvid/make", json={"brief": PLAN["asked"]["brief"], "review": True}), 202)
    assert set(made) == TOOL_JOB | {"progress_key", "run_id", "seconds", "document"}
    assert made["seconds"] in (30, 60, 90, 120) and made["document"] is None
    assert (outputs / made["run_id"]).is_dir()

    _keep_run(outputs, "20261201-090000-tide-table", rendered=False)
    revised = _data(client.post("/api/varkvid/runs/20261201-090000-tide-table/revise",
                                json={"instruction": "make the opening shorter", "review": True}), 202)
    assert set(revised) == TOOL_JOB | {"progress_key", "run_id"}
    assert revised["run_id"] != "20261201-090000-tide-table"
    assert [tool for tool, _ in started] == ["varkvid_make", "varkvid_revise"]

    # Nothing can speak or render here, and the refusal says so before any job starts.
    _refusal(client.post("/api/varkvid/runs/20261201-090000-tide-table/render", json={}), 400, "CANNOT_RENDER")
    _refusal(client.post("/api/varkvid/runs/no-such-run/render", json={}), 404, "NOT_FOUND")
    _refusal(client.post("/api/varkvid/runs/20261201-090000-tide-table/revise", json={}), 400, "CANNOT_REVISE")
    _refusal(client.post("/api/varkvid/render", json={}), 400, "NO_PLAN")
    _refusal(client.post("/api/varkvid/review", json={}), 400, "NO_PLAN")
    _refusal(client.post("/api/varkvid/jobs/tooljob_000000_000000000000/stop"), 404, "NOT_FOUND")


def test_varkvid_runs_carry_the_plan_and_relative_file_urls(varkvid):
    client, _, _, outputs = varkvid
    _keep_run(outputs, "20261201-090000-tide-table", rendered=True)
    _keep_run(outputs, "20261202-090000-plan-only", rendered=False)

    runs = _data(client.get("/api/varkvid/runs"))["runs"]
    assert [r["id"] for r in runs] == ["20261201-090000-tide-table"]  # a plan kept for review is not listed
    run = runs[0]
    assert set(run) == {"id", "title", "summary", "created", "shapes", "plan"}
    assert isinstance(run["created"], float)
    assert set(run["shapes"]) == {"wide"}
    wide = run["shapes"]["wide"]
    assert set(wide) == {"video", "captions", "poster", "project", "bytes"}
    assert wide["video"] == "/api/varkvid/files/20261201-090000-tide-table/wide/video.mp4"
    assert wide["captions"] == "/api/varkvid/files/20261201-090000-tide-table/wide/captions.srt"
    assert wide["poster"] == "/api/varkvid/runs/20261201-090000-tide-table/poster/wide"
    assert wide["bytes"] == 12
    assert set(run["plan"]) >= {"title", "summary", "look", "music", "seconds", "estimated_seconds", "shots", "asked"}
    assert set(run["plan"]["shots"][0]) >= {"template", "narration"}

    assert _data(client.get("/api/varkvid/runs/20261201-090000-tide-table")) == run
    kept = _data(client.get("/api/varkvid/runs/20261202-090000-plan-only"))
    assert kept["shapes"] == {} and kept["plan"]["shots"]
    _refusal(client.get("/api/varkvid/runs/no-such-run"), 404, "NOT_FOUND")

    video = client.get(wide["video"])
    assert video.status_code == 200 and video.mimetype == "video/mp4"
    _refusal(client.get("/api/varkvid/files/20261201-090000-tide-table/wide/plan.json"), 404, "NOT_FOUND")

    saved = _data(client.put("/api/varkvid/runs/20261202-090000-plan-only/plan",
                             json={"plan": {"title": "Tide tables", "shots": PLAN["shots"]}}))
    assert set(saved) == set(run) and saved["title"] == "Tide tables"
    _refusal(client.put("/api/varkvid/runs/20261201-090000-tide-table/plan", json={"plan": PLAN}), 400, "BAD_PLAN")


def test_varkvid_progress_has_one_shape_and_a_closed_stage_vocabulary(varkvid):
    client, service, _, _ = varkvid
    from backend.services.varkvid import render

    assert _data(client.get("/api/varkvid/progress/unknown-key")) == {"stage": "", "code": None, "share": 0}
    service._set_progress("contract-plan", service.PLANNING, 0.0)
    assert _data(client.get("/api/varkvid/progress/contract-plan")) == {
        "stage": "Writing the plan", "code": "planning", "share": 0.0}
    service._set_progress("contract-draw", render.STAGES["draw"], 0.25, shape="wide", position=1, count=2)
    drawing = _data(client.get("/api/varkvid/progress/contract-draw"))
    assert drawing == {"stage": "Drawing the shots", "code": "draw", "share": 0.25,
                       "shape": "wide", "position": 1, "count": 2}
    assert set(service._STAGE_CODES.values()) == {"voice", "draw", "render", "done", "waiting", "planning"}
    assert _data(client.post("/api/varkvid/progress/contract-draw/stop")) == {"stopping": True}


class _Footer:
    def update(self, *a, **k):
        pass

    def fail(self, *a, **k):
        pass


def test_tool_job_status_words_and_result_shapes(varkvid, monkeypatch):
    client = varkvid[0]
    from backend.services import footer_jobs

    monkeypatch.setattr(footer_jobs, "footer_job", lambda *a, **k: contextlib.nullcontext(_Footer()))

    def finished(job_id, run):
        job = tool_jobs._Job(job_id=job_id, tool="varkvid_plan", title="VarkVid: planning")
        assert job.status == "queued"
        tool_jobs._run(job, run, None, False)
        with tool_jobs._lock:
            tool_jobs._jobs[job_id] = job
        return job_id

    token = tool_jobs._PROCESS_TOKEN

    def boom():
        raise RuntimeError("planner went away")

    ids = [
        finished(f"tooljob_{token}_00000000000a", lambda: ToolResult(True, output=dict(PLAN))),
        finished(f"tooljob_{token}_00000000000b", lambda: ToolResult(True, output="Plan written.",
                                                                    metadata={"run_id": "r1", "review": True})),
        finished(f"tooljob_{token}_00000000000c", lambda: ToolResult(False, error="No chat model is set.")),
        finished(f"tooljob_{token}_00000000000d", boom),
    ]
    try:
        read = [client.get(f"/api/tools/jobs/{job_id}").get_json() for job_id in ids]
        assert all(set(body) == {"success", "data"} and body["success"] is True for body in read)
        jobs = [body["data"] for body in read]
        assert all(set(job) == TOOL_JOB and set(job["result"]) == TOOL_RESULT for job in jobs)
        assert [job["status"] for job in jobs] == ["done", "done", "failed", "failed"]
        # A plan job's output is the plan; a job that also keeps a run answers in words.
        assert isinstance(jobs[0]["result"]["output"], dict) and jobs[0]["result"]["output"]["shots"]
        assert isinstance(jobs[1]["result"]["output"], str) and jobs[1]["result"]["metadata"]["run_id"] == "r1"
        assert jobs[2]["result"]["error"] == "No chat model is set." and jobs[2]["result"]["output"] is None
        assert "planner went away" in jobs[3]["result"]["error"]
    finally:
        with tool_jobs._lock:
            for job_id in ids:
                tool_jobs._jobs.pop(job_id, None)

    other = "ffffff" if token != "ffffff" else "eeeeee"
    for job_id, reason in ((f"tooljob_{token}_0000000000ff", "unknown"), (f"tooljob_{other}_0000000000ff", "restarted")):
        gone = client.get(f"/api/tools/jobs/{job_id}")
        assert gone.status_code == 404
        assert gone.get_json() == {"success": False, "error": gone.get_json()["error"], "reason": reason, "job_id": job_id}
        assert isinstance(gone.get_json()["error"], str)


# ── Long Take ────────────────────────────────────────────────────────────

TAKE = {"id", "created_at", "updated_at", "brief", "style", "duration_s", "start_image", "end_image", "layout",
        "settings", "status", "stage", "stage_started_at", "error", "plan", "final_path", "seams", "title"}
TAKE_VIEW = TAKE | {"final_url", "start_image_url", "end_image_url", "raw_url", "final_stale", "estimate",
                    "aspect_ratio", "size", "heartbeat", "lightning_installed", "nest_model",
                    "keyframe_chain_effective", "can_undo", "can_redo", "versions", "queue", "method",
                    "editor_image_loras", "face_check_problem"}
# A take made clip by clip (the default) also reports its clips, the estimate for one and for those still to
# make, the lengths an ordinary clip can be set to, its last stitch and the disk it uses.
CLIP_TAKE_VIEW = TAKE_VIEW | {"clips", "clip_estimate", "to_make_estimate_s", "clip_length", "directions", "finish", "disk_bytes"}
# A row of the take list; "method" is "clips" or "smooth", and a clip-by-clip row also counts its clips.
TAKE_ROW = {"id", "title", "brief", "duration_s", "status", "stage", "created_at", "updated_at", "final_path",
            "final_url", "method"}
CLIP_TAKE_ROW = TAKE_ROW | {"clips_total", "clips_ready"}


@pytest.fixture
def takes(tmp_path, monkeypatch):
    import backend.api.long_shot_api as api

    root = tmp_path / "long_shots"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    monkeypatch.setattr(long_shot, "keyframe_choices", lambda: {
        "models": [{"id": "moss-image", "label": "MOSS Image"}],
        "cast": [{"id": 7, "name": "Ranger", "kind": "character", "models": ["moss-image"]}]})

    def start_stage(pid, stage, task, *args):
        # Claims the stage as the real one does; no Celery task is queued.
        long_shot.mark_running(pid, stage, "task-contract")
        return "task-contract"

    monkeypatch.setattr(long_shot, "start_stage", start_stage)
    revoked = []
    queue = types.ModuleType("backend.celery_app")
    queue.celery = types.SimpleNamespace(control=types.SimpleNamespace(revoke=revoked.append))
    monkeypatch.setitem(sys.modules, "backend.celery_app", queue)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(api.bp)
    return app.test_client(), root, revoked


def _plan(pid: str, root: Path) -> dict:
    still = root / pid / "keyframes" / "k0.png"
    still.write_bytes(b"\x89PNG\r\n\x1a\n")
    return {
        "chat_model": "planner-test", "continuity_reviewed": True, "title": "Along the quay", "move": "push_in",
        "camera": "A slow push along the quay.", "look": "overcast morning",
        "keyframes": [
            {"index": 0, "t": 0.0, "frame": "The quay from the gate.", "source": "render", "path": str(still),
             "status": "done", "error": None},
            {"index": 1, "t": 5.0, "frame": "The far crane.", "source": "nest", "path": None,
             "status": "pending", "error": None},
        ],
        "segments": [{"index": 0, "motion": "Push toward the crane.", "path": None, "status": "pending",
                      "error": None, "seed": None, "render_s": None}],
    }


def test_long_take_create_claims_the_plan_stage_and_names_its_task(takes):
    client = takes[0]
    resp = client.post("/api/long-shot", json={"brief": "One push along the quay at dawn.", "duration_s": 5})
    body = resp.get_json()
    assert resp.status_code == 202, body
    assert set(body) == CLIP_TAKE_VIEW | {"task_id"}
    assert body["method"] == "clips" and body["clips"]["total"] == 0 and body["finish"] is None
    assert body["task_id"] == "task-contract"
    assert body["id"].startswith("ls_") and len(body["id"]) == 15
    assert (body["status"], body["stage"]) == ("running", "plan")
    assert body["plan"] is None and body["final_url"] is None and body["final_stale"] is False
    assert set(body["layout"]) == {"segments", "keyframes", "frames_per_segment", "fps", "segment_s",
                                   "total_frames", "total_s"}
    assert set(body["settings"]) >= {"segment_model", "speed_profile", "width", "height", "keyframe_model",
                                     "subject_ids", "nest_zoom", "nest_anchor", "prompt_schedule", "engine", "seed"}
    assert (body["aspect_ratio"], body["size"]) == ("16:9", "full")

    refused = client.post("/api/long-shot", json={"brief": "", "duration_s": 5})
    assert refused.status_code == 400 and set(refused.get_json()) == {"error"}
    again = client.post(f"/api/long-shot/{body['id']}/replan")
    assert again.status_code == 409 and again.get_json() == {"error": "the plan stage is still running"}
    early = client.post(f"/api/long-shot/{body['id']}/keyframes", json={})
    assert early.status_code == 409 and early.get_json() == {"error": "plan the shot first"}
    missing = client.get("/api/long-shot/ls_000000000000")
    assert missing.status_code == 404 and missing.get_json() == {"error": "unknown long shot"}


def test_long_take_detail_gives_urls_for_every_file_it_names(takes):
    client, root, revoked = takes
    # A take rendered in one pass: one stretch between its two keyframes.
    pid = client.post("/api/long-shot", json={"brief": "One push along the quay.", "duration_s": 5,
                                              "settings": {"engine": "single_pass"}}).get_json()["id"]
    stopped = client.post(f"/api/long-shot/{pid}/stop")
    assert stopped.status_code == 200 and stopped.get_json()["status"] == "stopped"
    assert revoked == ["task-contract"]

    project = long_shot.load(pid)
    final = root / pid / "take.mp4"
    final.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    project.update(plan=_plan(pid, root), status="done", stage="segments", final_path=str(final),
                   title="Along the quay", final_stale=False)
    long_shot.save(project)

    view = client.get(f"/api/long-shot/{pid}").get_json()
    assert set(view) >= TAKE_VIEW
    assert view["status"] == "done" and view["heartbeat"] is None
    assert view["final_path"] == str(final)
    assert view["final_url"] == f"/api/long-shot/{pid}/file/take.mp4"
    plan = view["plan"]
    assert set(plan) >= {"title", "move", "camera", "look", "motion", "keyframes", "segments"}
    assert plan["motion"] == "Push toward the crane."
    first, second = plan["keyframes"]
    assert set(first) == {"index", "t", "frame", "source", "path", "status", "error", "url", "can_nest",
                          "edit_instruction", "face_held"}
    assert first["url"] == f"/api/long-shot/{pid}/file/keyframes/k0.png" and second["url"] is None
    assert (first["can_nest"], second["can_nest"]) == (True, False)
    assert set(plan["segments"][0]) == {"index", "motion", "path", "status", "error", "seed", "render_s", "url"}

    played = client.get(view["final_url"])
    assert played.status_code == 200 and played.mimetype == "video/mp4"
    hidden = client.get(f"/api/long-shot/{pid}/file/project.json")
    assert hidden.status_code == 404 and hidden.get_json() == {"error": "not found"}

    listed = client.get("/api/long-shot").get_json()
    assert set(listed) >= {"long_shots", "limits", "lightning_installed", "singer_models", "nest", "shift", "canvases",
                           "default_keyframe_model", "segment_model", "keyframe_models", "cast"}
    row = listed["long_shots"][0]
    assert set(row) == (CLIP_TAKE_ROW if row["method"] == "clips" else TAKE_ROW)
    assert row["id"] == pid and row["final_url"] == view["final_url"]
    assert set(listed["limits"]) == {"min_s", "max_s", "planner_max_s", "take_max_s", "segment_s", "lengths",
                                     "song_clip_s"}
    assert listed["limits"]["take_max_s"] is None  # a take grows by adding pictures, without a limit
    assert set(listed["limits"]["lengths"][0]) == {"segments", "duration_s", "total_frames", "estimates"}
    assert set(listed["canvases"]["16:9"]) >= {"full"}

    deleted = client.delete(f"/api/long-shot/{pid}")
    assert deleted.status_code == 200 and deleted.get_json() == {"deleted": pid}


def test_long_take_status_words(takes):
    client, root, _ = takes
    pid = client.post("/api/long-shot", json={"brief": "One push along the quay.", "duration_s": 5}).get_json()["id"]

    def status_after(change):
        project = long_shot.load(pid)
        change(project)
        return client.get(f"/api/long-shot/{pid}").get_json()

    assert long_shot.STAGES == ("plan", "keyframes", "segments", "join")
    seen = {status_after(lambda p: None)["status"]}

    def planned(p):
        p["plan"] = _plan(pid, root)
        assert long_shot._end(p, status="planned")
    seen.add(status_after(planned)["status"])

    for stage, done in (("keyframes", "keyframes_ready"), ("segments", "done")):
        claimed = client.post(f"/api/long-shot/{pid}/{stage}", json={})
        assert claimed.status_code == 202 and claimed.get_json()["stage"] == stage
        seen.add(status_after(lambda p, done=done: long_shot._end(p, status=done))["status"])

    assert client.post(f"/api/long-shot/{pid}/join", json={}).status_code == 202
    failed = status_after(lambda p: long_shot._end(p, error="ffmpeg could not read segment 0"))
    assert failed["status"] == "failed" and failed["error"] == "ffmpeg could not read segment 0"
    seen.add(failed["status"])

    assert client.post(f"/api/long-shot/{pid}/replan").status_code == 202
    beating = long_shot.load(pid)
    (root / pid / "run.json").write_text(json.dumps(
        {"run": beating["stage_started_at"], "at": time.time(), "phase": "starting"}))
    running = client.get(f"/api/long-shot/{pid}").get_json()
    assert running["heartbeat"]["phase"] == "starting" and running["heartbeat"]["age_s"] >= 0
    seen.add(client.post(f"/api/long-shot/{pid}/stop").get_json()["status"])

    assert seen == {"running", "planned", "keyframes_ready", "done", "failed", "stopped"}
    # "new" is a take that was made and never claimed.
    assert long_shot.create("One more take.", 5)["status"] == "new"
    # A keyframe or segment left "running" by a stage that ended goes back to "pending", or "stale" when it has a file.
    left = {"plan": {"keyframes": [{"status": "running", "path": None}, {"status": "running", "path": "k1.png"}],
                     "segments": [{"status": "running", "path": None}, {"status": "done", "path": "s1.mp4"}]}}
    long_shot._reset_running_rows(left)
    assert [k["status"] for k in left["plan"]["keyframes"]] == ["pending", "stale"]
    assert [s["status"] for s in left["plan"]["segments"]] == ["pending", "done"]


# ── Video to GIF ─────────────────────────────────────────────────────────

GIF_BLOCK = {"size_bytes", "frames", "width", "height", "fps", "start", "duration", "loop", "aspect"}


@pytest.fixture
def gifs(tmp_path, monkeypatch):
    import backend.api.video_gif_api as api
    import backend.services.document_path_resolver as resolver
    import backend.services.output_registration as registration
    import backend.services.video_to_gif as gif

    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(api.video_gif_bp)

    (tmp_path / "quay.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    monkeypatch.setattr(resolver, "resolve_document_path", lambda doc: tmp_path / doc.path)
    facts = gif.SourceFacts(duration_s=6.0, width=1280, height=720, fps=16.0)
    monkeypatch.setattr(api, "probe_source", lambda path: facts)
    monkeypatch.setattr(gif, "probe_source", lambda path: facts)
    monkeypatch.setattr(gif, "measure_bytes_per_pixel_frame", lambda *a, **k: None)
    written = []

    def next_output_path(stem):
        written.append(stem)
        return tmp_path / (f"{stem}.gif" if len(written) == 1 else f"{stem}_{len(written)}.gif")

    monkeypatch.setattr(gif, "next_output_path", next_output_path)
    monkeypatch.setattr(gif, "convert_video_to_gif", lambda src, dst, plan: Path(dst).write_bytes(b"GIF89a" + b"\x00" * 94))

    def register_file(physical_path, folder_name, subfolder_name=None, filename=None, file_type=None,
                      file_metadata=None, **_):
        doc = Document(filename=filename, path=Path(physical_path).name, type=file_type,
                       size=Path(physical_path).stat().st_size, file_metadata=json.dumps(file_metadata or {}))
        db.session.add(doc)
        db.session.commit()
        return doc

    monkeypatch.setattr(registration, "register_file", register_file)

    with app.app_context():
        db.create_all()
        ids = {}
        for name in ("quay.mp4", "notes.txt"):
            doc = Document(filename=name, path=name, type=Path(name).suffix)
            db.session.add(doc)
            db.session.flush()
            ids[name] = doc.id
        db.session.commit()
        yield app.test_client(), ids
        db.session.remove()
        db.drop_all()


def test_gif_limits_and_probe_describe_the_choices(gifs):
    client, ids = gifs
    limits = _data(client.get("/api/video-gif/limits"))
    assert set(limits) >= {"default_duration_s", "max_duration_s", "default_fps", "min_fps", "max_fps",
                           "default_width", "min_width", "max_width", "max_pixel_frames", "aspects"}
    assert limits["aspects"] == ["original", "1:1", "4:5", "9:16", "16:9"]

    probe = _data(client.get(f"/api/video-gif/probe?document_id={ids['quay.mp4']}"))
    assert set(probe) == {"document_id", "filename", "source", "suggestion", "aspects", "limits"}
    assert probe["document_id"] == ids["quay.mp4"] and probe["filename"] == "quay.mp4"
    assert probe["source"] == {"duration": 6.0, "width": 1280, "height": 720, "fps": 16.0, "aspect": "16:9",
                               "aspect_ratio": 1.7778}
    assert set(probe["suggestion"]) == {"start", "duration", "fps", "width", "height", "aspect", "crop_width",
                                        "crop_height", "frames", "estimated_bytes", "bytes_per_pixel_frame",
                                        "ratio_measured", "notes"}
    assert probe["suggestion"]["ratio_measured"] is False and isinstance(probe["suggestion"]["notes"], list)
    assert [a["id"] for a in probe["aspects"]] == limits["aspects"]
    assert set(probe["aspects"][0]) == {"id", "crop_width", "crop_height", "sizes"}
    assert set(probe["aspects"][0]["sizes"][0]) == {"label", "width", "height"}
    assert probe["limits"] == limits

    by_name = _data(client.get("/api/video-gif/probe?file=quay.mp4"))
    assert by_name["document_id"] == ids["quay.mp4"]


def test_gif_convert_answers_with_the_new_document_and_a_gif_block(gifs):
    client, ids = gifs
    made = _data(client.post("/api/video-gif/convert", json={
        "document_id": ids["quay.mp4"], "start": 1, "duration": 2, "fps": 8, "width": 320, "aspect": "1:1",
        "loop": False}), 201)
    assert set(made) >= {"id", "filename", "path", "type", "size", "metadata", "folder_id", "uploaded_at",
                         "updated_at", "gif"}
    assert isinstance(made["id"], int) and made["id"] != ids["quay.mp4"]
    assert made["filename"] == "quay.gif" and made["type"] == ".gif"
    assert set(made["gif"]) == GIF_BLOCK
    assert made["gif"] == {"size_bytes": 100, "frames": 16, "width": 320, "height": 320, "fps": 8, "start": 1.0,
                           "duration": 2.0, "loop": False, "aspect": "1:1"}
    assert made["metadata"]["tool"] == "video_to_gif"
    assert made["metadata"]["source_document_id"] == ids["quay.mp4"]
    assert GIF_BLOCK <= set(made["metadata"])

    # Options left out take the suggestion for the source, and loop is on unless it is false.
    default = _data(client.post("/api/video-gif/convert", json={"document_id": str(ids["quay.mp4"])}), 201)
    assert default["gif"]["loop"] is True and default["gif"]["aspect"] == "original"
    assert default["gif"]["duration"] == 6.0


def test_gif_refusals_carry_a_code(gifs):
    client, ids = gifs
    _refusal(client.post("/api/video-gif/convert", json={}), 400, "MISSING_FIELDS")
    _refusal(client.post("/api/video-gif/convert", json={"document_id": 99999}), 404, "DOCUMENT_NOT_FOUND")
    _refusal(client.post("/api/video-gif/convert", json={"document_id": ids["notes.txt"]}), 400, "NOT_A_VIDEO")
    _refusal(client.post("/api/video-gif/convert", json={"document_id": ids["quay.mp4"], "fps": 500}),
             400, "INVALID_FIELD")
    _refusal(client.post("/api/video-gif/convert", json={"document_id": ids["quay.mp4"], "aspect": "7:3"}),
             400, "INVALID_FIELD")
    _refusal(client.get("/api/video-gif/probe?file=no-such-clip.mp4"), 404, "DOCUMENT_NOT_FOUND")


# ── Songs as WAV or MP3 ──────────────────────────────────────────────────

@pytest.fixture
def audio(monkeypatch):
    import backend.api.audio_foundry_api as api
    from backend.services import audio_foundry_models

    monkeypatch.setattr(audio_foundry_models, "installed_default_music_model",
                        lambda: audio_foundry_models.MUSIC_CATALOG_DEFAULT)
    monkeypatch.setattr(audio_foundry_models, "generation_block_reason", lambda intent, model: None)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(api.audio_foundry_bp)
    return app.test_client(), api


def test_a_song_request_carries_its_file_format_to_the_audio_service(audio, monkeypatch):
    client, api = audio
    sent = []

    def proxy(path, payload):
        sent.append((path, payload))
        return jsonify({"mode": "async", "job_id": "job-contract-1", "status": "queued", "estimate_s": 90.0,
                        "poll_url": "/jobs/job-contract-1"}), 202

    monkeypatch.setattr(api, "_proxy_generate", proxy)
    asked = {"style_prompt": "slow brass over rain", "duration_s": 60, "instrumental_only": True,
             "output_format": "mp3", "async": True}
    resp = client.post("/api/audio-foundry/generate/music", json=asked)
    assert resp.status_code == 202
    assert set(resp.get_json()) == {"mode", "job_id", "status", "estimate_s", "poll_url"}
    assert sent == [("/generate/music", asked)]

    # Without the field nothing is added: the service writes WAV by default.
    del asked["output_format"]
    client.post("/api/audio-foundry/generate/music", json=asked)
    assert "output_format" not in sent[1][1]


def test_a_song_job_reads_the_same_whichever_model_made_it(audio, monkeypatch):
    client, api = audio
    from backend.services import comfyui_music_generator as m3

    finished = {"id": "job-contract-1", "intent": "music", "status": "done",
                "progress": {"current": 4, "total": 4, "stage": "saving"}, "error": None, "error_kind": None,
                "result": {"path": "/srv/outputs/audio/song.mp3", "duration_s": 60.0, "sample_rate": 44100,
                           "document_id": 41,
                           "meta": {"requested_output_format": "mp3", "actual_output_format": "mp3"}}}

    def sidecar(path, timeout=None):
        return jsonify(finished), 200

    monkeypatch.setattr(m3, "job_status", lambda job_id: None)
    monkeypatch.setattr(api, "_proxy_get", sidecar)
    job = client.get("/api/audio-foundry/jobs/job-contract-1").get_json()
    assert job == finished

    # A MiniMax Music 3 job is rendered by another service and answered in the same shape; it writes FLAC.
    monkeypatch.setattr(m3, "job_status", lambda job_id: {
        "status": "done", "path": "/srv/outputs/audio/song.flac", "document_id": 42, "seconds": 60.0,
        "model": "minimax-music3-int8", "attribution": "MiniMax-Music3", "seed": 7, "error": None})
    other = client.get("/api/audio-foundry/jobs/m3-contract-1").get_json()
    assert set(other) == {"id", "status", "error", "error_kind", "progress", "result"}
    assert other["status"] == "done" and other["progress"] == {"current": 0, "total": 0}
    assert set(other["result"]) == {"path", "document_id", "duration_s", "model", "attribution", "seed"}
    assert set(other["result"]) & set(finished["result"]) == {"path", "document_id", "duration_s"}

    monkeypatch.setattr(m3, "job_status", lambda job_id: {"status": "failed", "error": "ComfyUI stopped"})
    failed = client.get("/api/audio-foundry/jobs/m3-contract-2").get_json()
    assert failed["status"] == "error" and failed["result"] is None and failed["error"] == "ComfyUI stopped"


def test_a_queued_audio_job_names_the_route_this_backend_answers_it_on(audio, monkeypatch):
    client, api = audio
    from backend.services import comfyui_music_generator as m3
    from backend.services import plugin_bridge, video_model_registry

    monkeypatch.setattr(plugin_bridge, "job_service_start_enabled", lambda: False)

    class Queued:
        status_code = 202

        def json(self):
            return {"mode": "async", "job_id": "job-contract-2", "status": "queued", "estimate_s": 90.0,
                    "poll_url": "/jobs/job-contract-2"}

    monkeypatch.setattr(api.requests, "post", lambda url, json=None, timeout=None: Queued())
    queued = client.post("/api/audio-foundry/generate/music",
                         json={"style_prompt": "slow brass over rain", "async": True})
    assert queued.status_code == 202
    body = queued.get_json()
    # poll_url is the audio service's own path, kept as it was sent; status_url is a route here.
    assert body["poll_url"] == "/jobs/job-contract-2"
    assert body["status_url"] == "/api/audio-foundry/jobs/job-contract-2"
    assert "/api/audio-foundry/jobs/<job_id>" in {str(rule) for rule in client.application.url_map.iter_rules()}

    monkeypatch.setattr(video_model_registry, "preflight_video_model", lambda model: (True, None))
    monkeypatch.setattr(m3, "start_job", lambda **asked: "m3-contract-9")
    other = client.post("/api/audio-foundry/generate/music",
                        json={"style_prompt": "slow brass over rain", "model": "minimax-music3-int8"})
    assert other.status_code == 202
    assert other.get_json() == {"success": True, "job_id": "m3-contract-9", "model": "minimax-music3-int8",
                                "status": "queued", "attribution": "MiniMax-Music3",
                                "status_url": "/api/audio-foundry/jobs/m3-contract-9"}


# ── Refusals and failures on routes a client already reads ───────────────

def test_an_image_refusal_files_its_failure_record_where_the_video_routes_do(monkeypatch):
    import backend.api.batch_image_generation_api as api
    from backend.services.job_types import RenderErrorKind, describe_failure

    failure = describe_failure(RenderErrorKind.MODEL_NOT_INSTALLED, "That model is not installed.", "image")
    assert set(failure) >= {"kind", "label", "message", "action", "retryable", "retry_after_s"}
    assert isinstance(failure["retry_after_s"], list)  # a wait per retry, not one number

    def refuse(data):
        raise api.BatchRequestError("That model is not installed.", 409, failure)

    monkeypatch.setattr(api, "service_available", True)
    monkeypatch.setattr(api, "queue_prompts_batch", refuse)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(api.batch_image_bp)
    resp = app.test_client().post("/api/batch-image/generate/prompts",
                                  json={"prompts": ["a quay at dawn"], "model": "not-installed"})
    error = _refusal(resp, 409, "MODEL_NOT_INSTALLED")
    assert error["details"]["failure"] == failure
    assert error["context"]["failure"] == failure  # where this route has always put it


def test_a_failed_process_says_why_in_error_message():
    from backend.services.job_registry import adapt_unified_progress

    event = {"process_id": "image_generation_1a2b3c", "process_type": "image_generation", "status": "error",
             "message": "Image edit: the model ran out of memory", "progress": 40}
    failed = adapt_unified_progress(event).to_dict()
    assert (failed["kind"], failed["status"]) == ("unified", "failed")
    assert failed["error_message"] == failed["label"] == "Image edit: the model ran out of memory"
    running = adapt_unified_progress({**event, "status": "processing", "message": "Image edit: step 4 of 8"}).to_dict()
    assert running["status"] == "running" and running["error_message"] is None


# ---- a machine without ComfyUI ------------------------------------------------------------------

def _no_comfyui(monkeypatch, installable=True):
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cus, "not_installed", lambda **kw: {
        "code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
        "installable": installable, "installing": False})
    return cus


def test_a_missing_comfyui_is_told_from_a_stopped_one_in_every_refusal_shape(monkeypatch):
    """A remote client offers an install, not a start, on the code: under
    error.code with the failure record (the standard body), and as error_code
    with error_kind (the flat one). Both say whether an install would be taken."""
    from backend.api.batch_video_generation_api import _failure_response
    from backend.services import video_model_registry as vmr
    cus = _no_comfyui(monkeypatch)
    with Flask(__name__).app_context():
        response, status = _failure_response(vmr.comfyui_not_installed_failure(cus.not_installed()))
        error = response.get_json()["error"]
    assert status == 409 and error["code"] == "COMFYUI_NOT_INSTALLED"
    failure = error["details"]["failure"]
    assert (failure["kind"], failure["code"], failure["installable"]) == ("comfyui_down", "COMFYUI_NOT_INSTALLED", True)
    flat = cus.refusal_body(cus.not_installed())
    assert set(flat) == {"error", "error_code", "error_kind", "installable", "missing"}
    assert (flat["error_code"], flat["error_kind"], flat["installable"]) == ("COMFYUI_NOT_INSTALLED", "comfyui_down", True)


@pytest.mark.parametrize("installable", [True, False])
def test_the_3d_capabilities_say_when_comfyui_is_what_is_missing(monkeypatch, installable):
    import backend.api.image_to_3d_api as api
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    _no_comfyui(monkeypatch, installable)
    monkeypatch.setattr(api, "_pack_rows", lambda: {api.PACK_ID: {"id": api.PACK_ID, "installed": True}})
    monkeypatch.setattr(ComfyUIImageGenerator, "_available", lambda self: False)
    app = Flask(__name__)
    app.register_blueprint(api.image_to_3d_bp)
    prefix = next(r.rule for r in app.url_map.iter_rules() if r.rule.endswith("/capabilities"))
    data = app.test_client().get(prefix).get_json()["data"]
    assert data["installed"] is True and data["comfyui_up"] is False and data["available"] is False
    assert data["comfyui_missing"] == {"code": "COMFYUI_NOT_INSTALLED", "installable": installable}
    # Stopped, not missing: the key is there and null, and the reason names a start.
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cus, "not_installed", lambda **kw: None)
    data = app.test_client().get(prefix).get_json()["data"]
    assert data["comfyui_missing"] is None and "Start it from Plugins" in data["reason"]

