"""cane.jobs and cane.job_run: the job table and the process each job runs in.

The table starts real job processes (python -m cane.job_run) under this Python. Jobs here are
ones that end without drawing a frame, so they behave the same with or without skia; a job that
renders to the end is in test_server.py and test_service.py.
"""
import json
import subprocess
import sys
import time

import pytest

from cane import config, job_run, jobs
from cane.style import ROOT

from conftest import FFPROBE

TERMINAL = ("done", "failed", "cancelled", "interrupted")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """Jobs in a temp folder. The job process reads the same environment, so it agrees."""
    for key in ("GUAARDVARK_ROOT", "CANE_MEDIA_ROOTS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CANE_OUT", str(tmp_path / "jobs"))
    return config.load()


@pytest.fixture
def table(cfg):
    return jobs.JobTable(cfg)


@pytest.fixture
def junk_edit(edit_for, tmp_path):
    """An edit that passes every check and then cannot be decoded: its footage is not a video."""
    src = tmp_path / "a.mp4"
    src.write_bytes(b"not a video\n" * 50)
    edit = edit_for(0.2)
    edit["shots"][0]["src"] = str(src)
    return edit


def wait(table, job_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = table.get(job_id)
        if job["status"] in TERMINAL:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} is still {job['status']}")


def folder_with(root, job_id, **fields):
    d = root / job_id
    d.mkdir(parents=True)
    job = {"id": job_id, "kind": "render", "name": "t", "style": "car-wash-infomercial", "status": "done",
           "created": 1.0, "started": 2.0, "finished": 3.0, "dir": str(d), "result": None, "error": None, **fields}
    (d / "job.json").write_text(json.dumps(job))
    return d


# --------------------------------------------------------------------------- files

def test_write_json_replaces_the_file_whole_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / "job.json"
    jobs.write_json(path, {"a": 1})
    jobs.write_json(path, {"a": 2, "b": [1, 2]})
    assert jobs.read_json(path) == {"a": 2, "b": [1, 2]}
    assert [p.name for p in tmp_path.iterdir()] == ["job.json"]


def test_read_json_gives_none_for_a_missing_or_broken_file(tmp_path):
    assert jobs.read_json(tmp_path / "nope.json") is None
    (tmp_path / "half.json").write_text('{"a": ')
    assert jobs.read_json(tmp_path / "half.json") is None


# --------------------------------------------------------------------------- the table

def test_the_table_creates_its_folder(cfg):
    assert not cfg.out_dir.exists()
    jobs.JobTable(cfg)
    assert cfg.out_dir.is_dir()


def test_an_unknown_job_is_none_everywhere(table):
    assert table.get("20260101-000000-abcd") is None
    assert table.cancel("20260101-000000-abcd") is None
    assert table.list() == []
    assert table.counts() == {"queued": 0, "running": 0}


def test_submit_writes_the_request_and_the_record_into_the_jobs_own_folder(table, cfg, junk_edit):
    job = table.submit("render", junk_edit, "car-wash-infomercial", {"workers": 1})
    folder = cfg.out_dir / job["id"]
    assert job["dir"] == str(folder) and job["status"] in ("queued", "running")
    assert (job["kind"], job["name"], job["style"]) == ("render", "t", "car-wash-infomercial")
    assert jobs.read_json(folder / "request.json") == {
        "kind": "render", "edit": junk_edit, "style": "car-wash-infomercial", "options": {"workers": 1}}
    assert jobs.read_json(folder / "job.json")["id"] == job["id"]
    wait(table, job["id"])


@pytest.mark.skipif(not FFPROBE, reason="ffprobe is not installed")
def test_a_job_that_fails_says_why_and_keeps_its_log(table, cfg, junk_edit):
    job = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    assert job["status"] == "failed"
    assert job["error"] and job["result"] is None
    assert job["started"] <= job["finished"]
    # Without skia the import fails first; with it, ffprobe refuses the file. Either is the real reason.
    assert "skia" in job["error"] or "ffprobe failed" in job["error"]
    folder = cfg.out_dir / job["id"]
    assert "Traceback" in (folder / "log.txt").read_text()   # the tail may start after it
    assert (folder / "log.txt").read_text().strip().endswith(job["log_tail"].strip()[-40:])
    on_disk = jobs.read_json(folder / "job.json")
    assert (on_disk["status"], on_disk["error"]) == ("failed", job["error"])
    assert jobs.read_json(folder / "result.json")["ok"] is False


