import pytest
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("PYTEST_SKIP_MIGRATION_CHECK", "1")
os.environ.setdefault("PYTEST_SKIP_LLAMA_CHECK", "1")
# Before anything imports backend.celery_app: tasks a test sends stay in this
# process instead of reaching the live worker through the broker in .env.
os.environ.setdefault("DISABLE_CELERY", "true")

from types import SimpleNamespace

# Provide lightweight stand-ins for LlamaIndex classes during tests
try:
    from backend.api import enhanced_chat_api as chat_api
except ImportError:
    # Create a mock module if import fails
    import types
    chat_api = types.SimpleNamespace()
    chat_api.MessageRole = None
    chat_api.ChatMessage = None
    chat_api.ChatMemoryBuffer = None

if getattr(chat_api, 'MessageRole', None) is None:

    class _Role:
        def __init__(self, val):
            self.value = val

    class RoleMeta(type):
        def __iter__(cls):
            return iter([cls.USER, cls.ASSISTANT, cls.SYSTEM])

    class DummyMessageRole(metaclass=RoleMeta):
        USER = _Role("user")
        ASSISTANT = _Role("assistant")
        SYSTEM = _Role("system")

    chat_api.MessageRole = DummyMessageRole

if getattr(chat_api, 'ChatMessage', None) is None:

    class DummyChatMsg:
        def __init__(self, role=None, content=None):
            self.role = role
            self.content = content

    chat_api.ChatMessage = DummyChatMsg

if getattr(chat_api, 'ChatMemoryBuffer', None) is None:

    class DummyBuffer:
        @classmethod
        def from_defaults(cls, **_kwargs):
            return cls()

    chat_api.ChatMemoryBuffer = DummyBuffer

# ---- Test logging hooks ----
import json
from datetime import datetime, timezone

_results = []
_timestamp = datetime.now().strftime("%Y-%m-%d_%H%M")
_log_dir = os.path.join(os.path.dirname(__file__), "..", "..", "logs", "test_results")
os.makedirs(_log_dir, exist_ok=True)
_log_file = os.path.join(_log_dir, f"{_timestamp}_testlog.json")


# A whole test file that skips itself because a first-party import failed is
# not "not applicable" — it is a feature outage with the alarm switched off.
# 2026-08-28 the timeline-render tasks stopped importing and the only test on
# that chain skipped for a day. Silent guard reasons become collection errors
# here; a file that must stay out states an explicit reason instead.
_SILENT_GUARD_REASONS = (
    "backend modules not available",
    "flask or backend modules not available",
)


@pytest.hookimpl(tryfirst=True)
def pytest_collectreport(report):
    if not report.skipped or not isinstance(report.longrepr, tuple) or len(report.longrepr) < 3:
        return
    path, lineno, reason = report.longrepr
    if any(r in str(reason).lower() for r in _SILENT_GUARD_REASONS):
        report.outcome = "failed"
        report.longrepr = (
            f"{path}:{lineno}: this file skipped itself because a first-party import failed "
            f"({reason!r}). That hides a broken feature — fix the import, or if the code "
            f"this tests is intentionally absent, say so in the skip reason."
        )


def pytest_runtest_logreport(report):
    if report.when != "call":
        return
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "file": report.location[0],
        "test": report.nodeid,
        "status": report.outcome,
    }
    if report.failed:
        entry["traceback"] = getattr(report, "longreprtext", "")
        for name, content in report.sections:
            lname = name.lower()
            if "stdout" in lname:
                entry["stdout"] = content
            if "stderr" in lname:
                entry["stderr"] = content
    _results.append(entry)


def pytest_sessionfinish(session, exitstatus):
    with open(_log_file, "w", encoding="utf-8") as f:
        json.dump(_results, f, indent=2)
    summary = os.path.join(_log_dir, "test_summary.log")
    with open(summary, "a", encoding="utf-8") as f:
        sym = "\u2713" if exitstatus == 0 else "\u2717"
        f.write(f"{_timestamp} {sym} exit={exitstatus}\n")


