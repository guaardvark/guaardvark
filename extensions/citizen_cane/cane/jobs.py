"""Jobs: each one runs as its own process, one at a time, with its files in one folder.

A job's folder (under the output directory, named by the job id) holds request.json, job.json
(the record this module keeps), progress.json and result.json (written by the job's process,
cane.job_run), log.txt and the outputs. A separate process per job means a crash or a render
that runs out of memory fails that job only, and cancelling is a kill.

The record survives the service: job.json carries the pid of the job's process and how many
times it was started. A table that finds a waiting or running job on start ends whatever is
left of its process and queues it again; a job cut off twice is listed as interrupted, and one
whose process finished on its own in the meantime keeps the answer that process left. Because
starting a table ends processes, a table takes its folder for itself: a second service pointed
at the same folder stops with InUse before it touches anything.

A job may carry `notify`, a URL on this machine. Every change of status is posted there, and
progress at most twice a second, as {"id", "status", "progress", "result", "error"}.
"""
from __future__ import annotations

import json
import os
import queue
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import Config
from .style import ROOT

KINDS = ("render", "project", "full", "arrange")
ACTIVE = ("queued", "running")
KEEP = 200            # jobs listed; a folder goes only when its job is removed
MAX_ATTEMPTS = 2      # a job cut off this many times is not started again
MAX_WAIT_S = 25.0     # the longest a read may be held for a change
PROGRESS_EVERY_S = 0.5
STOP_GRACE_S = 2.0    # how long a job ended from outside stays "running", in case the service is going too
RUNNER = "cane.job_run"


class Busy(Exception):
    """A job that is waiting or running stands in the way; `ids` names them."""

    def __init__(self, ids: List[str]):
        super().__init__(", ".join(ids))
        self.ids = ids


class InUse(RuntimeError):
    """Another running service already keeps its jobs in this folder."""