def test_one_failed_job_does_not_stop_the_next(table, junk_edit):
    first = table.submit("render", junk_edit, "car-wash-infomercial", {})
    second = table.submit("project", junk_edit, "car-wash-infomercial", {})
    assert wait(table, first["id"])["status"] == "failed"
    assert wait(table, second["id"])["status"] == "failed"
    assert table.counts() == {"queued": 0, "running": 0}


def test_jobs_run_one_at_a_time_in_the_order_they_came(table, junk_edit):
    ids = [table.submit("render", junk_edit, "car-wash-infomercial", {})["id"] for _ in range(3)]
    done = [wait(table, i) for i in ids]
    for earlier, later in zip(done, done[1:]):
        assert earlier["finished"] <= later["started"]


def test_a_job_cancelled_while_waiting_never_starts(table, cfg, junk_edit):
    first = table.submit("render", junk_edit, "car-wash-infomercial", {})
    second = table.submit("render", junk_edit, "car-wash-infomercial", {})
    cancelled = table.cancel(second["id"])
    assert cancelled["status"] == "cancelled" and cancelled["finished"]
    wait(table, first["id"])
    third = table.submit("render", junk_edit, "car-wash-infomercial", {})  # the queue moves past it
    wait(table, third["id"])
    after = table.get(second["id"])
    assert after["status"] == "cancelled" and after["started"] is None
    assert not (cfg.out_dir / second["id"] / "log.txt").exists()
    assert jobs.read_json(cfg.out_dir / second["id"] / "job.json")["status"] == "cancelled"


def test_cancelling_a_finished_job_changes_nothing(table, junk_edit):
    job = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    assert table.cancel(job["id"]) == job