@pytest.fixture(scope="session", autouse=True)
def _isolate_identity_encoder(tmp_path_factory):
    """Keep the test session off an identity encoder installed on this machine.

    Once a person clicks Install it lives under data/models/identity_encoder,
    and with it present the Cast identity check and the clip keyframe check
    take another path than they do in CI. The session reads an empty install
    root instead; a test that wants the encoder lays out a stand-in
    (backend/tests/fixtures/identity_encoder_stub.py) under its own tmp_path.
    """
    try:
        from backend.services import identity_encoder
    except Exception:
        yield
        return
    original = identity_encoder.install_root
    empty = tmp_path_factory.mktemp("identity_encoder")
    identity_encoder.install_root = lambda: empty
    try:
        yield
    finally:
        identity_encoder.install_root = original


@pytest.fixture(scope="session", autouse=True)
def _isolate_gpu_lock_file(tmp_path_factory):
    """Keep the test session off the production GPU lock file.

    The cross-process lease lives in pids/gpu_lock.json; a test that acquires
    it would block (or be blocked by) a render running in a real backend on
    the same checkout. Point the singleton at a private file for the session.
    """
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
    except Exception:
        yield
        return
    coord = get_gpu_coordinator()
    original = coord.LOCK_FILE
    coord.LOCK_FILE = tmp_path_factory.mktemp("pids") / "gpu_lock.json"
    try:
        yield
    finally:
        coord.LOCK_FILE = original


@pytest.fixture(scope="session", autouse=True)
def _isolate_job_queue_ledger(tmp_path_factory):
    """Keep the test session off the production job queue ledger.

    The job arbiter (services/job_arbiter.py) shares pids/job_queue.json with
    every process on the box; a test must not add to, or read, the line a real
    backend on the same checkout is using.
    """
    try:
        from backend.services import job_arbiter
    except Exception:
        yield
        return
    original = job_arbiter._LEDGER
    job_arbiter._LEDGER = job_arbiter.Ledger(tmp_path_factory.mktemp("pids") / "job_queue.json")
    try:
        yield
    finally:
        job_arbiter._LEDGER = original


@pytest.fixture(scope="session", autouse=True)
def _isolate_servo_archive(tmp_path_factory):
    """Keep the test session off the servo archive.

    ServoController.click records every attempt into
    data/training/knowledge/servo_archive.jsonl, which self-improvement reads
    as real clicks. Point the singleton at a private folder for the session.
    """
    try:
        from backend.services.servo_knowledge_store import get_servo_archive
    except Exception:
        yield
        return
    archive = get_servo_archive()
    original = (archive._archive_dir, archive._archive_path)
    archive._archive_dir = tmp_path_factory.mktemp("servo_knowledge")
    archive._archive_path = archive._archive_dir / "servo_archive.jsonl"
    try:
        yield
    finally:
        archive._archive_dir, archive._archive_path = original


@pytest.fixture(scope="session", autouse=True)
def _comfyui_installed_in_this_checkout():
    """Give the test session a checkout that has ComfyUI installed.

    plugins/comfyui/ComfyUI is machine-local: present on a box that pressed
    Install, absent in a fresh clone or a worktree. Without it every request
    for a ComfyUI render is refused before it is queued
    (comfyui_update_service.not_installed), so tests of a stopped ComfyUI
    would pass or fail by machine. The checkout's own tree counts as
    installed for the session; a test of the missing-ComfyUI path builds its
    own plugin folder under tmp_path, which is read as it is.
    """
    from pathlib import Path

    try:
        from backend.services import comfyui_update_service as cus
    except Exception:
        yield
        return
    original = cus.tree_is_installed
    own_tree = cus.DEFAULT_PLUGIN_ROOT / cus.LIVE_DIR

    def tree_is_installed(tree):
        return True if Path(tree) == own_tree else original(tree)

    cus.tree_is_installed = tree_is_installed
    try:
        yield
    finally:
        cus.tree_is_installed = original


@pytest.fixture(scope="session", autouse=True)
def _no_amd_gpu(tmp_path_factory):
    """Keep the test session off this machine's AMD GPU.

    plugins/audio_foundry/scripts/sa3_torch_build.py reads the ROCm driver's
    topology (/sys/class/kfd) to pick a torch build for an AMD card; on a
    machine with one, tests that fake nvidia-smi (or no GPU) would see it.
    Point it at an empty folder; tests of the AMD path pass their own.
    """
    import os

    original = os.environ.get("GUAARDVARK_KFD_NODES")
    os.environ["GUAARDVARK_KFD_NODES"] = str(tmp_path_factory.mktemp("kfd_nodes"))
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("GUAARDVARK_KFD_NODES", None)
        else:
            os.environ["GUAARDVARK_KFD_NODES"] = original


