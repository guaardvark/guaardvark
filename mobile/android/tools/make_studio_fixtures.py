"""Write core/network/src/test/resources/fixtures/studio/ from the backend's own handlers.

Each fixture is the answer a real route gave through the Flask test client, with the work
behind it (planner, Celery, ffmpeg, the audio service) replaced by the stubs of
backend/tests/api/test_remote_client_contract.py, the backend's contract test for the same
routes. Only the temp folder is replaced by a neutral path, so no machine path is written.
Take ids, seeds and timestamps differ on every run; StudioApiTest does not depend on them.

It is a pytest file because it uses that test's fixtures. Run it from the repository root
with the backend's interpreter, CPU only, and no live database or services:

    CUDA_VISIBLE_DEVICES= DATABASE_URL=postgresql://nobody@127.0.0.1:1/none python -m pytest mobile/android/tools/make_studio_fixtures.py -q -p no:cacheprovider

FIXTURE_OUT names another folder to write into. audio_job_done_mp3.json is not written here:
the audio service is a separate process, so that file follows plugins/audio_foundry by hand
(fixtures/studio/SOURCES.md).
"""
import contextlib
import json
import os
import time
from pathlib import Path

from backend.services import long_shot, tool_jobs
from backend.services.agent_tools import ToolResult
from backend.tests.api.test_remote_client_contract import (  # noqa: F401 - pytest fixtures
    PLAN, _Footer, _keep_run, _plan, audio, gifs, takes, varkvid,
)

OUT = Path(os.environ.get("FIXTURE_OUT") or Path(__file__).resolve().parents[1] / "core/network/src/test/resources/fixtures/studio")
NEUTRAL = "/srv/guaardvark/data/outputs"


def _write(name, resp_or_obj, *roots):
    body = resp_or_obj if isinstance(resp_or_obj, (dict, list)) else resp_or_obj.get_json()
    text = json.dumps(body, indent=2, ensure_ascii=False)
    for root in roots:
        text = text.replace(str(root), NEUTRAL)
    assert "/tmp/" not in text and "/home/" not in text, name
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(text + "\n", encoding="utf-8")