def test_the_list_is_newest_first(table, junk_edit):
    ids = []
    for _ in range(3):
        ids.append(table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
        time.sleep(0.01)
    assert [j["id"] for j in table.list()] == ids[::-1]
    for i in ids:
        wait(table, i)


def test_a_job_handed_out_is_a_copy(table, junk_edit):
    job = table.submit("render", junk_edit, "car-wash-infomercial", {})
    job["status"] = "tampered"
    assert table.get(job["id"])["status"] != "tampered"
    wait(table, job["id"])


# --------------------------------------------------------------------------- what the record carries

def test_a_record_says_where_it_came_from_how_often_it_started_and_what_to_call_it(table, cfg, junk_edit):
    job = table.submit("render", junk_edit, "car-wash-infomercial", {}, title="Tuesday's cut", origin="20260101-000000-abcd")
    assert (job["title"], job["from"], job["notify"]) == ("Tuesday's cut", "20260101-000000-abcd", None)
    assert job["attempt"] in (0, 1)
    plain = table.submit("render", junk_edit, "car-wash-infomercial", {})
    assert (plain["title"], plain["from"]) == ("t", None)   # the edit's name when no title is given
    for j in (job, plain):
        done = wait(table, j["id"])
        assert (done["attempt"], done["pid"]) == (1, None)
        assert jobs.read_json(cfg.out_dir / j["id"] / "job.json")["attempt"] == 1


def test_the_folders_an_arrange_job_named_travel_with_the_request(table, cfg, junk_edit, tmp_path):
    job = table.submit("full", junk_edit, "car-wash-infomercial", {}, roots=[str(tmp_path)])
    assert jobs.read_json(cfg.out_dir / job["id"] / "request.json")["roots"] == [str(tmp_path)]
    wait(table, job["id"])


def test_an_arrange_job_keeps_its_source_and_not_an_edit(table, cfg):
    source = {"kind": "folder", "folder": "/somewhere/clips", "song": "/somewhere/song.wav"}
    job = table.submit("arrange", None, "walkthrough", {"name": "night-drive", "bars_per_cut": 2}, source=source, local=True)
    assert (job["kind"], job["name"], job["title"], job["style"]) == ("arrange", "night-drive", "night-drive", "walkthrough")
    assert jobs.read_json(cfg.out_dir / job["id"] / "request.json") == {
        "kind": "arrange", "source": source, "style": "walkthrough", "options": {"name": "night-drive", "bars_per_cut": 2},
        "local": True}
    assert wait(table, job["id"])["status"] in ("done", "failed")   # which one is the arranger's to say


# --------------------------------------------------------------------------- waiting for a change

def test_wait_answers_at_once_for_a_finished_job_and_for_one_that_is_not_there(table, junk_edit):
    job = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    began = time.monotonic()
    assert table.wait(job["id"], 20) == job
    assert table.wait("20260101-000000-abcd", 20) is None
    assert time.monotonic() - began < 2


def test_wait_is_held_until_the_status_changes(table, junk_edit):
    first = table.submit("render", junk_edit, "car-wash-infomercial", {})
    second = table.submit("render", junk_edit, "car-wash-infomercial", {})
    assert table.get(second["id"])["status"] == "queued"
    seen = ["queued"]
    deadline = time.time() + 60
    while seen[-1] not in TERMINAL and time.time() < deadline:
        now = table.wait(second["id"], 20)["status"]
        assert now != seen[-1] or now in TERMINAL   # every answer is a change: nothing was polled
        seen.append(now)
    assert seen[-1] == "failed" and len(seen) <= 3
    wait(table, first["id"])


def test_wait_gives_up_after_the_time_asked_for(cfg):
    cfg.out_dir.mkdir(parents=True)
    table = jobs.JobTable(cfg)
    with table._lock:   # a job that stays queued: it is in the table and never handed to the worker
        table._jobs["20260101-000000-aaaa"] = {"id": "20260101-000000-aaaa", "status": "queued", "created": 1.0,
                                               "dir": str(cfg.out_dir / "20260101-000000-aaaa")}
    began = time.monotonic()
    assert table.wait("20260101-000000-aaaa", 0.3)["status"] == "queued"
    assert 0.25 <= time.monotonic() - began < 5


# --------------------------------------------------------------------------- removing

def test_remove_deletes_a_finished_jobs_folder_and_forgets_it(table, cfg, junk_edit):
    job = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    assert (cfg.out_dir / job["id"]).is_dir()
    assert table.remove(job["id"]) == [job["id"]]
    assert not (cfg.out_dir / job["id"]).exists()
    assert table.get(job["id"]) is None and table.list() == []
    assert table.remove(job["id"]) is None


def test_remove_takes_the_jobs_made_from_it_and_leaves_the_others(table, cfg, junk_edit):
    origin = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    child = wait(table, table.submit("full", junk_edit, "car-wash-infomercial", {}, origin=origin["id"])["id"])
    grandchild = wait(table, table.submit("project", junk_edit, "car-wash-infomercial", {}, origin=child["id"])["id"])
    other = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    assert table.remove(origin["id"]) == [origin["id"], child["id"], grandchild["id"]]
    assert [p.name for p in cfg.out_dir.iterdir()] == [other["id"]]
    assert [j["id"] for j in table.list()] == [other["id"]]


def test_remove_is_refused_while_the_job_or_one_made_from_it_is_waiting_or_running(table, cfg, junk_edit):
    origin = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    ahead = table.submit("render", junk_edit, "car-wash-infomercial", {})
    child = table.submit("full", junk_edit, "car-wash-infomercial", {}, origin=origin["id"])   # waits behind `ahead`
    for job_id in (child["id"], origin["id"]):
        with pytest.raises(jobs.Busy) as busy:
            table.remove(job_id)
        assert busy.value.ids == [child["id"]]
    assert (cfg.out_dir / origin["id"]).is_dir() and (cfg.out_dir / child["id"]).is_dir()
    wait(table, ahead["id"])
    wait(table, child["id"])
    assert table.remove(origin["id"]) == [origin["id"], child["id"]]


# --------------------------------------------------------------------------- telling the caller

def test_every_change_of_status_is_posted_to_the_notify_address(table, junk_edit, listener):
    job = table.submit("render", junk_edit, "car-wash-infomercial", {}, notify=listener.url)
    done = wait(table, job["id"])
    posts = listener.wait_for("failed")
    statuses = [p["status"] for p in posts]
    assert statuses[:2] == ["queued", "running"] and statuses[-1] == "failed"
    assert set(statuses[2:-1]) <= {"running"}   # with skia the render tells its frame count before the footage fails
    assert all(set(p) == {"id", "status", "progress", "result", "error"} and p["id"] == job["id"] for p in posts)
    assert posts[-1]["error"] == done["error"] and posts[-1]["result"] is None


def test_a_cancel_is_posted_too(table, junk_edit, listener):
    first = table.submit("render", junk_edit, "car-wash-infomercial", {})
    second = table.submit("render", junk_edit, "car-wash-infomercial", {}, notify=listener.url)
    table.cancel(second["id"])
    assert [p["status"] for p in listener.wait_for("cancelled")] == ["queued", "cancelled"]
    wait(table, first["id"])


def test_a_notify_address_nobody_listens_on_costs_the_job_nothing(table, junk_edit, capfd):
    from conftest import free_port
    dead = f"http://127.0.0.1:{free_port()}/told"
    job = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {}, notify=dead)["id"])
    assert job["status"] == "failed" and f"notify {dead}" not in job["error"]   # failed for its own reason: the footage
    after = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    assert after["status"] == "failed"   # the table carried on
    deadline = time.time() + 10
    err = ""
    while "notify" not in err and time.time() < deadline:
        err += capfd.readouterr().err
        time.sleep(0.05)
    assert f"notify {dead}" in err and "failed" in err   # and the lost post is in the service's log