@pytest.fixture(autouse=True)
def _job_order_off(monkeypatch):
    """Run every test with job order off, the default, unless it switches it on.

    The setting is read from the database; with it pinned off here the suite
    exercises today's order and never asks the database for it. Tests of the
    arbiter turn it on themselves (backend/tests/unit/test_job_arbiter.py).
    """
    try:
        from backend.services import job_arbiter
    except Exception:
        return
    monkeypatch.setattr(job_arbiter, "enabled", lambda: False)


# CI has no RIFE weights, and most render tests ask for the default 2x frame
# interpolation, which the generator refuses without them. Treat RIFE as
# installed unless a test is marked `real_rife_check`.
@pytest.fixture(autouse=True)
def _rife_installed_for_render_tests(request, monkeypatch):
    if request.node.get_closest_marker("real_rife_check"):
        return
    try:
        from backend.services import video_model_registry
    except Exception:
        return
    monkeypatch.setattr(video_model_registry, "interpolation_refusal", lambda multiplier: None)
    # The same for the 2x upscaler, which CI does not hold either.
    monkeypatch.setattr(video_model_registry, "upscale_refusal", lambda wanted: None)


# A music video is refused up front when its keyframe model or melt is not on
# the machine, and CI holds neither. Tests of the checks themselves call the
# real functions, which they import by name before this runs.
@pytest.fixture(autouse=True)
def _music_video_installs_for_tests(monkeypatch):
    try:
        from backend.services import music_video_service
    except Exception:
        return
    monkeypatch.setattr(music_video_service, "keyframe_install_problem", lambda settings, rows=None: None)
    monkeypatch.setattr(music_video_service, "melt_problem", lambda: None)


# A Cast sheet, and an Images or Video render with a Cast, are refused up front
# when the base model the stills render on is not installed, and CI holds none.
# Tests of the check itself call the real function, which they import by name
# before this runs.
@pytest.fixture(autouse=True)
def _cast_base_installed_for_tests(monkeypatch):
    try:
        from backend.services import character_still_pipeline
    except Exception:
        return
    monkeypatch.setattr(character_still_pipeline, "still_base_need", lambda **kwargs: None)


# CI has no video model and no ComfyUI, and a long take's render is refused
# without them. Treat the take's model as ready unless a test is marked
# `real_render_check`.
@pytest.fixture(autouse=True)
def _long_take_model_ready_for_tests(request, monkeypatch):
    if request.node.get_closest_marker("real_render_check"):
        return
    try:
        from backend.services import long_shot
    except Exception:
        return
    monkeypatch.setattr(long_shot, "render_refusal", lambda project_id: None)
    monkeypatch.setattr(long_shot, "render_refusal_for", lambda model: None)


# CI has no Ollama, and a chat turn is refused (after trying to start it)
# without Ollama and the chat model; a picture needs a model that sees and a
# screen task starts the agent display. Treat all of it as ready unless a test
# is marked `real_chat_check`.
@pytest.fixture(autouse=True)
def _chat_model_ready_for_tests(request, monkeypatch):
    if request.node.get_closest_marker("real_chat_check"):
        return
    try:
        from backend.services.unified_chat_engine import UnifiedChatEngine
    except Exception:
        return
    monkeypatch.setattr(UnifiedChatEngine, "_chat_model_blocker", lambda self, emit_fn: None)
    import backend.services.unified_chat_engine as engine_module
    monkeypatch.setattr(engine_module, "chat_model_blocker", lambda model, emit_fn: None)
    monkeypatch.setattr(engine_module, "picture_reader_blocker", lambda model: None)
    try:
        from backend.services.agent_brain import AgentBrain
        monkeypatch.setattr(AgentBrain, "_screen_blocker", staticmethod(lambda emit_fn: None))
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _loopback_host_check_off(monkeypatch):
    """Run every test with the loopback Host check off unless it switches it on.

    By default the check follows whether a userspace tailscaled runs on the
    machine running the suite; pinned off, results do not depend on that.
    Tests of the check set GUAARDVARK_LOOPBACK_HOST_CHECK themselves
    (backend/tests/unit/test_loopback_host_check.py).
    """
    monkeypatch.setenv("GUAARDVARK_LOOPBACK_HOST_CHECK", "0")
