"""The research worker: the Celery worker that runs autoresearch, started on demand.

A research run owns the process that executes it for up to the run's wall-clock
budget plus the task limit above it (research_run_service.EXECUTE_RUN_TIME_LIMIT_S,
13 hours). On the main worker that put every chat helper, indexing job and render
behind it, so ``autoresearch.execute_run`` is routed to the ``research`` queue and
consumed here: one solo process, started by ``dispatch`` when a run is queued and
stopped by itself once it has had nothing to do for IDLE_EXIT_S. A box that never
runs autoresearch never starts it.

How it shares the machine:

- It cannot see the GPU (``CUDA_VISIBLE_DEVICES`` is empty from launch, as it is
  in every Celery worker once indexing_service is imported), so it holds no VRAM
  of its own. Its model calls go to Ollama, and each one first waits
  while a render or training job holds the cross-process GPU lease
  (backend/utils/gpu_check.wait_for_gpu_turn, wired in by research_run_service).
- It runs at a lower CPU priority (NICE_INCREMENT) and is the first of our
  processes the kernel's OOM killer picks (OOM_SCORE_ADJ).

stop.sh and start.sh stop it with the checkout's other Celery processes: both kill
every ``celery ... worker`` whose working directory is the checkout.

The render worker is the same machinery with other settings (RENDER below).
Long renders and trainings (a Long Take, a music video, a LoRA, an editor
timeline) are routed to its ``render`` queue, so the main worker keeps running
the scheduler, the health ping, indexing and outreach while one renders. It
keeps the GPU visible and runs at normal priority; the GPU itself is shared
through gpu_session's cross-process lease, which every routed task takes. It is
started by the first task sent to its queue (GuaardvarkCelery.send_task calls
wake_for_send), stops once idle like the research worker, and is started again
by a once-a-minute check (wake_waiting) if it died with work still queued.
"""
from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkerSpec:
    """One on-demand worker: its queue and how its process is set up."""

    queue: str
    env_marker: str
    hide_gpu: bool
    nice_increment: int
    # Raised to at least this for the worker; None keeps the process default.
    oom_score_adj: Optional[int]
    # Where a task goes when the worker cannot be started; None refuses the send.
    fallback_queue: Optional[str]
    idle_exit_s: float = 120.0

    @property
    def node(self) -> str:
        return self.queue

    @property
    def log_name(self) -> str:
        return f"celery_{self.queue}.log"

    @property
    def pid_name(self) -> str:
        return f"celery_{self.queue}.pid"

    @property
    def lock_name(self) -> str:
        return f"celery_{self.queue}.lock"

QUEUE = "research"
NODE = "research"  # celery node name: research@<host>
LOG_NAME = "celery_research.log"
PID_NAME = "celery_research.pid"
LOCK_NAME = "celery_research.lock"
# Set in the worker's environment by worker_env(); install() acts only when it is.
ENV_MARKER = "GUAARDVARK_RESEARCH_WORKER"

# The first message is queued before the worker has finished booting, so the idle
# timer only has to cover the moment between "ready" and receiving it. Two minutes
# also lets a run started right after another reuse the worker. Measured
# 2026-10-16: spawn to "ready" in about 1 s with warm file caches, 240 MB RSS idle.
IDLE_EXIT_S = 120.0
IDLE_POLL_S = 15.0
NICE_INCREMENT = 10
# Every Guaardvark process raises itself to +500 (backend/oom_priority.py); a
# background research run should go before any of them.
OOM_SCORE_ADJ = 800

RESEARCH = WorkerSpec(
    queue=QUEUE, env_marker=ENV_MARKER, hide_gpu=True, nice_increment=NICE_INCREMENT,
    oom_score_adj=OOM_SCORE_ADJ, fallback_queue=None, idle_exit_s=IDLE_EXIT_S,
)
# A render was started by a person and is worth as much as anything else here,
# so it keeps the default CPU priority and OOM score. When its worker cannot be
# started the task goes to the main worker, as every render did before.
# It writes logs/celery_render.log.
RENDER = WorkerSpec(
    queue="render", env_marker="GUAARDVARK_RENDER_WORKER", hide_gpu=False, nice_increment=0,
    oom_score_adj=None, fallback_queue="default",
)
SPECS = {spec.queue: spec for spec in (RESEARCH, RENDER)}


class WorkerStartError(RuntimeError):
    """An on-demand worker could not be started."""