# --------------------------------------------------------------------------- after a restart

def left_behind(folder):
    """A process with the command line of the job in `folder`, leading its own group, as one
    the table started would be: what is left when the service dies under a render."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "-m", "cane.job_run", str(folder)],
                            start_new_session=True)


def test_runner_pids_finds_a_jobs_process_by_its_folder(tmp_path):
    mine, other = tmp_path / "mine", tmp_path / "other"
    a, b = left_behind(mine), left_behind(other)
    try:
        assert jobs.runner_pids(mine) == [a.pid] and jobs.runner_pids(other) == [b.pid]
        assert jobs.end_leftover(mine) == [a.pid]
        assert a.wait(10) == -9
        assert jobs.runner_pids(mine) == [] and b.poll() is None   # the other job was not touched
        assert jobs.end_leftover(mine) == []
    finally:
        for p in (a, b):
            p.kill()
            p.wait(10)


def test_a_new_table_lists_finished_jobs_and_runs_unfinished_ones_again(cfg):
    cfg.out_dir.mkdir(parents=True)
    folder_with(cfg.out_dir, "20260101-000000-aaaa", status="done", result={"out": "x.mp4"})
    queued = folder_with(cfg.out_dir, "20260101-000001-bbbb", status="queued", started=None, finished=None)
    running = folder_with(cfg.out_dir, "20260101-000002-cccc", status="running", finished=None, attempt=1, pid=999999)
    table = jobs.JobTable(cfg)
    assert table.get("20260101-000000-aaaa")["status"] == "done"
    assert table.get("20260101-000000-aaaa")["result"] == {"out": "x.mp4"}
    # Neither folder has a request, so each run ends at once, failed: what matters is that it ran.
    for folder, attempt in ((queued, 1), (running, 2)):
        job = wait(table, folder.name)
        assert (job["status"], job["attempt"], job["pid"]) == ("failed", attempt, None)
        assert (folder / "log.txt").is_file()
        assert jobs.read_json(folder / "job.json")["attempt"] == attempt
    assert table.counts() == {"queued": 0, "running": 0}


def test_a_job_cut_off_twice_is_listed_as_interrupted_and_not_run_again(cfg, listener):
    cfg.out_dir.mkdir(parents=True)
    folder = folder_with(cfg.out_dir, "20260101-000001-bbbb", status="running", finished=None, attempt=2, pid=999999,
                         notify=listener.url)
    table = jobs.JobTable(cfg)
    job = table.get(folder.name)
    assert job["status"] == "interrupted" and "stopped 2 times" in job["error"] and job["finished"]
    assert jobs.read_json(folder / "job.json")["status"] == "interrupted"
    assert [p["status"] for p in listener.wait_for("interrupted")] == ["interrupted"]
    time.sleep(0.3)
    assert not (folder / "log.txt").exists()
    assert table.counts() == {"queued": 0, "running": 0}


def test_what_is_left_of_a_job_is_ended_before_it_runs_again(cfg):
    cfg.out_dir.mkdir(parents=True)
    folder = folder_with(cfg.out_dir, "20260101-000002-cccc", status="running", finished=None, attempt=1)
    old = left_behind(folder)
    try:
        table = jobs.JobTable(cfg)
        assert old.wait(10) == -9          # gone before the table finished starting
        job = wait(table, folder.name)
        assert job["attempt"] == 2
        assert jobs.runner_pids(folder) == []
    finally:
        old.kill()
        old.wait(10)


def test_a_job_whose_process_finished_after_the_service_died_keeps_its_answer(cfg, listener):
    """The job's own process outlives the service. When it has written its answer by the time the
    service is back, the job is not run again, and not called interrupted, whatever its attempt."""
    cfg.out_dir.mkdir(parents=True)
    done = folder_with(cfg.out_dir, "20260101-000001-bbbb", status="running", finished=None, attempt=2, pid=999999,
                       notify=listener.url)
    jobs.write_json(done / "result.json", {"ok": True, "result": {"kind": "render", "out": str(done / "t.mp4")}})
    failed = folder_with(cfg.out_dir, "20260101-000002-cccc", status="running", finished=None, attempt=1, pid=999999)
    jobs.write_json(failed / "result.json", {"ok": False, "error": "ffprobe failed on a.mp4"})
    (failed / "log.txt").write_text("Traceback: the reason\n")
    waiting = folder_with(cfg.out_dir, "20260101-000003-dddd", status="queued", started=None, finished=None)
    jobs.write_json(waiting / "result.json", {"ok": True, "result": {"stale": True}})   # never its own: it had not started
    table = jobs.JobTable(cfg)
    job = table.get(done.name)
    assert (job["status"], job["attempt"], job["pid"], job["error"]) == ("done", 2, None, None)
    assert job["result"] == {"kind": "render", "out": str(done / "t.mp4")} and job["finished"]
    assert jobs.read_json(done / "job.json")["status"] == "done"
    assert [p["status"] for p in listener.wait_for("done")] == ["done"]
    job = table.get(failed.name)
    assert (job["status"], job["attempt"], job["error"]) == ("failed", 1, "ffprobe failed on a.mp4")
    assert "the reason" in job["log_tail"]
    assert not (done / "log.txt").exists()            # neither was started again
    job = wait(table, waiting.name)
    assert (job["status"], job["attempt"]) == ("failed", 1) and job["result"] is None   # this one ran: no request


def test_a_second_table_on_the_same_folder_is_refused_before_it_touches_a_job(cfg):
    """Starting a table ends what is left of old jobs. A second service pointed at a folder whose
    service is alive would end that service's running job, so it stops first."""
    cfg.out_dir.mkdir(parents=True)
    table = jobs.JobTable(cfg)
    folder = folder_with(cfg.out_dir, "20260101-000002-cccc", status="running", finished=None, attempt=1)
    running = left_behind(folder)   # stands for the job the first table is running
    try:
        with pytest.raises(jobs.InUse) as refused:
            jobs.JobTable(cfg)
        assert str(cfg.out_dir) in str(refused.value) and "CANE_OUT" in str(refused.value)
        time.sleep(0.2)
        assert running.poll() is None
        assert jobs.read_json(folder / "job.json")["status"] == "running"
        assert table.list() == []       # and the first table carries on
    finally:
        running.kill()
        running.wait(10)