def hold(root: Path) -> Optional[int]:
    """Take the jobs folder for this process, until it ends. Raises InUse when a live process
    has it. Returns the open folder, or None on a system or file system without file locks."""
    try:
        import fcntl
    except ImportError:
        return None
    try:
        fd = os.open(root, os.O_RDONLY)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise InUse(f"another Citizen Cane service is already using {root}. Stop it first, or give this one "
                    "its own folder with CANE_OUT.") from None
    except OSError:
        os.close(fd)
        return None
    return fd


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _commands() -> Dict[int, List[str]]:
    """The command line of every process this user can see."""
    found: Dict[int, List[str]] = {}
    proc = Path("/proc")
    if (proc / "self" / "cmdline").is_file():
        for p in proc.glob("[0-9]*"):
            try:
                found[int(p.name)] = (p / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
            except OSError:
                continue
        return found
    try:  # no /proc (macOS, the BSDs)
        listing = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return found
    for line in listing.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit():
            found[int(pid)] = command.split()
    return found


def runner_pids(folder: Path) -> List[int]:
    """Processes running the job in `folder`: python -m cane.job_run FOLDER, and the workers it forked."""
    want = str(folder)
    return sorted(pid for pid, cmd in _commands().items() if RUNNER in cmd and want in cmd)


def end_leftover(folder: Path, wait_s: float = 10.0) -> List[int]:
    """Kill what is left of a job after the service that started it died. A job is the leader
    of its own process group, so the group takes its workers and its ffmpeg with it."""
    mine = os.getpgrp()
    killed = []
    for pid in runner_pids(folder):
        try:
            group = os.getpgid(pid)
            if group == mine:
                continue  # never this process's own group, whatever its command line says
            os.killpg(group, signal.SIGKILL)
            killed.append(pid)
        except (ProcessLookupError, PermissionError):
            continue
    deadline = time.time() + wait_s
    while killed and runner_pids(folder) and time.time() < deadline:
        time.sleep(0.05)
    return killed


class JobTable:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.root = cfg.out_dir
        self.root.mkdir(parents=True, exist_ok=True)
        self._held = hold(self.root)   # before _recover: it ends processes that belong to this folder's service
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)   # a status or a stage moved
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._stage: Dict[str, Optional[str]] = {}
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._posts: "queue.Queue[tuple]" = queue.Queue()
        self._proc: Optional[subprocess.Popen] = None
        self._running: Optional[str] = None
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._recover()
        threading.Thread(target=self._work, name="cane-jobs", daemon=True).start()
        threading.Thread(target=self._post_loop, name="cane-notify", daemon=True).start()

    # ----------------------------------------------------------------- records

    def _recover(self) -> None:
        """Jobs from before this process started. Finished ones are listed. One that was waiting
        or running is queued again once its old process is gone, unless that process had already
        written its answer, or the job was already cut off MAX_ATTEMPTS times."""
        again, ended = [], []
        for f in sorted(self.root.glob("*/job.json"))[-KEEP:]:
            job = read_json(f)
            folder = f.parent
            if not isinstance(job, dict) or job.get("id") != folder.name:
                continue
            before = json.dumps(job, sort_keys=True)
            for key, default in (("from", None), ("attempt", 0), ("pid", None), ("title", job.get("name")),
                                 ("notify", None)):
                job.setdefault(key, default)
            job["dir"] = str(folder)   # a jobs folder copied from another machine keeps its records
            if job.get("status") in ACTIVE:
                # result.json is the last thing a job's process writes, and a start removes the one before it.
                left = read_json(folder / "result.json") if job["status"] == "running" else None
                end_leftover(folder)
                job["pid"] = None
                if isinstance(left, dict):
                    self._close(job, folder, left, None)
                    ended.append(job["id"])
                elif job["status"] == "running" and int(job.get("attempt") or 0) >= MAX_ATTEMPTS:
                    job.update(status="interrupted", finished=time.time(),
                               error=f"the service stopped {MAX_ATTEMPTS} times while this job was running, "
                                     "so it was not started again")
                    ended.append(job["id"])
                else:
                    job.update(status="queued", started=None)
                    again.append(job)
            if json.dumps(job, sort_keys=True) != before:
                write_json(f, job)
            self._jobs[job["id"]] = job
        for job in sorted(again, key=lambda j: j.get("created") or 0):
            self._queue.put(job["id"])
            self._tell(job["id"])
        for job_id in ended:
            self._tell(job_id)

    def _save(self, job: Dict[str, Any]) -> None:
        write_json(self.root / job["id"] / "job.json", job)

    def submit(self, kind: str, edit: Optional[Dict[str, Any]], style_id: str, options: Dict[str, Any], *,
               source: Optional[Dict[str, Any]] = None, local: bool = False, origin: Optional[str] = None,
               roots: Optional[List[str]] = None, notify: Optional[str] = None,
               title: Optional[str] = None) -> Dict[str, Any]:
        """Queue a job. `edit` is one that prepare_edit has already passed (absolute paths); an
        arrange job has a `source` instead. `origin` is the arrange job an edit came from, and
        `roots` the folders that job's plan says the edit reads."""
        job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
        folder = self.root / job_id
        folder.mkdir(parents=True)
        if kind == "arrange":
            request = {"kind": kind, "source": source, "style": style_id, "options": options, "local": bool(local)}
            name = str(options.get("name") or "cut")
        else:
            request = {"kind": kind, "edit": edit, "style": style_id, "options": options}
            if roots:
                request["roots"] = list(roots)
            name = edit["name"]
        write_json(folder / "request.json", request)
        job = {"id": job_id, "kind": kind, "name": name, "title": title or name, "style": style_id, "status": "queued",
               "created": time.time(), "started": None, "finished": None, "dir": str(folder), "from": origin,
               "attempt": 0, "pid": None, "notify": notify, "result": None, "error": None}
        with self._lock:
            self._jobs[job_id] = job
            self._save(job)
        self._queue.put(job_id)
        self._tell(job_id)
        return self.get(job_id)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            out = dict(job)
        if out["status"] == "running":
            out["progress"] = read_json(Path(out["dir"]) / "progress.json")
        return out

    def wait(self, job_id: str, wait_s: float) -> Optional[Dict[str, Any]]:
        """The job, held back until its status or its stage changes or `wait_s` seconds pass.
        A finished job is answered at once."""
        deadline = time.monotonic() + max(0.0, min(float(wait_s), MAX_WAIT_S))
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            was = (job["status"], self._stage.get(job_id))
            while job["status"] in ACTIVE and (job["status"], self._stage.get(job_id)) == was:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._changed.wait(left)
                job = self._jobs.get(job_id)
                if job is None:
                    return None
        return self.get(job_id)

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            ids = sorted(self._jobs, key=lambda i: self._jobs[i]["created"], reverse=True)[:KEEP]
        return [j for j in (self.get(i) for i in ids) if j]

    def counts(self) -> Dict[str, int]:
        with self._lock:
            states = [j["status"] for j in self._jobs.values()]
        return {s: states.count(s) for s in ACTIVE}

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        told = False
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job["status"] in ACTIVE:
                was_running = job["status"] == "running"
                job.update(status="cancelled", finished=time.time(), pid=None)
                self._save(job)
                if was_running and self._running == job_id and self._proc and self._proc.poll() is None:
                    try:
                        os.killpg(self._proc.pid, signal.SIGTERM)  # the job, its workers and its ffmpeg
                    except ProcessLookupError:
                        pass  # it ended on its own just now
                self._changed.notify_all()
                told = True
        if told:
            self._tell(job_id)
        return self.get(job_id)

    def remove(self, job_id: str) -> Optional[List[str]]:
        """Forget a finished job and delete its folder, with every job made from it. Raises Busy
        while any of them is waiting or running. Returns the ids removed, or None for an unknown job."""
        with self._changed:
            if job_id not in self._jobs:
                return None
            family = [job_id]
            for i in family:   # grows as it is read: jobs made from jobs made from this one
                family += [j["id"] for j in self._jobs.values() if j.get("from") == i and j["id"] not in family]
            busy = [i for i in family if self._jobs[i]["status"] in ACTIVE]
            if busy:
                raise Busy(busy)
            for i in family:
                del self._jobs[i]
                self._stage.pop(i, None)
            self._changed.notify_all()
        for i in family:
            folder = self.root / i
            if folder.parent == self.root and folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
        return family

    # ----------------------------------------------------------------- telling the caller

    def _tell(self, job_id: str, *, progress_only: bool = False) -> None:
        job = self.get(job_id)
        if not job or not job.get("notify"):
            return
        if progress_only and self._posts.qsize() > 4:
            return  # a slow listener gets fewer progress posts, never a growing backlog
        self._posts.put((job["notify"], {"id": job["id"], "status": job["status"], "progress": job.get("progress"),
                                         "result": job["result"], "error": job["error"]}))

    def _post_loop(self) -> None:
        while True:
            url, payload = self._posts.get()
            try:
                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                             headers={"Content-Type": "application/json"}, method="POST")
                self._opener.open(req, timeout=3).close()
            except Exception as e:   # a listener that is gone or slow never costs the job anything
                print(f"notify {url} for job {payload['id']} ({payload['status']}) failed: {e}", file=sys.stderr,
                      flush=True)

    # ----------------------------------------------------------------- running

    def _look(self, job_id: str, folder: Path, seen: Dict[str, Any]) -> None:
        """Read the running job's progress: wake the waiting reads when the stage changes, and
        post progress while it moves."""
        try:
            stamp = (folder / "progress.json").stat().st_mtime_ns
        except OSError:
            return
        if stamp == seen.get("stamp"):
            return
        seen["stamp"] = stamp
        progress = read_json(folder / "progress.json")
        if not isinstance(progress, dict):
            progress = {}
        if progress.get("stage") != self._stage.get(job_id):
            with self._changed:
                self._stage[job_id] = progress.get("stage")
                self._changed.notify_all()
        now = time.monotonic()
        if now - seen.get("told", 0.0) >= PROGRESS_EVERY_S:
            seen["told"] = now
            self._tell(job_id, progress_only=True)

    def _close(self, job: Dict[str, Any], folder: Path, res: Any, code: Optional[int]) -> None:
        """Finish a record from what the job's process left: its result.json and, when this
        table watched it end, its exit code."""
        res = res if isinstance(res, dict) else {}
        job.update(finished=time.time(), pid=None)
        if code in (0, None) and res.get("ok"):
            job.update(status="done", result=res.get("result"))
        else:
            try:
                tail = (folder / "log.txt").read_text(errors="replace")[-1500:]
            except OSError:
                tail = ""
            if code is not None and code < 0:
                try:
                    by = signal.Signals(-code).name
                except ValueError:
                    by = f"signal {-code}"
                ended = f"the job's process was ended by {by} before it finished"
            else:
                ended = f"the job's process exited with {code}"
            job.update(status="failed", error=res.get("error") or ended, problems=res.get("problems"), log_tail=tail)

    def _work(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._run(job_id)
            except Exception as e:   # one job that cannot be started or closed must not end the queue
                traceback.print_exc()
                self._give_up(job_id, f"the job could not be run: {type(e).__name__}: {e}")

    def _give_up(self, job_id: str, why: str) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:   # never leave it running beside the next job
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        with self._changed:
            self._running = None
            job = self._jobs.get(job_id)
            if job is not None and job["status"] in ACTIVE:
                job.update(status="failed", finished=time.time(), pid=None, error=why)
                try:
                    self._save(job)
                except OSError:
                    pass   # its folder is gone; the table still says what happened
            self._changed.notify_all()
        self._tell(job_id)

    def _run(self, job_id: str) -> None:
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None or job["status"] != "queued":
                return  # cancelled or removed while waiting
            folder = Path(job["dir"])
            for stale in ("progress.json", "result.json"):   # an earlier attempt's
                (folder / stale).unlink(missing_ok=True)
            self._stage.pop(job_id, None)
            self._proc = None
            with open(folder / "log.txt", "ab") as log:
                self._proc = subprocess.Popen([sys.executable, "-m", RUNNER, str(folder)], cwd=str(ROOT),
                                              stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            job.update(status="running", started=time.time(), pid=self._proc.pid,
                       attempt=int(job.get("attempt") or 0) + 1)
            self._save(job)
            self._running = job_id
            self._changed.notify_all()
        self._tell(job_id)
        seen: Dict[str, Any] = {}
        while True:
            try:
                code = self._proc.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                self._look(job_id, folder, seen)
        if code < 0 and job["status"] != "cancelled":
            # Ended by a signal this table did not send. A stop script ends the job and then the
            # service; were the job recorded as failed in between, the next start would not run it
            # again. Held as "running", it is failed only if this service is still here afterward.
            time.sleep(STOP_GRACE_S)
        res = read_json(folder / "result.json")
        with self._changed:
            self._running = None
            if job["status"] == "cancelled" or job_id not in self._jobs:
                return
            self._close(job, folder, res, code)
            self._save(job)
            self._changed.notify_all()
        self._tell(job_id)