def test_dump_varkvid(varkvid, monkeypatch, tmp_path):
    client, service, _, outputs = varkvid
    from backend.services import footer_jobs
    from backend.services.varkvid import music, render, voice

    monkeypatch.setattr(render, "resolve_melt", lambda: "/usr/bin/melt")
    monkeypatch.setattr(voice, "engines", lambda: {"kokoro": True, "piper": True})
    monkeypatch.setattr(voice, "piper_models", lambda: [Path("en_US-ryan-high.onnx")])
    monkeypatch.setattr(service, "_kokoro_groups", lambda: [
        {"label": "American English", "voices": [{"id": "af_heart", "label": "Heart"}, {"id": "am_michael", "label": "Michael"}]},
        {"label": "British English", "voices": [{"id": "bf_emma", "label": "Emma"}]}])
    monkeypatch.setattr(service, "_saved_voices", lambda: [{"id": "clone:narrator.wav", "label": "Narrator"}])
    monkeypatch.setattr(service, "tracks", lambda: [
        music.Track(path="/srv/guaardvark/data/varkvid/music/calm-01.ogg", id="calm-01", title="Still water", mood="calm")])
    _write("varkvid_status.json", client.get("/api/varkvid/status"), tmp_path)
    monkeypatch.setattr(render, "resolve_melt", lambda: None)

    _write("varkvid_plan_202.json", client.post("/api/varkvid/plan", json={"brief": PLAN["asked"]["brief"], "seconds": 30}))
    _write("varkvid_brief_too_short_400.json", client.post("/api/varkvid/plan", json={"brief": ""}))
    made = client.post("/api/varkvid/make", json={"brief": PLAN["asked"]["brief"], "review": True})
    _write("varkvid_make_202.json", made)
    review_run = made.get_json()["data"]["run_id"]
    (outputs / review_run / "plan.json").write_text(json.dumps(PLAN), encoding="utf-8")
    _write("varkvid_run_review.json", client.get(f"/api/varkvid/runs/{review_run}"), tmp_path)

    _keep_run(outputs, "20261201-090000-tide-table", rendered=True)
    _write("varkvid_runs.json", client.get("/api/varkvid/runs"), tmp_path)
    _write("varkvid_cannot_render_400.json", client.post(f"/api/varkvid/runs/{review_run}/render", json={}))
    _write("varkvid_run_not_found_404.json", client.get("/api/varkvid/runs/no-such-run"))

    _write("varkvid_progress_idle.json", client.get("/api/varkvid/progress/unknown-key"))
    service._set_progress("fixture-draw", render.STAGES["draw"], 0.25, shape="wide", position=1, count=2)
    _write("varkvid_progress_draw.json", client.get("/api/varkvid/progress/fixture-draw"))

    monkeypatch.setattr(footer_jobs, "footer_job", lambda *a, **k: contextlib.nullcontext(_Footer()))
    token = tool_jobs._PROCESS_TOKEN
    run_info = service._describe(outputs / "20261201-090000-tide-table")
    videos = {shape: entry["video"] for shape, entry in run_info["shapes"].items()}
    meta = {"plan": PLAN, "progress_key": "0f1e2d3c4b5a", "run_id": "20261201-090000-tide-table",
            "studio_url": "/varkvid?run=20261201-090000-tide-table", "checks": []}
    planned = {**{k: v for k, v in PLAN.items() if k != "asked"}, "estimate": {"seconds": 41, "from_renders": 3},
               "planner": {"model": "planner-test", "seconds": 12.4, "tokens": 512}}
    jobs = {
        "tooljob_plan_done.json": ("varkvid_plan", lambda: ToolResult(True, output=planned)),
        "tooljob_make_review_done.json": ("varkvid_make", lambda: ToolResult(
            True, output=service._review_text("20261201-090000-tide-table", PLAN), metadata={**meta, "review": True})),
        "tooljob_make_rendered_done.json": ("varkvid_make", lambda: ToolResult(
            True, output="VarkVid 'How a tide table works' rendered (run 20261201-090000-tide-table).",
            metadata={**meta, "timings": {"wide": {"voice": 6.1, "draw": 9.8, "render": 22.4}}, "videos": videos,
                      "video_url": next(iter(videos.values()))})),
        "tooljob_render_done.json": ("varkvid_render", lambda: ToolResult(
            True, output=run_info, metadata={"timings": {"wide": {"voice": 6.1, "draw": 9.8, "render": 22.4}}})),
        "tooljob_failed.json": ("varkvid_plan", lambda: ToolResult(False, error="No chat model is set. Pick one in Settings.")),
    }
    for n, (name, (tool, run)) in enumerate(jobs.items()):
        job = tool_jobs._Job(job_id=f"tooljob_{token}_00000000000{n}", tool=tool, title="VarkVid")
        tool_jobs._run(job, run, None, False)
        with tool_jobs._lock:
            tool_jobs._jobs[job.job_id] = job
        try:
            _write(name, client.get(f"/api/tools/jobs/{job.job_id}"), tmp_path)
        finally:
            with tool_jobs._lock:
                tool_jobs._jobs.pop(job.job_id, None)
    running = tool_jobs._Job(job_id=f"tooljob_{token}_00000000000a", tool="varkvid_render", status="running")
    running.gpu_wait_note, running.gpu_wait_mono = "Waiting for the GPU: a video render holds the card", time.monotonic()
    with tool_jobs._lock:
        tool_jobs._jobs[running.job_id] = running
    try:
        _write("tooljob_waiting_for_gpu.json", client.get(f"/api/tools/jobs/{running.job_id}"))
    finally:
        with tool_jobs._lock:
            tool_jobs._jobs.pop(running.job_id, None)
    other = "ffffff" if token != "ffffff" else "eeeeee"
    _write("tooljob_restarted_404.json", client.get(f"/api/tools/jobs/tooljob_{other}_0000000000ff"))