def test_the_folder_is_free_again_when_the_process_that_held_it_is_gone(cfg):
    cfg.out_dir.mkdir(parents=True)
    held = subprocess.Popen([sys.executable, "-c", "import sys, time; from pathlib import Path; from cane import jobs; "
                             "jobs.hold(Path(sys.argv[1])); print('held', flush=True); time.sleep(120)", str(cfg.out_dir)],
                            cwd=str(ROOT), stdout=subprocess.PIPE, text=True)
    try:
        assert held.stdout.readline().strip() == "held"
        with pytest.raises(jobs.InUse):
            jobs.JobTable(cfg)
        held.kill()                      # as a crash would: nothing is cleaned up by the process itself
        held.wait(10)
        assert jobs.JobTable(cfg).list() == []
    finally:
        held.kill()
        held.wait(10)


def test_a_job_that_cannot_be_started_fails_and_the_queue_carries_on(table, cfg, junk_edit, listener, capfd):
    gone = "20260101-000000-aaaa"
    with table._lock:   # a waiting job whose folder was deleted under the service
        table._jobs[gone] = {"id": gone, "kind": "render", "name": "t", "status": "queued", "created": 1.0, "started": None,
                             "finished": None, "dir": str(cfg.out_dir / gone), "attempt": 0, "pid": None,
                             "notify": listener.url, "result": None, "error": None}
    table._queue.put(gone)
    after = wait(table, table.submit("render", junk_edit, "car-wash-infomercial", {})["id"])
    job = table.get(gone)
    assert job["status"] == "failed" and job["error"].startswith("the job could not be run: FileNotFoundError")
    assert job["finished"] and job["pid"] is None
    assert [p["status"] for p in listener.wait_for("failed")] == ["failed"]
    assert (after["status"], after["attempt"]) == ("failed", 1) and "could not be run" not in after["error"]   # it ran
    assert table.counts() == {"queued": 0, "running": 0}
    assert "FileNotFoundError" in capfd.readouterr().err   # the service's log has the whole reason