def checkout_root() -> Path:
    """The checkout this code runs from (the worker's cwd, so stop.sh finds it)."""
    return Path(__file__).resolve().parents[2]


def worker_argv(root: Path, spec: WorkerSpec = RESEARCH) -> list[str]:
    return [
        sys.executable, "-m", "celery", "-A", "backend.celery_app.celery", "worker",
        f"--hostname={spec.node}@%h",
        f"--queues={spec.queue}",
        "--pool=solo",
        "--concurrency=1",
        "--without-gossip",
        "--loglevel=info",
        f"--logfile={root / 'logs' / spec.log_name}",
    ]


def worker_env(root: Path, base: Optional[dict] = None, spec: WorkerSpec = RESEARCH) -> dict:
    """The environment of the process that starts it, made into a worker's.

    It is started from the backend or from the main worker, so it inherits the
    .env those were started with; what start_celery.sh adds for a worker is added
    here, and what only the web process carries is dropped.
    """
    env = dict(os.environ if base is None else base)
    for key in [k for k in env if k.startswith("WERKZEUG_")]:
        env.pop(key)
    env.pop("GUAARDVARK_MCP_PROCESS", None)
    pythonpath = [str(root)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    for other in SPECS.values():
        env.pop(other.env_marker, None)
    env.update({
        spec.env_marker: "1",
        "CELERY_WORKER_MODE": "true",
        "GUAARDVARK_ENHANCED_MODE": "true",
        "GUAARDVARK_ROOT": str(root),
        "PYTHONPATH": os.pathsep.join(pythonpath),
    })
    if spec.hide_gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    elif env.get("CUDA_VISIBLE_DEVICES") == "":
        # Started from a process that hid the card from itself; a render needs it.
        env.pop("CUDA_VISIBLE_DEVICES")
    if spec.oom_score_adj is not None:
        # 0 is the operator switching the adjustment off; respect it.
        raw = env.get("GUAARDVARK_OOM_SCORE_ADJ", "500").strip()
        try:
            current = int(raw)
        except ValueError:
            current = 500
        if current != 0:
            env["GUAARDVARK_OOM_SCORE_ADJ"] = str(max(current, spec.oom_score_adj))
    return env


def _pid_path(root: Path, spec: WorkerSpec = RESEARCH) -> Path:
    return root / "pids" / spec.pid_name


def _is_worker(pid: int, spec: WorkerSpec = RESEARCH) -> bool:
    """A live, non-zombie process whose command line is this worker's."""
    try:
        import psutil

        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        cmd = " ".join(proc.cmdline())
    except Exception:  # noqa: BLE001 - gone, or not ours to read
        return False
    return "celery" in cmd and f"--queues={spec.queue}" in cmd


def running_pid(root: Optional[Path] = None, spec: WorkerSpec = RESEARCH) -> Optional[int]:
    """PID of this checkout's worker for ``spec`` while it runs, else None."""
    root = root or checkout_root()
    try:
        pid = int(_pid_path(root, spec).read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _is_worker(pid, spec) else None


_held_locks = threading.local()


@contextlib.contextmanager
def _launch_lock(root: Path, spec: WorkerSpec = RESEARCH) -> Iterator[None]:
    """Serializes "start if needed, then queue" against the worker's idle exit.

    Without it a worker could find its queue empty and stop in the same moment a
    run is queued for it, leaving the run waiting for a worker nobody starts.
    Platforms without fcntl have no lock; the window is then a few milliseconds.
    Re-entrant within a thread: a send made while the lock is held (dispatch's
    send reaching wake_for_send) does not wait on itself.
    """
    path = root / "pids" / spec.lock_name
    held = getattr(_held_locks, "paths", None)
    if held is None:
        held = _held_locks.paths = set()
    if str(path) in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        yield
        return
    with open(path, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        held.add(str(path))
        try:
            yield
        finally:
            held.discard(str(path))
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _reap(proc: subprocess.Popen, log_path: Path, spec: WorkerSpec = RESEARCH) -> None:
    code = proc.wait()
    if code:
        logger.warning("%s worker (PID %s) exited with %s; see %s", spec.queue, proc.pid, code, log_path)
    else:
        logger.info("%s worker (PID %s) stopped", spec.queue, proc.pid)


def _spawn(root: Path, spec: WorkerSpec = RESEARCH) -> int:
    log_path = root / "logs" / spec.log_name
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _pid_path(root, spec).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "ab") as log:
            proc = subprocess.Popen(
                worker_argv(root, spec),
                cwd=str(root),
                env=worker_env(root, spec=spec),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        _pid_path(root, spec).write_text(f"{proc.pid}\n")
    except OSError as e:
        raise WorkerStartError(f"could not start the {spec.queue} worker: {e}") from e
    # Waited on so a finished worker does not linger as a zombie under its parent.
    threading.Thread(
        target=_reap, args=(proc, log_path, spec), name=f"{spec.queue}-worker-reaper", daemon=True,
    ).start()
    logger.info("%s worker started (PID %s, log %s)", spec.queue, proc.pid, log_path)
    return proc.pid


def ensure_running(root: Optional[Path] = None, spec: WorkerSpec = RESEARCH) -> int:
    """Start the worker for ``spec`` unless it already runs; returns its PID."""
    root = root or checkout_root()
    return running_pid(root, spec) or _spawn(root, spec)


def dispatch(send: Callable[[], Any], *, root: Optional[Path] = None,
             spec: WorkerSpec = RESEARCH) -> Any:
    """Make sure the worker for ``spec`` runs, then call ``send`` to queue its work.

    Raises WorkerStartError, before ``send`` is called, when it cannot be started.
    """
    root = root or checkout_root()
    with _launch_lock(root, spec):
        ensure_running(root, spec)
        return send()


def _route_queue(celery_app, name: str, options: dict) -> Optional[str]:
    """The queue a task named ``name`` sent with ``options`` would go to."""
    queue = options.get("queue")
    if queue is None:
        try:
            queue = celery_app.amqp.router.route({}, name).get("queue")
        except Exception:  # noqa: BLE001 - unknown route: not an on-demand queue
            return None
    return getattr(queue, "name", queue)


def wake_for_send(celery_app, name: str, options: dict, send: Callable[[dict], Any]) -> Any:
    """Send a task, starting the on-demand worker its queue needs first.

    ``send(options)`` publishes the task. A task bound for a worker that cannot
    be started goes to the spec's fallback queue instead, or raises
    WorkerStartError when it has none. Tasks for other queues are sent as they
    are. Sends that cannot start a process (tests, DISABLE_CELERY) are left alone.
    """
    spec = SPECS.get(_route_queue(celery_app, name, options) or "")
    if spec is None or str(celery_app.conf.broker_url or "").startswith("memory://"):
        return send(options)
    root = checkout_root()
    with _launch_lock(root, spec):
        try:
            ensure_running(root, spec)
        except WorkerStartError as e:
            if spec.fallback_queue is None:
                raise
            logger.warning("%s; %s goes to the %s queue instead", e, name, spec.fallback_queue)
            return send({**options, "queue": spec.fallback_queue})
        return send({**options, "queue": spec.queue})


def wake_waiting(celery_app, root: Optional[Path] = None) -> list[str]:
    """Start each on-demand worker that is not running while its queue holds
    work (it was killed, or crashed, with tasks still queued). Returns the
    queues whose worker it started."""
    root = root or checkout_root()
    started = []
    for spec in SPECS.values():
        if running_pid(root, spec):
            continue
        with _launch_lock(root, spec):
            if running_pid(root, spec):
                continue
            try:
                if not _queue_length(celery_app, spec.queue):
                    continue
                ensure_running(root, spec)
            except Exception as e:  # noqa: BLE001 - looked at again next minute
                logger.warning("could not start the %s worker for its queued work: %s", spec.queue, e)
                continue
            started.append(spec.queue)
    return started


WAKE_TASK = "workers.wake_on_demand"
WAKE_INTERVAL_S = 60.0


# ---- inside an on-demand worker ------------------------------------------------

def _queue_length(celery_app, queue: str = QUEUE) -> int:
    """Messages waiting in ``queue``.

    Redis drops an empty list, so a passive declare of an empty queue reports it
    missing; that counts as nothing waiting.
    """
    from amqp.exceptions import ChannelError as AmqpChannelError
    from kombu.exceptions import ChannelError

    with celery_app.connection_for_read() as conn:
        try:
            return int(conn.default_channel.queue_declare(queue=queue, passive=True).message_count)
        except (ChannelError, AmqpChannelError):
            return 0


def _has_requests() -> bool:
    """A task is running here, or has been received and not started yet."""
    from celery.worker import state

    return bool(len(state.active_requests) or len(state.reserved_requests))


def _clear_pid_file(root: Optional[Path] = None, pid: Optional[int] = None,
                    spec: WorkerSpec = RESEARCH) -> None:
    """Remove the pid file if it names this process (or ``pid``)."""
    path = _pid_path(root or checkout_root(), spec)
    try:
        if int(path.read_text().strip()) == (pid or os.getpid()):
            path.unlink()
    except (OSError, ValueError):
        pass


class IdleWatch:
    """Stops an on-demand worker once it has been idle for ``idle_exit_s``.

    Idle means no request received or running and nothing waiting in the queue.
    The queue is read under the launch lock, and the pid file is removed before
    the stop, so a run queued from then on starts a new worker.
    """

    def __init__(self, celery_app, root: Path, *, idle_exit_s: float = IDLE_EXIT_S,
                 clock: Callable[[], float] = time.monotonic,
                 has_requests: Callable[[], bool] = _has_requests,
                 queue_length: Optional[Callable[[], int]] = None,
                 stop: Optional[Callable[[], None]] = None,
                 spec: WorkerSpec = RESEARCH):
        self._root = root
        self._spec = spec
        self._idle_exit_s = idle_exit_s
        self._clock = clock
        self._has_requests = has_requests
        self._queue_length = queue_length or (lambda: _queue_length(celery_app, spec.queue))
        self._stop = stop or (lambda: os.kill(os.getpid(), signal.SIGTERM))
        self._idle_since: Optional[float] = None

    def check(self) -> bool:
        """One look. True once the worker has been told to stop."""
        now = self._clock()
        if self._has_requests():
            self._idle_since = None
            return False
        if self._idle_since is None:
            self._idle_since = now
            return False
        if now - self._idle_since < self._idle_exit_s:
            return False
        queue = self._spec.queue
        with _launch_lock(self._root, self._spec):
            try:
                waiting = self._queue_length()
            except Exception as e:  # noqa: BLE001 - broker down: stay, look again
                logger.warning("%s worker: could not read the %s queue (%s)", queue, queue, e)
                return False
            if waiting or self._has_requests():
                self._idle_since = None
                return False
            logger.info("%s worker: idle for %.0f s with nothing queued; stopping",
                        queue, now - self._idle_since)
            _clear_pid_file(self._root, spec=self._spec)
            self._stop()
        return True


def _watch(watch: IdleWatch, poll_s: float) -> None:
    while True:
        time.sleep(poll_s)
        try:
            if watch.check():
                return
        except Exception:  # noqa: BLE001 - keep watching; a stuck worker is worse
            logger.exception("on-demand worker idle check failed")


def _register_wake_task(celery_app) -> None:
    """The once-a-minute check that restarts a dead worker with queued work.

    Registered in every process, so beat can send it and the main worker run it.
    """
    if WAKE_TASK in celery_app.tasks:
        return

    @celery_app.task(name=WAKE_TASK, ignore_result=True)
    def _wake_on_demand():
        return wake_waiting(celery_app)

    celery_app.conf.beat_schedule["wake-on-demand-workers"] = {
        "task": WAKE_TASK,
        "schedule": WAKE_INTERVAL_S,
        "options": {"queue": "health", "expires": WAKE_INTERVAL_S},
    }


def install(celery_app) -> None:
    """Register the wake check; inside an on-demand worker also connect its
    start-up and idle exit."""
    _register_wake_task(celery_app)
    spec = next((s for s in SPECS.values() if os.environ.get(s.env_marker) == "1"), None)
    if spec is None:
        return
    from celery.signals import worker_init, worker_ready, worker_shutdown

    @worker_init.connect(weak=False)
    def _lower_priority(**_ignored):
        if spec.nice_increment and hasattr(os, "nice"):
            try:
                os.nice(spec.nice_increment)
            except OSError as e:
                logger.warning("%s worker: could not lower its CPU priority: %s", spec.queue, e)

    @worker_ready.connect(weak=False)
    def _start_idle_watch(**_ignored):
        watch = IdleWatch(celery_app, checkout_root(), idle_exit_s=spec.idle_exit_s, spec=spec)
        threading.Thread(
            target=_watch, args=(watch, IDLE_POLL_S), name=f"{spec.queue}-worker-idle", daemon=True,
        ).start()

    @worker_shutdown.connect(weak=False)
    def _forget_pid(**_ignored):
        _clear_pid_file(spec=spec)