def test_dump_long_take(takes, tmp_path):
    client, root, _ = takes
    created = client.post("/api/long-shot", json={"brief": "One push along the quay at dawn.", "duration_s": 10,
                                                  "settings": {"aspect_ratio": "16:9", "size": "draft"}})
    _write("long_take_created_202.json", created, tmp_path)
    pid = created.get_json()["id"]
    _write("long_take_running_409.json", client.post(f"/api/long-shot/{pid}/replan"))
    beating = long_shot.load(pid)
    (root / pid / "run.json").write_text(json.dumps({"run": beating["stage_started_at"], "at": time.time(), "phase": "starting"}))
    _write("long_take_running.json", client.get(f"/api/long-shot/{pid}"), tmp_path)
    client.post(f"/api/long-shot/{pid}/stop")

    project = long_shot.load(pid)
    final = root / pid / "take.mp4"
    final.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    plan = _plan(pid, root)
    plan["keyframes"].append({"index": 2, "t": 10.0, "frame": "The crane's cab, close.", "source": "render",
                              "path": None, "status": "failed", "error": "the image model ran out of memory"})
    plan["segments"].append({"index": 1, "motion": "Rise to the cab.", "path": None, "status": "stale",
                             "error": None, "seed": 1234567, "render_s": 311.5})
    project.update(plan=plan, status="done", stage="segments", final_path=str(final), title="Along the quay",
                   final_stale=False, seams={"blend_frames": 0, "worst": 1.1, "flagged": []},
                   render={"engine": "single_pass", "seconds": 642.0, "speed_profile": "lightx2v-4"})
    long_shot.save(project)
    _write("long_take_done.json", client.get(f"/api/long-shot/{pid}"), tmp_path)

    failed = client.post("/api/long-shot", json={"brief": "A crane up over the harbor wall.", "duration_s": 5}).get_json()["id"]
    p = long_shot.load(failed)
    long_shot._end(p, error="the choreographer (planner-test) returned an unusable plan: no keyframes")
    listed = client.get("/api/long-shot").get_json()
    listed["limits"]["lengths"] = listed["limits"]["lengths"][:2]
    _write("long_takes.json", listed, tmp_path)
    _write("long_take_not_found_404.json", client.get("/api/long-shot/ls_000000000000"))
    _write("long_take_deleted.json", client.delete(f"/api/long-shot/{failed}"))


def test_dump_gif(gifs, tmp_path):
    client, ids = gifs
    _write("gif_limits.json", client.get("/api/video-gif/limits"))
    _write("gif_probe.json", client.get(f"/api/video-gif/probe?document_id={ids['quay.mp4']}"))
    _write("gif_made_201.json", client.post("/api/video-gif/convert", json={
        "document_id": ids["quay.mp4"], "start": 1, "duration": 2, "fps": 8, "width": 320, "aspect": "1:1", "loop": False}), tmp_path)
    _write("gif_invalid_field_400.json", client.post("/api/video-gif/convert", json={"document_id": ids["quay.mp4"], "fps": 500}))
    _write("gif_not_a_video_400.json", client.post("/api/video-gif/convert", json={"document_id": ids["notes.txt"]}))


def test_dump_audio(audio, monkeypatch):
    client, _ = audio
    from backend.services import comfyui_music_generator as m3

    monkeypatch.setattr(m3, "job_status", lambda job_id: {
        "status": "done", "path": f"{NEUTRAL}/audio/slow-brass.flac", "document_id": 42, "seconds": 60.0,
        "model": "minimax-music3-int8", "attribution": "MiniMax-Music3", "seed": 7, "error": None})
    _write("audio_job_music3_done.json", client.get("/api/audio-foundry/jobs/m3-0a1b2c3d"))
    monkeypatch.setattr(m3, "job_status", lambda job_id: {"status": "failed", "error": "ComfyUI stopped", "error_kind": "comfyui_down"})
    _write("audio_job_music3_failed.json", client.get("/api/audio-foundry/jobs/m3-0a1b2c3e"))