def test_a_record_copied_from_another_machine_is_given_the_folder_it_was_found_in(cfg):
    cfg.out_dir.mkdir(parents=True)
    folder = folder_with(cfg.out_dir, "20260101-000000-aaaa", status="done", dir="/another/machine/out/jobs/20260101-000000-aaaa")
    job = jobs.JobTable(cfg).get(folder.name)
    assert job["dir"] == str(folder)
    assert (job["from"], job["attempt"], job["pid"], job["title"]) == (None, 0, None, "t")   # keys older records lack
    assert jobs.read_json(folder / "job.json")["dir"] == str(folder)


def test_folders_without_a_usable_record_are_skipped(cfg):
    cfg.out_dir.mkdir(parents=True)
    (cfg.out_dir / "broken").mkdir()
    (cfg.out_dir / "broken" / "job.json").write_text("{")
    (cfg.out_dir / "nameless").mkdir()
    (cfg.out_dir / "nameless" / "job.json").write_text('{"status": "done"}')
    (cfg.out_dir / "listed").mkdir()
    (cfg.out_dir / "listed" / "job.json").write_text("[1, 2]")
    (cfg.out_dir / "stray.txt").write_text("")
    assert jobs.JobTable(cfg).list() == []


# --------------------------------------------------------------------------- the job process

def test_the_job_process_reports_a_bad_edit_with_every_problem(cfg, edit_for, tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()
    edit = edit_for(0.5, 0.5)  # a.mp4 does not exist under the pack's folder
    jobs.write_json(folder / "request.json", {"kind": "render", "edit": edit, "style": "car-wash-infomercial",
                                              "options": {}})
    assert job_run.main(folder) == 1
    result = jobs.read_json(folder / "result.json")
    assert result["ok"] is False
    assert [p["where"] for p in result["problems"]] == ["edit:shots/0/src", "edit:shots/1/src"]
    assert all(p["severity"] == "error" and "does not exist" in p["message"] for p in result["problems"])
    assert "does not exist" in result["error"]


def test_the_job_process_refuses_footage_outside_the_allowed_folders(cfg, junk_edit, tmp_path, monkeypatch):
    monkeypatch.setenv("CANE_MEDIA_ROOTS", str(tmp_path / "allowed"))
    folder = tmp_path / "job"
    folder.mkdir()
    jobs.write_json(folder / "request.json", {"kind": "render", "edit": junk_edit, "style": "car-wash-infomercial",
                                              "options": {}})
    assert job_run.main(folder) == 1
    assert "outside the folders" in jobs.read_json(folder / "result.json")["error"]


def test_the_job_process_records_any_other_failure_too(cfg, tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()  # no request.json at all
    assert job_run.main(folder) == 1
    result = jobs.read_json(folder / "result.json")
    assert result["ok"] is False and result["error"].startswith("ValueError")
    assert "request.json is missing" in result["error"]


def test_the_job_process_runs_as_a_module_from_the_packs_folder(cfg, edit_for, tmp_path):
    """The command line the job table uses."""
    folder = tmp_path / "job"
    folder.mkdir()
    jobs.write_json(folder / "request.json", {"kind": "render", "edit": edit_for(0.5), "style": "no-such-style",
                                              "options": {}})
    r = subprocess.run([sys.executable, "-m", "cane.job_run", str(folder)], cwd=str(ROOT), capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 1
    assert "no style 'no-such-style'" in jobs.read_json(folder / "result.json")["error"]


def test_the_job_process_says_plainly_when_the_arranger_is_not_in_this_copy(cfg, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "cane.arrange", None)   # what a copy without cane/arrange.py imports as
    folder = tmp_path / "job"
    folder.mkdir()
    jobs.write_json(folder / "request.json", {"kind": "arrange", "source": {"kind": "folder", "folder": str(tmp_path)},
                                              "style": "walkthrough", "options": {}, "local": False})
    assert job_run.main(folder) == 1
    result = jobs.read_json(folder / "result.json")
    assert result == {"ok": False, "error": "the arranger (cane/arrange.py) is not in this copy of the pack, so footage "
                                            "can't be arranged into a cut here"}


@pytest.mark.parametrize("local", [False, True])
def test_the_job_process_hands_an_arrange_job_to_the_arranger_with_the_callers_reach(cfg, tmp_path, monkeypatch, local):
    """The arranger belongs to another module; what is checked here is what it is called with. A
    caller on this machine (`local`) gets a config with no media roots, so footage is read where it is."""
    import types
    monkeypatch.setenv("CANE_MEDIA_ROOTS", str(tmp_path / "allowed"))
    calls = []

    def build(source, style_id, options, *, out_dir, cfg, progress=None):
        calls.append((source, style_id, options, out_dir, cfg.media_roots))
        progress("reading", 1, 2)
        return {"ok": False, "edit": None, "problems": [{"where": "source", "message": "m", "severity": "error", "say": "s"}]}

    stand_in = types.ModuleType("cane.arrange")
    stand_in.build = build
    monkeypatch.setitem(sys.modules, "cane.arrange", stand_in)
    folder = tmp_path / "job"
    folder.mkdir()
    source = {"kind": "folder", "folder": str(tmp_path)}
    jobs.write_json(folder / "request.json", {"kind": "arrange", "source": source, "style": "walkthrough",
                                              "options": {"bars_per_cut": 2}, "local": local})
    assert job_run.main(folder) == 0   # a plan that is not ok is still the job's answer
    roots = () if local else ((tmp_path / "allowed").resolve(),)
    assert calls == [(source, "walkthrough", {"bars_per_cut": 2}, folder, roots)]
    result = jobs.read_json(folder / "result.json")
    assert result["ok"] is True and result["result"]["ok"] is False and result["result"]["kind"] == "arrange"
    assert jobs.read_json(folder / "progress.json")["stage"] == "reading"


def test_the_job_process_reads_footage_in_the_folders_an_arrange_job_named(cfg, junk_edit, tmp_path, monkeypatch):
    """The same edit is refused without `roots` (see the test above this section's) and passes its checks with them."""
    monkeypatch.setenv("CANE_MEDIA_ROOTS", str(tmp_path / "allowed"))
    folder = tmp_path / "job"
    folder.mkdir()
    jobs.write_json(folder / "request.json", {"kind": "full", "edit": junk_edit, "style": "car-wash-infomercial",
                                              "options": {}, "roots": [str(tmp_path)]})
    assert job_run.main(folder) == 1   # it gets as far as the footage, which is not a video
    error = jobs.read_json(folder / "result.json")["error"]
    assert "outside the folders" not in error
    assert "skia" in error or "ffprobe failed" in error
