"""
SelfImprovementService — autonomous self-improvement loop.

Three modes:
  1. Scheduled: periodic test suite runs with auto-fix
  2. Reactive: error-triggered self-healing
  3. Directed: user/Claude-submitted improvement tasks

Plus: servo optimization (periodic click calibration analysis)

TO RE-ENABLE SELF-IMPROVEMENT:
  1. POST /api/self-improvement/toggle {"enabled": true}
  2. POST /api/self-improvement/lock-codebase {"locked": false}
  3. Ensure Celery beat is running (start.sh handles this)
  4. Servo optimization runs every 3 hours (or POST /api/self-improvement/servo/optimize)
  5. General self-check runs every N hours (GUAARDVARK_SELF_IMPROVEMENT_INTERVAL, default 6)
"""
import ast
import dataclasses
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.utils.isolated_env import isolated_env
from backend.utils.node_identity import local_node_id

logger = logging.getLogger(__name__)

# Test runs this service starts never reach a database. An address nothing
# listens on, not an unset DATABASE_URL: config replaces a missing one with the
# default local address, which is a stock install's own database.
_UNREACHABLE_DATABASE_URL = "postgresql://self-improvement-tests@127.0.0.1:1/none"


# The tests the self-check and the snapshot read as the system's health. Tests
# that drive a live model are marked integration (conftest_sandbox.requires_llm)
# and left out: they pass or fail by the model's draw, and a "fix" for one would
# change working code.
_HEALTH_RUN_TESTS = (
    "backend/tests/test_self_improvement.py",
    "backend/tests/test_code_tools.py",
    "-m", "not integration",
)

# What the code agent needs to propose a fix; edit_code only stages one here.
FIX_TOOLS = ("read_code", "search_code", "system_map_query", "edit_code")

FIX_PROMPT = """You work on Guaardvark's own source code: you are given one problem and propose the smallest change that solves it, or say why none is needed.

- read_code reads a file, or part of it with start_line and end_line. search_code finds exact text. system_map_query says what calls, imports or tests something.
- edit_code proposes the change: old_text is copied exactly from the file and occurs once in it, new_text takes its place and must leave the file valid. Nothing is written; a person reviews it.

Only the latest tool result stays in view, so read the few lines you need, then decide. Rely on what the task and the tools show, never on what a file probably contains. Once edit_code has accepted the change, or when no change is needed, stop calling tools and say in two or three plain sentences what you changed or concluded, and why."""

# Chat models tried on two real findings of this repository (2026-12-31): an
# address one handler refused for another, and a function nothing uses.
# gemma4:12b explained both and proposed a fix that held for the second;
# qwen3.5:4b proposed nothing in three rounds, re-reading one file until its
# steps ran out, and gemma4:e2b nothing in one. (qwen3.5:2b was not tried: it
# is the smaller of its family.) When the chat model is one that cannot do this
# work, an installed one that can does it instead.
FIX_MODELS = ("gemma4:12b",)
# Tokens such a model is loaded with. Left to itself it keeps the window it was
# last loaded with (4,096 was seen), which one page of a file overflows.
FIX_WINDOW = 16384
TOO_SMALL_TO_FIX = frozenset({"qwen3.5:4b", "qwen3.5:2b", "gemma4:e2b"})

MAP_FINDINGS_SETTING = "self_improvement_map_findings"

# A run still "running" this long after it started has lost its worker: Celery
# kills every task at 40 minutes (task_time_limit in backend/celery_app.py), and
# a reactive heal in the API process is one agent call. Two hours leaves room.
STALE_RUN_AFTER = timedelta(hours=2)
# Written to error_message so the scan views and the jobs list show why.
STALE_RUN_REASON = "Interrupted: the worker running this scan stopped before it finished"


def _test_env(**extra) -> Dict[str, str]:
    # Nor the task queue, Redis or ComfyUI: a test that covers a fix can be any
    # test in the tree.
    env = isolated_env()
    # COLUMNS: pytest cuts its failure summary to the terminal width, and with
    # no terminal that is 80 columns, which drops the error message.
    env.update(DATABASE_URL=_UNREACHABLE_DATABASE_URL, GUAARDVARK_MODE="test", COLUMNS="240", **extra)
    # A temp dir inside the checkout is dropped so pytest's tmp_path lands in the
    # system one. start.sh points TMPDIR at data/piptmp while it installs
    # dependencies, and the processes it starts keep it; a test sandbox under
    # git-ignored data is refused by the code tools as local data.
    checkout = Path(os.environ.get("GUAARDVARK_ROOT", ".")).resolve()
    for var in ("TMPDIR", "TEMP", "TMP"):
        value = env.get(var)
        if value and Path(value).resolve().is_relative_to(checkout):
            del env[var]
    return env


def _is_codebase_locked() -> bool:
    """User-facing kill switch — same semantics as before (default UNLOCKED).

    Affects ALL agent code edits, including user-initiated ones via chat. The
    self-improvement-specific apply gate is `_is_self_improvement_apply_enabled()`
    below; this one stays as the global emergency brake the user controls.
    """
    lock_file = os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "data", ".codebase_lock")
    if os.path.exists(lock_file):
        return True
    try:
        from backend.models import db, SystemSetting
        setting = db.session.query(SystemSetting).filter_by(key="codebase_locked").first()
        return setting and setting.value.lower() == "true"
    except Exception:
        return False


def _is_self_improvement_enabled() -> bool:
    """Analysis-path gate. Defaults to ENABLED when there's no explicit setting.

    "Enabled" means the scan-and-propose loop is allowed to run. The actual
    apply step inside that loop is governed by `_is_self_improvement_apply_enabled()`
    (default False) — so analysis surfaces proposals out of the box, but the
    agent doesn't auto-rewrite files until the user explicitly opts in.
    Existing installs that explicitly disabled self-improvement keep their
    setting.
    """
    try:
        from backend.models import db, SystemSetting
        setting = db.session.query(SystemSetting).filter_by(key="self_improvement_enabled").first()
        if setting is None:
            return True  # no explicit choice → analysis on (apply still gated)
        return setting.value.lower() == "true"
    except Exception:
        return False  # DB unreachable → don't run scheduled work


def _is_self_improvement_apply_enabled() -> bool:
    """Whether the self-improvement loop is allowed to actually write files.

    Defaults to False — analysis runs and proposes, but no edits happen until
    the user sets `self_improvement_apply_enabled=true` in system_setting.
    This is checked inside the code-edit tool when `_self_improvement_context`
    is set on the call, so user-initiated chat edits are unaffected.
    """
    try:
        from backend.models import db, SystemSetting
        setting = db.session.query(SystemSetting).filter_by(
            key="self_improvement_apply_enabled"
        ).first()
        if setting is None:
            return False  # default: analysis-only, no apply
        return setting.value.lower() == "true"
    except Exception:
        return False  # DB unreachable → fail closed, no apply


def map_findings_enabled() -> bool:
    """Self-improvement page: after a clean self-check, work on one System Map
    finding, medium ones included. Off until a person switches it on; new high
    findings are worked on either way (runtime_audit.reconcile_and_emit)."""
    try:
        from backend.models import db, SystemSetting
        setting = db.session.query(SystemSetting).filter_by(key=MAP_FINDINGS_SETTING).first()
        return bool(setting and (setting.value or "").strip().lower() == "true")
    except Exception:
        return False


class SelfImprovementService:
    """Manages the autonomous self-improvement loop."""

    _instance = None
    _lock = threading.Lock()

    # Terminal status a cancelled run ends in; reported by every status route.
    CANCELLED = "cancelled"
    # Runs cancelled from inside this process. Class-level so a checkpoint can
    # read it whatever way the singleton was built; the run row is the flag
    # that crosses processes (the API usually cancels a Celery worker's run).
    _cancel_requested_ids: set = set()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._error_tracker = defaultdict(list)  # fingerprint -> [timestamps]
        self._running = False
        self._current_run = None
        self._current_run_id = None  # tagged onto every progress event so the UI can pin
        self._current_trigger = None  # handed to edit_code with the run id
        logger.info("SelfImprovementService initialized")

    def _emit_progress(self, stage: str, detail: str = "", progress: float = 0.0, **extra):
        """Emit a self-improvement progress event via SocketIO.

        Auto-tags the current run_id so frontends can filter events to a
        specific scan — otherwise parallel scans (or stale listeners) would
        see a smear of unrelated progress lines.
        """
        try:
            from backend.socketio_instance import socketio
            payload = {
                "stage": stage,
                "detail": detail,
                "progress": progress,
                "running": self._running,
                "timestamp": time.time(),
                "run_id": self._current_run_id,
                **extra,
            }
            socketio.emit("self_improvement_progress", payload)
        except Exception:
            pass  # Socket may not be available in test mode

    def _gates_open(self) -> bool:
        """The codebase is unlocked and self-improvement is switched on.

        A running scan re-reads these between fixes, so locking the codebase
        or switching self-improvement off stops it at the next one.
        """
        if _is_codebase_locked():
            logger.warning("Self-improvement blocked: codebase is locked")
            return False
        if not _is_self_improvement_enabled():
            logger.info("Self-improvement is disabled")
            return False
        return True

    def _is_safe_to_run(self) -> bool:
        if not self._gates_open():
            return False
        if self._running:
            logger.warning("Self-improvement already running")
            return False
        return True

    def request_cancel(self, run_id: int) -> bool:
        """Ask a running scan to stop at its next checkpoint.

        The run row is the flag: its status flips to ``cancelled`` now, so the
        status routes report it immediately, and the runner re-reads the row
        between steps and finishes without overwriting it. The step in flight
        (the pytest subprocess can take minutes) is not interrupted. Returns
        False for an unknown run or one that has already finished.
        """
        from backend.models import db, SelfImprovementRun
        run = db.session.get(SelfImprovementRun, run_id)
        if run is None or run.status != "running":
            return False
        run.status = self.CANCELLED
        run.error_message = "Cancelled by the user"
        db.session.commit()
        self._cancel_requested_ids.add(run_id)
        # run_id is passed explicitly: the API process has no _current_run_id.
        self._emit_progress("cancelled", "Stopping at the next step", 0.0,
                            status=self.CANCELLED, run_id=run_id)
        return True

    def _cancel_requested(self, run_id: Optional[int]) -> bool:
        """Checkpoint between steps: was this run cancelled, here or elsewhere?

        Reads the status column directly rather than the loaded row, so a
        cancel committed by another process is seen and the row's pending
        changes are untouched.
        """
        if run_id is None:
            return False
        if run_id in self._cancel_requested_ids:
            return True
        try:
            from backend.models import db, SelfImprovementRun
            status = db.session.query(SelfImprovementRun.status).filter_by(id=run_id).scalar()
        except Exception as e:
            logger.debug(f"Cancel checkpoint could not read run {run_id}: {e}")
            return False
        if status == self.CANCELLED:
            self._cancel_requested_ids.add(run_id)
            return True
        return False

    def _finish_cancelled(self, run_record, start_time: float, changes: List[Dict]) -> Dict[str, Any]:
        """Close out a run that hit a cancel checkpoint, keeping the fixes it staged."""
        from backend.models import db
        run_record.status = self.CANCELLED
        run_record.changes_made = json.dumps(changes)
        run_record.duration_seconds = time.time() - start_time
        db.session.commit()
        self._emit_progress("cancelled", f"Stopped after {len(changes)} fix(es) staged", 1.0,
                            status=self.CANCELLED, fixes_staged=len(changes))
        return {"success": False, "cancelled": True, "run_id": run_record.id,
                "fixes_staged": len(changes), "changes": changes}

    @staticmethod
    def _staged_fixes(run_id: Optional[int]) -> list:
        """PendingFix rows this run staged, oldest first."""
        if run_id is None:
            return []
        from backend.models import PendingFix
        return PendingFix.query.filter_by(run_id=run_id).order_by(PendingFix.id).all()

    @staticmethod
    def _staged_changes(fixes: list, failure: Dict[str, str],
                        answer: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """One change record per staged fix for ``failure``.

        The agent's closing answer describes the fix when it gave one; the
        staged row's own description is the fallback.
        """
        answer_text = (answer or {}).get("fix_description") or ""
        return [
            {"file": f.file_path, "test": failure["test_name"], "pending_fix_id": f.id,
             "fix_description": (answer_text or f.fix_description or "")[:500]}
            for f in fixes
        ]

    def dispatch_precheck(self) -> Dict[str, Any]:
        """Public, side-effect-free check of whether a directed dispatch can run.

        Returns {"ok": bool, "reason": str}. Lets callers (e.g. the System-Map
        dispatch endpoint) show the user the REAL reason immediately instead of a
        silent no-op, before queuing async work."""
        if _is_codebase_locked():
            return {"ok": False, "reason": (
                "Codebase is locked (data/.codebase_lock or the codebase_locked "
                "SystemSetting). Unlock via POST /api/self-improvement/lock-codebase "
                "{\"locked\": false} to allow edits.")}
        if not _is_self_improvement_enabled():
            return {"ok": False, "reason": (
                "Self-improvement is disabled — enable via POST "
                "/api/self-improvement/toggle {\"enabled\": true}.")}
        if self._running:
            return {"ok": False, "reason": "A self-improvement run is already in progress."}
        return {"ok": True, "reason": "ready"}

    def _error_fingerprint(self, file: str, line: int, error_type: str) -> str:
        raw = f"{file}:{line}:{error_type}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    _NO_DETAIL = "Test failed (see output for details)"

    @staticmethod
    def _test_counts(pytest_output: str) -> Dict[str, int]:
        """The counts on pytest's closing line ("12 passed, 4 deselected in
        1.6s"), by name; empty when the run printed none."""
        closing = re.findall(r"^=*\s*((?:\d+ [a-z]+(?:, )?)+) in [\d.]+s", pytest_output, re.MULTILINE)
        if not closing:
            return {}
        return {name: int(number) for number, name in re.findall(r"(\d+) ([a-z]+)", closing[-1])}

    def _parse_test_failures(self, pytest_output: str) -> List[Dict[str, str]]:
        """Each failed test once, with the error pytest reported for it.

        The summary line carries the message when it fits the terminal width;
        when it does not, the error is read from the test's traceback section,
        so a fix attempt always starts from the real error.
        """
        found: Dict[tuple, Dict[str, str]] = {}
        for match in re.finditer(r"^FAILED\s+(\S+?)::(\S+)(?:\s+-\s+(.*))?$", pytest_output, re.MULTILINE):
            file_path, test_name, error = match.groups()
            key = (file_path.strip(), test_name.strip())
            error = (error or "").strip()
            if key not in found or (error and found[key]["error"] == self._NO_DETAIL):
                found[key] = {"file": key[0], "test_name": key[1], "error": error or self._NO_DETAIL}
        for failure in found.values():
            if failure["error"] == self._NO_DETAIL or failure["error"].endswith("..."):
                detail = self._traceback_error(pytest_output, failure["test_name"])
                if detail:
                    failure["error"] = detail
        return list(found.values())

    @staticmethod
    def _traceback_error(pytest_output: str, test_name: str) -> str:
        """The `E` lines of one test's traceback section (--tb=short/long),
        or "" when the output has none (--tb=no)."""
        # Class::method node ids head their section "Class.method"; parametrised
        # ids keep their brackets.
        title = re.escape(test_name.replace("::", "."))
        section = re.search(rf"^_+ {title} _+$(.*?)(?=^_+ .* _+$|^=+ .* =+$|\Z)",
                            pytest_output, re.MULTILINE | re.DOTALL)
        if not section:
            return ""
        lines = [ln[1:].strip() for ln in section.group(1).splitlines() if ln.startswith("E ")]
        return "\n".join(lines[:8])[:1200]

    def _confirm_failures(self, failures: List[Dict[str, str]], root: str):
        """(failures that fail again, failures that passed when re-run).

        Re-runs only the failing tests. If the re-run cannot be read (it
        errors, or fails without naming a test), the first run's failures
        stand."""
        if not failures:
            return failures, []
        node_ids = [f"{f['file']}::{f['test_name']}" for f in failures]
        try:
            rerun = subprocess.run(
                ["python3", "-m", "pytest", *node_ids, "-v", "--tb=short", "--no-header"],
                capture_output=True, text=True, timeout=300, cwd=root, env=_test_env(),
            )
        except Exception as e:
            logger.warning(f"Re-running the failing tests failed ({e}); acting on the first run")
            return failures, []
        again = {(f["file"], f["test_name"]) for f in self._parse_test_failures(rerun.stdout + rerun.stderr)}
        if rerun.returncode != 0 and not again:
            return failures, []
        confirmed = [f for f in failures if (f["file"], f["test_name"]) in again]
        flaky = [f for f in failures if (f["file"], f["test_name"]) not in again]
        if flaky:
            logger.info(f"Self-check: {len(flaky)} failure(s) passed on a re-run and are left alone as flaky")
        return confirmed, flaky

    def snapshot_pytest(self, timeout: int = 120) -> Dict[str, Any]:
        """Analysis-only pytest snapshot. Never dispatches fixes or writes files.

        Used by the overnight research director as a preflight signal. Tests
        red is information, not a license to apply. If a self-check is already
        running, we skip rather than race it.
        """
        if _is_codebase_locked():
            return {"ok": False, "skipped": True, "reason": "codebase_locked", "red": False}
        if not _is_self_improvement_enabled():
            return {"ok": False, "skipped": True, "reason": "self_improvement_disabled", "red": False}
        if self._running:
            return {"ok": False, "skipped": True, "reason": "si_already_running", "red": False}
        root = os.environ.get("GUAARDVARK_ROOT", ".")
        try:
            result = subprocess.run(
                ["python3", "-m", "pytest", *_HEALTH_RUN_TESTS,
                 "-q", "--tb=no", "--no-header"],
                capture_output=True, text=True, timeout=timeout, cwd=root,
                env=_test_env(),
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "skipped": False, "reason": "pytest_timeout",
                    "red": True, "failures": -1, "return_code": None}
        except Exception as e:
            return {"ok": False, "skipped": False, "reason": f"pytest_error:{e.__class__.__name__}",
                    "red": False, "failures": 0, "return_code": None}
        failures = self._parse_test_failures(result.stdout + result.stderr)
        red = bool(failures) or result.returncode != 0
        return {
            "ok": True,
            "skipped": False,
            "red": red,
            "failures": len(failures),
            "return_code": result.returncode,
        }

    def run_self_check(self) -> Dict[str, Any]:
        """Mode 1: Run test suite, identify failures, dispatch agent to fix.

        Each fix the agent stages is tested against its failing test file in a
        scratch copy of the checkout (_verify_fix), and the result is written
        on the pending fix for the person who reviews it.
        """
        if not self._is_safe_to_run():
            return {"success": False, "reason": "Self-improvement cannot run"}

        self._running = True
        self._current_trigger = "scheduled"
        start_time = time.time()
        run_record = None
        run_id = None
        error = None
        self._emit_progress("starting", "Initializing self-check", 0.0)

        try:
            from backend.models import db, SelfImprovementRun
            run_record = SelfImprovementRun(
                trigger="scheduled",
                status="running",
                node_id=local_node_id(),
            )
            db.session.add(run_record)
            db.session.commit()
            run_id = run_record.id
            self._current_run_id = run_id

            # Re-emit now that we have a run_id so late subscribers still catch it
            self._emit_progress("starting", "Initializing self-check", 0.05,
                                trigger=run_record.trigger)
            self._emit_progress("testing", "Running test suite", 0.1)
            root = os.environ.get("GUAARDVARK_ROOT", ".")
            result = subprocess.run(
                ["python3", "-m", "pytest", *_HEALTH_RUN_TESTS, "-v", "--tb=short", "--no-header"],
                capture_output=True, text=True, timeout=300, cwd=root,
                env=_test_env(),
            )

            test_output = result.stdout + result.stderr
            failures = self._parse_test_failures(test_output)
            # Some of these tests drive the model and fail now and then. A test
            # that passes when run again is flaky, not broken, and a "fix" for it
            # would change working code: only failures that repeat are acted on.
            failures, flaky = self._confirm_failures(failures, root)

            counts = self._test_counts(test_output)
            run_record.test_results_before = json.dumps({
                "total_failures": len(failures),
                "failures": failures,
                "flaky": flaky,
                "return_code": result.returncode,
                # What "success" on a clean run covers: how many tests ran, of
                # which files, and how many were left out as model-driven.
                **counts,
                "test_files": [arg for arg in _HEALTH_RUN_TESTS if arg.endswith(".py")],
            })

            if self._cancel_requested(run_id):
                return self._finish_cancelled(run_record, start_time, [])

            self._emit_progress("analyzed", f"Found {len(failures)} failure(s)", 0.3,
                                failures_found=len(failures), return_code=result.returncode)

            if not failures and result.returncode == 0:
                run_record.status = "success"
                run_record.duration_seconds = time.time() - start_time
                db.session.commit()
                passed = counts.get("passed")
                message = f"All {passed} self-check tests passing" if passed else "All tests passing"
                self._emit_progress("complete", message, 1.0, status="success")
                return {"success": True, "message": message, "failures": 0, **counts}

            if not failures and flaky:
                run_record.status = "success"
                run_record.duration_seconds = time.time() - start_time
                db.session.commit()
                message = f"{len(flaky)} failure(s) passed on a re-run; left alone as flaky"
                self._emit_progress("complete", message, 1.0, status="success")
                return {"success": True, "message": message, "failures": 0, "flaky": len(flaky)}

            # Return code nonzero but parser found nothing — record as unparsed failure
            if not failures and result.returncode != 0:
                failures = [{"file": "unknown", "test_name": "unparsed_failure", "error": test_output[-500:]}]

            # A fix counts only when the agent staged a PendingFix for this run;
            # its closing answer alone ("I could not find the problem") is not one.
            changes = []
            verifications = []
            turned_down = 0
            from backend.services import job_arbiter
            for i, failure in enumerate(failures):
                # Job order on: each fix is a step; hold before it while a chat
                # or voice turn runs.
                job_arbiter.yield_point("self_improvement", run_id, label="Self-improvement",
                                        should_stop=lambda: self._cancel_requested(run_id))
                if self._cancel_requested(run_id):
                    return self._finish_cancelled(run_record, start_time, changes)
                # Not _is_safe_to_run: this run is the one running, so it would always stop here.
                if not self._gates_open():
                    break
                progress = 0.3 + (0.6 * (i / max(len(failures), 1)))
                self._emit_progress("fixing", f"Fixing {failure['test_name']} ({i+1}/{len(failures)})",
                                    progress, current_fix=i+1, total_fixes=len(failures))
                worked = self._work_until_it_holds(
                    failure, label=failure["test_name"], test_files=[failure["file"]], progress=progress,
                    current_fix=i+1, total_fixes=len(failures))
                verifications.extend(worked["verifications"])
                turned_down += len(worked["turned_down"])
                changes.extend(worked["changes"])

            if self._cancel_requested(run_id):
                return self._finish_cancelled(run_record, start_time, changes)

            run_record.changes_made = json.dumps(changes)
            if verifications:
                run_record.test_results_after = json.dumps(verifications)
            fixes_verified = sum(1 for c in changes if (c.get("verification") or {}).get("all_passed"))
            if changes:
                run_record.status = "success"
                message = f"{len(changes)} fix(es) staged for review"
            else:
                run_record.status = "failed"
                message = f"No fix staged for {len(failures)} failure(s)"
                if turned_down:
                    message += f"; {turned_down} proposed and turned down by their checks"
                run_record.error_message = message
            run_record.duration_seconds = time.time() - start_time
            db.session.commit()

            if changes:
                self._broadcast_learnings(changes, run_record)

            self._emit_progress("complete", message, 1.0,
                                status=run_record.status, fixes_staged=len(changes),
                                fixes_verified=fixes_verified, failures_found=len(failures))

            return {
                "success": bool(changes),
                "run_id": run_id,
                "message": message,
                "failures_found": len(failures),
                "fixes_staged": len(changes),
                "fixes_verified": fixes_verified,
                "changes": changes,
            }

        except Exception as e:
            error = e
            logger.error(f"Self-check failed: {e}", exc_info=True)
            self._emit_progress("error", str(e)[:200], 0.0, status="failed")
            return {"success": False, "reason": str(e)}
        finally:
            if run_id is not None:
                self._fail_if_still_running(run_id, error, time.time() - start_time)
            self._running = False
            self._current_run_id = None
            self._current_trigger = None

    def _attempt_fix(self, failure: Dict[str, str], message: str = None) -> Optional[Dict[str, Any]]:
        """Dispatch code_assistant agent to fix a test failure (or run `message`)."""
        try:
            from backend.services.agent_executor import AgentExecutor
            from backend.services.agent_config import AgentConfigManager
            from backend.services.agent_tools import get_tool_registry

            config_manager = AgentConfigManager()
            agent_config = config_manager.get_agent("code_assistant")
            if not agent_config:
                logger.error("code_assistant agent not found")
                return None

            # Every offered tool's schema is in every call: the whole registry
            # is several times a small model's context window.
            agent_config = dataclasses.replace(agent_config, tools=list(FIX_TOOLS), system_prompt=FIX_PROMPT)
            registry, missing = get_tool_registry().subset(agent_config.tools)
            if missing:
                logger.warning(f"Self-improvement agent runs without: {', '.join(missing)}")
            executor = AgentExecutor(
                tool_registry=registry,
                llm=self._fix_llm(agent_config.model),
                max_iterations=agent_config.max_iterations,
                agent=agent_config,
            )

            message = message or self._failure_message(failure)

            executor.set_tool_context(
                _self_improvement_context=True,
                _reasoning=(failure.get("about") or message)[:1500],
                _run_id=self._current_run_id,
                _trigger=getattr(self, "_current_trigger", None),
                _places=failure.get("places"),
            )

            result = executor.execute(message)

            # Out of steps: the text is pieced together from what was read, not
            # a conclusion the agent came to.
            ran_out = bool(result) and result.iterations >= agent_config.max_iterations
            if result and not ran_out and self._is_an_answer(result.final_answer):
                self._send_written_edit(result.final_answer, executor)
                return {
                    "file": failure["file"],
                    "test": failure["test_name"],
                    "fix_description": result.final_answer[:2000],
                    "iterations": result.iterations,
                }
            return None

        except Exception as e:
            logger.error(f"Agent fix attempt failed for {failure['test_name']}: {e}", exc_info=True)
            return None

    @staticmethod
    def _fix_llm(pinned: Optional[str] = None):
        """The model that works on a fix: the one pinned on the agent, else the
        chat model, else, when that is known to be too small for it, an
        installed model that is not. None is the chat model."""
        from backend.utils.llm_service import get_llm_instance, get_saved_active_model_name
        from backend.utils.ollama_resource_manager import model_installed
        name = pinned
        try:
            if not name and get_saved_active_model_name() in TOO_SMALL_TO_FIX:
                name = next((m for m in FIX_MODELS if model_installed(m)), None)
        except Exception as e:  # noqa: BLE001 - the chat model is still there
            logger.warning(f"Could not choose a model for the fix, using the chat model: {e}")
        if not name:
            return None
        logger.info(f"Self-improvement works with {name}")
        return get_llm_instance(model=name, request_timeout=600, num_ctx=FIX_WINDOW)

    def _send_written_edit(self, answer: str, executor) -> None:
        """Make the edit_code call an answer spells out as text. Some local
        models write the call in full instead of making it. It goes through the
        tool as any call does, when the run has staged nothing yet."""
        edit = self._written_edit(answer)
        if edit is None or any(f.status == "proposed" for f in self._staged_fixes(self._current_run_id)):
            return
        sent = executor.tool_registry.execute_tool("edit_code", agent_context=executor._tool_context, **edit)
        logger.info(f"Sent the edit the answer wrote out: {'staged' if sent.success else sent.error}")

    @staticmethod
    def _written_edit(text: str) -> Optional[Dict[str, str]]:
        """{filepath, old_text, new_text} of the first complete ``edit_code(...)``
        in ``text`` whose arguments are all plain strings, or None."""
        start = text.find("edit_code(")
        while start >= 0:
            end = text.find(")", start)
            while end >= 0:
                try:
                    call = ast.parse(text[start:end + 1], mode="eval").body
                    given = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
                except (SyntaxError, ValueError, AttributeError):
                    end = text.find(")", end + 1)
                    continue
                if set(given) >= {"filepath", "old_text", "new_text"} and all(isinstance(v, str) for v in given.values()):
                    return {k: given[k] for k in ("filepath", "old_text", "new_text")}
                break
            start = text.find("edit_code(", start + 1)
        return None

    @staticmethod
    def _is_an_answer(text: Optional[str]) -> bool:
        """False for an empty reply and for one written as a tool's output: a
        small model that runs out of room makes up the result of a call
        instead of concluding anything."""
        text = (text or "").strip()
        if not text:
            return False
        head = text.removeprefix("```json").removeprefix("```").lstrip()[:200]
        return not (re.match(r'\{\s*"(?:tool|tool_name|tool_calls|name|function)"\s*:', head)
                    or "FILE CONTENT START" in text[:1500])

    # A fix that fails its checks goes back to the agent with the reason.
    MAX_FIX_ATTEMPTS = 3
    # No new attempt after this long: Celery ends a task at 40 minutes.
    FIX_ATTEMPTS_SECONDS = 20 * 60
    _SEND_IT = (
        "You already looked into this and concluded:\n\n{}\n\nNothing has been proposed yet. If your conclusion means the "
        "code should change, call edit_code now with that change: old_text copied exactly from the file, new_text in its "
        "place. If no change is needed, call nothing and say so in two sentences.")
    # reviewed_by on a fix the checks turned down, which nobody has to review.
    CHECKS_REVIEWER = "self-check"

    def _work_until_it_holds(self, failure: Dict[str, str], message: Optional[str] = None, *, label: str,
                             test_files: List[str] = (), progress: float = 0.9,
                             finding: Optional[Dict[str, Any]] = None, severity: Optional[str] = None,
                             **emit) -> Dict[str, Any]:
        """Have the agent fix ``failure`` and check what it stages, up to
        MAX_FIX_ATTEMPTS times. Only a fix that passes its checks, or that
        nothing here can check, is left for a person; one that fails is turned
        down with the reason, which the next attempt is told.

        Returns {"fixes", "changes", "answer", "verifications", "turned_down"}.
        """
        run_id = self._current_run_id
        out: Dict[str, Any] = {"fixes": [], "changes": [], "answer": None, "verifications": [], "turned_down": []}
        give_up_at = time.monotonic() + self.FIX_ATTEMPTS_SECONDS
        task = message or self._failure_message(failure)
        asked = False
        for attempt in range(1, self.MAX_FIX_ATTEMPTS + 1):
            before = {f.id for f in self._staged_fixes(run_id)}
            told = task
            if out["turned_down"]:
                told += ("\n\nAlready tried in this run and turned down, so propose something different, or say "
                         "why no change is needed:\n" + "\n".join(f"- {t}" for t in out["turned_down"]))
            out["answer"] = self._attempt_fix(failure, message=told)
            fixes = [f for f in self._staged_fixes(run_id) if f.id not in before]
            if not fixes and not asked and not self._cancel_requested(run_id) and self._gates_open():
                # Small models often explain the right change and stop there,
                # or lose the thread and conclude nothing.
                asked = True
                again = self._attempt_fix(failure, message=told + (
                    f"\n\n{self._SEND_IT.format(out['answer']['fix_description'])}" if out["answer"] else ""))
                out["answer"] = again or out["answer"]
                fixes = [f for f in self._staged_fixes(run_id) if f.id not in before]
            if not fixes:
                return out
            changes = self._staged_changes(fixes, failure, out["answer"])
            self._describe_fixes(fixes, failure, out["answer"], severity)
            if self._cancel_requested(run_id):
                return {**out, "fixes": fixes, "changes": changes}
            entry = self._verify_staged(fixes, changes, label, test_files, progress, finding=finding, **emit)
            out["verifications"].append(entry)
            refusal = self.why_it_fails(entry)
            if refusal is None:
                return {**out, "fixes": fixes, "changes": changes}
            out["turned_down"].append(self._turn_down(fixes, refusal))
            if time.monotonic() > give_up_at or not self._gates_open():
                break
        return out

    @staticmethod
    def _failure_message(failure: Dict[str, str]) -> str:
        return (
            f"Fix this failing test. "
            f"Test file: {failure['file']}, test: {failure['test_name']}. "
            f"Error: {failure['error']}. "
            f"Read the test first to understand what is expected, "
            f"then read the source code, then fix the bug."
        )

    @staticmethod
    def _describe_fixes(fixes: list, failure: Dict[str, str], answer: Optional[Dict[str, Any]],
                        severity: Optional[str]) -> None:
        """Say on each staged fix what it is for and what the agent did, in
        place of the instructions it was given."""
        from backend.models import db
        said = ((answer or {}).get("fix_description") or "").strip()
        # The diff shows the change; code the answer wrote out is not repeated.
        said = re.sub(r"\n{3,}", "\n\n", re.sub(r"```.*?(?:```|\Z)", "", said, flags=re.S)).strip()
        what = (failure.get("about") or f"{failure['test_name']} ({failure['file']}): {failure['error']}").strip()
        for fix in fixes:
            fix.fix_description = what[:1500] + (f"\n\nWhat this changes: {said}" if said else "")
            if severity in ("critical", "high", "medium", "low"):
                fix.severity = severity
        db.session.commit()

    @staticmethod
    def why_it_fails(verification: Optional[Dict[str, Any]]) -> Optional[str]:
        """Why a checked fix must not be applied, or None when it passed or
        could not be checked."""
        v = verification or {}
        if v.get("import_error"):
            return f"it breaks the code it is in ({v['import_error']})"
        if v.get("failed_tests"):
            shown = "; ".join(f"{f.get('test_name')}: {f.get('error')}" for f in (v.get("failures") or [])[:3])
            return f"{', '.join(v['failed_tests'])} fails with it" + (f" ({shown[:600]})" if shown else "")
        return (v.get("map") or {}).get("problem")

    def _turn_down(self, fixes: list, reason: str) -> str:
        """Close fixes their checks failed. Returns what the next attempt is told."""
        from backend.models import db
        from backend.utils.display_paths import display_text
        for fix in fixes:
            db.session.refresh(fix)
            if fix.status in ("applied", "rejected"):
                continue  # a person decided first; what is in the code stays recorded
            fix.status = "rejected"
            fix.reviewed_by = self.CHECKS_REVIEWER
            fix.review_notes = display_text(f"Turned down before review: {reason}.")
            fix.reviewed_at = datetime.now()
        db.session.commit()
        diff = "\n".join(f.proposed_diff or "" for f in fixes)[:1200]
        return f"{reason}. The change was:\n{diff}"

    def _verify_staged(self, fixes: list, changes: List[Dict[str, Any]], label: str,
                       test_files: List[str] = (), progress: float = 0.9,
                       finding: Optional[Dict[str, Any]] = None, **emit) -> Dict[str, Any]:
        """Test staged fixes in a scratch copy, and write the result on each
        pending fix and change record. Every mode's fixes go through here.
        Returns the entry for the run's ``test_results_after``."""
        self._emit_progress("verifying", f"Testing the fix for {label} in a scratch copy", progress, **emit)
        verification = self._verify_fix(list(test_files), fixes, finding)
        self._attach_verification(fixes, verification)
        summary = {k: verification.get(k) for k in
                   ("tests", "all_passed", "total_failures", "return_code", "error", "still_failing", "not_run", "map",
                    "edited_tests", "unparsed")}
        ids = [f.id for f in fixes]
        for change in changes:
            if change.get("pending_fix_id") in ids:
                change["verification"] = summary
        return {"test": label, "pending_fix_ids": ids, **verification}

    # The same limit as the self-check's own test run.
    VERIFY_TIMEOUT_SECONDS = 300
    # The tests that cover the changed files run after the failing one, inside
    # this much time and up to this many files; the note names what was left out.
    COVERING_TIMEOUT_SECONDS = 180
    MAX_COVERING_TEST_FILES = 8
    # A covering test given at least this long that does not finish is run again
    # without the fix; when it finishes then, the fix is what made it hang.
    HANG_CHECK_SECONDS = 30

    def _verify_fix(self, test_files: List[str], fixes: list,
                    finding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Check staged fixes in a scratch copy: the changed modules import, the
        failing test file(s) pass, and so do the tests that cover the changed files.

        The copy is a temporary git worktree, in the system temp dir, of the
        checkout as it is now (uncommitted changes to tracked files included);
        the fixes' exact replacements are made there and nowhere else, and the
        copy is removed afterwards. ``test_files`` are the failing tests, empty
        for a runtime error or a directed task; the covering tests come from
        the System Mapper. Each file runs on its own with an environment that
        reaches no database, task queue, Redis or ComfyUI, and GUAARDVARK_ROOT
        pointing at the copy.

        Returns all_passed (True only when a test ran and none failed), the
        test files run (none of them changed by the fix, and the map agreeing,
        for a finding), total_failures, failures and return_code (what the fix
        broke or did not repair of ``test_files``), ``still_failing`` (covering
        tests that fail with the fix and without it: nothing it broke, and
        nothing it repaired), ``not_run`` (covering tests left out), ``edited_tests``
        (tests the fix changes), ``unparsed`` (changed files nothing here can
        read the syntax of), and ``error`` saying why nothing was
        decided (no test, no git checkout, a fix that no longer matches, a timeout).
        """
        result: Dict[str, Any] = {
            "tests": [], "failed_tests": [], "still_failing": [], "not_run": [], "all_passed": False,
            "total_failures": 0, "failures": [], "return_code": None, "import_error": None, "error": None,
            "map": None, "edited_tests": [], "unparsed": [],
        }
        for fix in fixes:
            if fix.original_content is None or fix.proposed_new_content is None:
                result["error"] = f"pending fix #{fix.id} has no exact replacement to apply"
                return result

        from backend.services import self_edit
        root = Path(os.environ.get("GUAARDVARK_ROOT", ".")).resolve()
        named = self._runnable_test_files(test_files)
        scratch = Path(tempfile.mkdtemp(prefix="guaardvark-verify-"))
        tree = scratch / "checkout"
        made = False
        try:
            # HEAD when the working tree has no changes or git cannot record them.
            snapshot = self._git(root, "stash", "create")
            base = snapshot.stdout.strip() if snapshot.returncode == 0 else ""
            added = self._git(root, "worktree", "add", "--detach", str(tree), base or "HEAD")
            if added.returncode != 0:
                detail = (added.stderr or added.stdout or "").strip()[-200:]
                result["error"] = f"could not make a scratch copy: {detail}"
                return result
            made = True

            unfixed: Dict[Path, str] = {}  # the changed files as they were
            for fix in fixes:
                problem = self._apply_in_copy(fix, root, tree, unfixed)
                if problem:
                    result["error"] = problem
                    return result
            fixed = {path: path.read_text(encoding="utf-8") for path in unfixed}
            changed = [path.relative_to(tree).as_posix() for path in fixed]

            result["edited_tests"] = [c for c in changed if self._is_python_test(c)]
            result["unparsed"] = [c for c, path in zip(changed, fixed) if not self_edit._syntax(path)[0]]
            result["import_error"] = self._import_error(tree, changed, unfixed, fixed)
            if result["import_error"]:
                result.update(total_failures=1, failures=[{
                    "file": changed[0], "test_name": "import", "error": result["import_error"]}])
                return result

            for test in named:
                try:
                    run = self._run_test_file(tree, test, self.VERIFY_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    # It finished, failing, inside the same limit before the fix.
                    self._record_hang(result, test, self.VERIFY_TIMEOUT_SECONDS)
                    continue
                self._record_test_run(result, test, run, self._parse_test_failures(run.stdout + run.stderr))

            covering = [t for t in self._covering_tests(root, changed)
                        if t not in named and (tree / t).is_file()]
            result["not_run"] = covering[self.MAX_COVERING_TEST_FILES:]
            deadline = time.monotonic() + self.COVERING_TIMEOUT_SECONDS
            for test in covering[:self.MAX_COVERING_TEST_FILES]:
                left = deadline - time.monotonic()
                if left < 1 or self._cancel_requested(self._current_run_id):
                    result["not_run"].append(test)
                    continue
                try:
                    run = self._run_test_file(tree, test, left, "-m", "not integration")
                    if run.returncode == 5:
                        continue  # every test in it needs a live model
                    failures = self._parse_test_failures(run.stdout + run.stderr) + self._test_errors(run)
                    if run.returncode != 0:
                        # Was it like this before the fix?
                        self._write_files(unfixed)
                        try:
                            before = self._run_test_file(
                                tree, test, max(1.0, deadline - time.monotonic()), "-m", "not integration")
                        finally:
                            self._write_files(fixed)
                        known = {f["test_name"] for f in self._parse_test_failures(before.stdout + before.stderr)
                                 + self._test_errors(before)}
                        broke = [f for f in failures if f["test_name"] not in known]
                        if before.returncode != 0 and not broke:
                            result["tests"].append(test)
                            result["still_failing"].append(test)
                            continue
                        failures = broke
                except subprocess.TimeoutExpired:
                    if left >= self.HANG_CHECK_SECONDS and self._finishes_without(tree, test, left, unfixed, fixed):
                        self._record_hang(result, test, left)
                    else:
                        result["not_run"].append(test)
                    continue
                self._record_test_run(result, test, run, failures)

            if not result["tests"]:
                result["error"] = (f"no test that can run here covers {', '.join(changed)}"
                                   if not result["not_run"] else
                                   "the tests that cover it did not finish in time")
            if finding and not result["failed_tests"]:
                result["map"] = self._map_check(root, tree, finding, changed)
            result["all_passed"] = (bool(result["tests"]) and not result["failed_tests"]
                                    and not result["still_failing"] and not result["edited_tests"]
                                    and (not finding or (result["map"] or {}).get("resolved") is True
                                         and not result["map"].get("problem")))
        except subprocess.TimeoutExpired as e:
            result["error"] = f"timed out after {e.timeout:g} s"
        except Exception as e:
            logger.error(f"Verification run failed: {e}")
            result["error"] = f"{type(e).__name__}: {e}"
        finally:
            self._remove_scratch_copy(root, tree, scratch, made)
        return result

    @staticmethod
    def _map_check(root: Path, tree: Path, finding: Dict[str, Any], changed: List[str]) -> Dict[str, Any]:
        """Map the scratch copy and ask of a System Map finding's fix: is the
        finding gone, did an address something calls go with it, and did it
        bring a new finding? {"problem": str or None, "resolved": bool or None}."""
        try:
            from backend.services.system_mapper import core, query, store
            from backend.services.system_mapper.reachability import rule_key, still_turned_away

            before, _age = store.read_snapshot(root)
            index = store.load_index(root, before) if before else None
            if index is None:
                before = store.build(root)
                index = store.load_index(root, before)
            smap = core.codebase_map(tree, with_index=True)
            after = smap.to_dict()
            found = {f["id"]: f for f in after.get("findings") or []}

            def rules(payload, only=None):
                return {(rule_key(r["path"]), m): r for r in (payload.get("reachability") or {}).get("routes") or []
                        if only is None or r["file"] in only for m in r["methods"]}
            served = rules(after)
            for (_rule, method), route in rules(before or {}, set(changed)).items():
                if route.get("clients") and (_rule, method) not in served:
                    users = "; ".join(f"{k}: {v[0]}" for k, v in route["clients"].items() if v)
                    return {"resolved": None, "problem": (
                        f"it removes {method} {route['path']} ({route['function']}), which is in use ({users[:300]})")}
            lost = query.removed_in_use(query.View(root, before, index), query.View(tree, after, smap.index or {}), changed)
            if lost:
                name, users = lost[0]
                return {"resolved": None, "problem": f"it removes {name}, which is in use ({', '.join(users[:3])})"}
            if finding.get("id") in found:
                left = still_turned_away(tree, found[finding["id"]])
                return {"resolved": False, "problem": "the System Map still reports the finding with the change made" + (
                    f": an address is still turned away at {', '.join(left[:4])}, where the second handler "
                    "would have been asked" if left else "")}
            known = {f.get("id") for f in (before or {}).get("findings") or []}
            new = [f for f in found.values() if before and f["id"] not in known
                   and f.get("severity") in ("high", "medium") and set(f.get("paths") or []) & set(changed)]
            if new:
                return {"resolved": True, "problem": f"it causes a new System Map finding: {new[0]['summary'][:300]}"}
            return {"resolved": True, "problem": None}
        except Exception as e:  # noqa: BLE001 - the tests' verdict still stands without the map's
            logger.warning(f"System map check of a fix did not finish: {e}")
            return {"resolved": None, "problem": None, "error": f"{type(e).__name__}: {e}"}

    @staticmethod
    def _run_test_file(tree: Path, test: str, timeout: float, *options: str) -> subprocess.CompletedProcess:
        # PYTHONPATH: an inherited one names the live checkout, whose code would
        # be tested in place of the fixed copy.
        run = subprocess.run(
            ["python3", "-m", "pytest", test, *options, "-v", "--tb=short", "--no-header"],
            capture_output=True, text=True, timeout=timeout, cwd=str(tree),
            env=_test_env(GUAARDVARK_ROOT=str(tree), PYTHONPATH=str(tree)),
        )
        if run.returncode != 0 and not run.stdout.strip() and "No module named pytest" in run.stderr:
            raise RuntimeError("pytest is not installed in this Python")
        return run

    @staticmethod
    def _test_errors(run) -> List[Dict[str, str]]:
        """Tests and test files that could not run at all (a fixture or an
        import failed), which pytest lists as ERROR and not as FAILED."""
        return [{"file": m.group(1), "test_name": m.group(2) or "loading the file",
                 "error": (m.group(3) or "could not run").strip()}
                for m in re.finditer(r"^ERROR (\S+?\.py)(?:::(\S+))?(?: - (.*))?$", run.stdout + run.stderr, re.MULTILINE)]

    def _finishes_without(self, tree: Path, test: str, seconds: float, unfixed: Dict[Path, str],
                          fixed: Dict[Path, str]) -> bool:
        """Whether ``test`` ends, passing or not, in that time without the fix."""
        self._write_files(unfixed)
        try:
            self._run_test_file(tree, test, seconds, "-m", "not integration")
            return True
        except subprocess.TimeoutExpired:
            return False
        finally:
            self._write_files(fixed)

    @staticmethod
    def _record_hang(result: Dict[str, Any], test: str, seconds: float) -> None:
        result["tests"].append(test)
        result["failed_tests"].append(test)
        result["failures"].append({"file": test, "test_name": Path(test).stem,
                                   "error": f"did not finish in {seconds:.0f} s"})
        result["total_failures"] = len(result["failures"])

    @staticmethod
    def _record_test_run(result: Dict[str, Any], test: str, run, failures: List[Dict[str, str]]) -> None:
        result["tests"].append(test)
        # The first failing exit code, else 0.
        result["return_code"] = result["return_code"] or run.returncode
        if run.returncode != 0 or failures:
            result["failed_tests"].append(test)
            result["failures"].extend(failures)
            result["total_failures"] = len(result["failures"])

    @staticmethod
    def _write_files(files: Dict[Path, str]) -> None:
        # Python reuses compiled code whose source has the same size and the
        # same modification second, so each version gets a second of its own.
        for path, text in files.items():
            stamp = max(time.time(), path.stat().st_mtime + 2) if path.exists() else time.time()
            path.write_text(text, encoding="utf-8")
            os.utime(path, (stamp, stamp))

    def _import_error(self, tree: Path, changed: List[str], unfixed: Dict[Path, str],
                      fixed: Dict[Path, str]) -> Optional[str]:
        """Why the changed files no longer parse or import with the fix, or
        None. A module that did not import before the fix either is no reason."""
        from backend.services import self_edit
        for path in fixed:
            _checked, problem = self_edit._syntax(path)
            if problem:
                return f"{path.relative_to(tree).as_posix()}: {problem}"
        modules = [m for m in map(self_edit._module_of, changed) if m]
        problem = self_edit._import_check(modules, tree)
        if problem is None:
            return None
        self._write_files(unfixed)
        try:
            return problem if self_edit._import_check(modules, tree) is None else None
        finally:
            self._write_files(fixed)

    @staticmethod
    def _is_python_test(name: str) -> bool:
        return Path(name).name.startswith("test_") and name.endswith(".py")

    @staticmethod
    def _covering_tests(root: Path, changed: List[str]) -> List[str]:
        """Python test files that cover ``changed``, as the System Mapper's
        ``impact`` lists them, and any changed file that is itself a test."""
        is_python_test = SelfImprovementService._is_python_test
        tests = [c for c in changed if is_python_test(c)]
        try:
            from backend.services.system_mapper import query, store
            snapshot, _age = store.read_snapshot(root)
            index = store.load_index(root, snapshot) if snapshot else None
            if index is None:
                snapshot = store.build(root)
                index = store.load_index(root, snapshot)
            tests += query.covering_tests(query.view_for(root, snapshot, index), changed)
        except Exception as e:  # noqa: BLE001 - verification goes on with the tests it has
            logger.warning(f"System map unavailable for choosing tests: {e}")
        return [t for t in dict.fromkeys(tests) if is_python_test(t)]

    @staticmethod
    def _runnable_test_files(test_files: List[str]) -> List[str]:
        """Relative .py paths that stay inside the checkout, each once."""
        runnable: List[str] = []
        for name in test_files or []:
            name = (name or "").strip()
            path = Path(name)
            if (not name.endswith(".py") or path.is_absolute() or ".." in path.parts
                    or name in runnable):
                continue
            runnable.append(name)
        return runnable

    @staticmethod
    def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=120)

    @staticmethod
    def _apply_in_copy(fix, root: Path, tree: Path, unfixed: Dict[Path, str]) -> Optional[str]:
        """Make one staged replacement in the scratch copy; the reason when it
        cannot be made. ``unfixed`` collects each changed file's first text."""
        old, new = fix.original_content, fix.proposed_new_content
        path = Path(fix.file_path)
        if not path.is_absolute():
            path = root / path
        try:
            relative = path.resolve().relative_to(root)
        except ValueError:
            return f"pending fix #{fix.id} is outside the checkout"
        target = tree / relative
        if (target.is_symlink() or not target.is_file()
                or not target.resolve().is_relative_to(tree.resolve())):
            return f"{relative.as_posix()} is not a tracked file in the scratch copy"
        text = target.read_text(encoding="utf-8")
        if text.count(old) != 1:
            return f"pending fix #{fix.id} no longer matches {relative.as_posix()}"
        unfixed.setdefault(target, text)
        target.write_text(text.replace(old, new, 1), encoding="utf-8")
        return None

    def _remove_scratch_copy(self, root: Path, tree: Path, scratch: Path, made: bool) -> None:
        """Remove the scratch worktree and its temp dir; never raises."""
        try:
            if made and self._git(root, "worktree", "remove", "--force", str(tree)).returncode != 0:
                shutil.rmtree(tree, ignore_errors=True)
                self._git(root, "worktree", "prune")
        except Exception as e:
            logger.warning(f"Could not remove the scratch copy {tree}: {e}")
        shutil.rmtree(scratch, ignore_errors=True)

    @classmethod
    def _verification_note(cls, verification: Dict[str, Any]) -> str:
        """What testing the fix showed, for the pending fix."""
        checked = verification.get("map") or {}
        if checked.get("problem"):
            return f"Scratch-copy check: {checked['problem']}."
        note = cls._test_note(verification)
        if verification.get("edited_tests"):
            note += (f" It changes the test itself ({', '.join(verification['edited_tests'])}), so that test "
                     "passing does not show the problem is solved.")
        if verification.get("unparsed"):
            note += f" The syntax of {', '.join(verification['unparsed'])} could not be checked on this machine."
        if checked.get("error"):
            return f"{note} The System Map could not check it ({checked['error'][:200]})."
        return f"{note} The System Map no longer reports the finding with it." if checked.get("resolved") else note

    @staticmethod
    def _test_note(verification: Dict[str, Any]) -> str:
        from backend.utils.display_paths import display_text
        if verification.get("import_error"):
            return ("Scratch-copy test run: the change breaks the code it is in "
                    f"({display_text(verification['import_error'])}).")
        if verification.get("error"):
            return f"Scratch-copy test run: not run ({display_text(verification['error'])})."
        left_out = verification.get("not_run") or []
        also = ""
        if left_out:
            more = f" and {len(left_out) - 3} more" if len(left_out) > 3 else ""
            also = f" Not run: {', '.join(left_out[:3])}{more}."
        still = verification.get("still_failing") or []
        if still:
            also = (f" {', '.join(still)} {'fails' if len(still) == 1 else 'fail'} "
                    f"with this fix and without it.{also}")
        if verification.get("all_passed"):
            return (f"Scratch-copy test run: {', '.join(verification['tests'])} "
                    f"passed with this fix applied.{also}")
        if still and not verification.get("failed_tests"):
            passed = [t for t in verification["tests"] if t not in still]
            return ("Scratch-copy test run:"
                    + (f" {', '.join(passed)} passed with this fix applied." if passed else "") + also)
        failed = verification.get("failed_tests") or verification.get("tests") or ["the failing test"]
        tests, fails = ", ".join(failed), "fails" if len(failed) == 1 else "fail"
        failures = verification.get("failures") or []
        if failures:
            names = ", ".join(f["test_name"] for f in failures[:5])
            if len(failures) > 5:
                names += f" and {len(failures) - 5} more"
            return f"Scratch-copy test run: {tests} {fails} with this fix applied ({names}).{also}"
        return (f"Scratch-copy test run: {tests} did not pass with this fix applied "
                f"(pytest exit code {verification.get('return_code')}).{also}")

    def _attach_verification(self, fixes: list, verification: Dict[str, Any]) -> None:
        """Add the verification line to each fix's description.

        The description is what the Fixes dialog shows every reviewer, and
        approving a fix replaces its review notes.
        """
        from backend.models import db
        note = self._verification_note(verification)
        for fix in fixes:
            fix.fix_description = f"{fix.fix_description}\n\n{note}" if fix.fix_description else note
        db.session.commit()

    def _broadcast_learnings(self, changes: List[Dict], run_record):
        """Create InterconnectorLearning records and broadcast to family.

        Only staged fixes (records carrying a pending_fix_id) are learnings; an
        agent's answer without one is not sent to other machines.
        """
        staged = [c for c in changes if c.get("pending_fix_id")]
        if not staged:
            return
        try:
            from backend.models import db, InterconnectorLearning
            for change in staged:
                learning = InterconnectorLearning(
                    source_node_id=local_node_id(),
                    learning_type="bug_fix",
                    description=change.get("fix_description", ""),
                    code_diff=json.dumps(change),
                    confidence=0.7,
                    model_used=os.environ.get("GUAARDVARK_ACTIVE_MODEL", "unknown"),
                    uncle_reviewed=run_record.uncle_reviewed,
                )
                db.session.add(learning)
            db.session.commit()
        except Exception as e:
            logger.error(f"Failed to broadcast learnings: {e}", exc_info=True)

    def track_error(self, file: str, line: int, error_type: str, traceback_str: str):
        """Mode 2: Track errors for reactive self-healing."""
        from backend.config import SELF_HEALING_ERROR_THRESHOLD, SELF_HEALING_WINDOW_MINUTES

        fp = self._error_fingerprint(file, line, error_type)
        now = datetime.now()
        cutoff = now - timedelta(minutes=SELF_HEALING_WINDOW_MINUTES)

        self._error_tracker[fp] = [t for t in self._error_tracker[fp] if t > cutoff]
        self._error_tracker[fp].append(now)

        if len(self._error_tracker[fp]) >= SELF_HEALING_ERROR_THRESHOLD:
            logger.info(f"Error threshold reached for {file}:{line} ({error_type}), triggering self-healing")
            self._error_tracker[fp] = []
            try:
                from flask import current_app
                app = current_app._get_current_object()
            except RuntimeError:
                app = None

            def _heal_in_app():
                # The thread starts without the request's app context, and
                # every check heal() makes reads the database.
                if app is None:
                    self.heal(file, line, error_type, traceback_str)
                    return
                with app.app_context():
                    self.heal(file, line, error_type, traceback_str)

            threading.Thread(target=_heal_in_app, daemon=True).start()

    def heal(self, file: str, line: int, error_type: str, traceback_str: str):
        """Reactive fix for repeated errors."""
        if not self._is_safe_to_run():
            return

        self._running = True
        run_id = None
        error = None
        try:
            from backend.models import db, SelfImprovementRun
            run_record = SelfImprovementRun(
                trigger="reactive",
                status="running",
                node_id=local_node_id(),
            )
            db.session.add(run_record)
            db.session.commit()
            run_id = run_record.id
            # _attempt_fix hands these to edit_code, which stages PendingFix rows under
            # the run; "reactive" marks it unattended, like a scheduled run.
            self._current_run_id = run_id
            self._current_trigger = "reactive"

            failure = {
                "file": file,
                "test_name": f"runtime_error_line_{line}",
                "error": f"{error_type} at {file}:{line}\n{traceback_str[:500]}",
            }
            # Same rule as a directed run: success means a fix was staged. The
            # error came from a live request, not a test: the tests that cover
            # the changed files are what there is to run.
            worked = self._work_until_it_holds(failure, label=f"{error_type} in {Path(file).name}")
            answer, changes = worked["answer"], worked["changes"]
            if worked["verifications"]:
                run_record.test_results_after = json.dumps(worked["verifications"])
            if self._cancel_requested(run_record.id):
                run_record.status = self.CANCELLED
            elif changes:
                run_record.status = "success"
            else:
                run_record.status = "failed"
                run_record.error_message = self._why_nothing_staged(worked)
            run_record.changes_made = json.dumps(changes)
            db.session.commit()

        except Exception as e:
            error = e
            logger.error(f"Self-healing failed: {e}", exc_info=True)
        finally:
            if run_id is not None:
                self._fail_if_still_running(run_id, error)
            self._running = False
            self._current_run_id = None
            self._current_trigger = None

    def _fail_if_still_running(self, run_id: int, error: Optional[BaseException],
                               duration_seconds: Optional[float] = None) -> None:
        """Close a run row its runner left 'running' as failed, with the error.

        Otherwise /scans, /runs and the scan progress view report the run as
        live forever. A row already closed (success, failed, cancelled) is
        left as it is.
        """
        from backend.models import db, SelfImprovementRun
        try:
            # The error may have left the session mid-transaction.
            db.session.rollback()
            run = db.session.get(SelfImprovementRun, run_id)
            if run is None or run.status != "running":
                return
            run.status = "failed"
            run.error_message = (
                f"{type(error).__name__}: {error}" if error is not None
                else "Stopped before it finished"
            )
            if duration_seconds is not None:
                run.duration_seconds = duration_seconds
            db.session.commit()
        except Exception as e:
            logger.error(f"Could not close self-improvement run {run_id}: {e}")
            try:
                db.session.rollback()
            except Exception:
                pass

    def recover_stale_runs(self, probe_workers: bool = True) -> int:
        """Close runs left ``running`` by a worker that died or was restarted.

        _fail_if_still_running only sees a runner that returns; a killed
        process leaves its row ``running`` for good, and /status, /runs and
        the jobs list report a live scan forever. Same shape as
        ResearchRunService._recover_stale_runs: a run this process owns is
        left alone; when celery inspect reports no self-improvement task
        anywhere, every other running row is dead; when a task is live (it
        cannot say which row it owns) or inspect is unavailable, only rows
        older than STALE_RUN_AFTER are closed. ``probe_workers=False`` skips
        inspect, for the polled status routes. Returns the rows closed.
        """
        from backend.models import db, SelfImprovementRun
        try:
            q = db.session.query(SelfImprovementRun).filter(SelfImprovementRun.status == "running")
            if self._current_run_id is not None:
                q = q.filter(SelfImprovementRun.id != self._current_run_id)
            rows = q.all()
            if not rows:
                return 0
            live = self._celery_has_live_run() if probe_workers else None
            # Rows carry the model's naive local timestamp, so the cutoff does too.
            cutoff = datetime.now() - STALE_RUN_AFTER
            n = 0
            for run in rows:
                if live is not False and not (run.timestamp and run.timestamp < cutoff):
                    continue
                run.status = "failed"
                run.error_message = STALE_RUN_REASON
                n += 1
            if n:
                db.session.commit()
                logger.warning("Closed %d stale self-improvement run(s) as failed", n)
            return n
        except Exception as e:
            logger.error(f"Could not recover stale self-improvement runs: {e}")
            try:
                db.session.rollback()
            except Exception:
                pass
            return 0

    @staticmethod
    def _celery_has_live_run():
        """True if a worker reports a self_improvement task active.

        False if inspect succeeded and none are active. None if inspect
        failed (do not clobber a maybe-live run).
        """
        try:
            from backend.celery_app import celery
            insp = celery.control.inspect(timeout=1.0)
            if insp is None:
                return None
            active = insp.active()
            if active is None:
                return None
            for _worker, tasks in (active or {}).items():
                for t in tasks or []:
                    if (t.get("name") or "").startswith("self_improvement."):
                        return True
            return False
        except Exception:
            return None

    def submit_directed_task(
        self, description: str, target_files: List[str] = None, priority: str = "medium",
        proposal: Optional[Dict[str, Any]] = None, finding: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Mode 3: User/Claude-submitted improvement task.

        ``finding`` is the System Map finding the task came from: the agent
        gets the map's brief on it, the fix must make the map stop reporting
        it, and how the run ended is kept beside the finding.

        ``proposal`` is an exact old/new text change already derived from the
        task's evidence (see system_mapper.actions.mechanical_proposal). It is
        staged as-is, behind the same human gate, and the agent is not asked to
        rediscover it: on 2026-09-05 two directed runs on a one-line wiring fix
        ended with the local model calling a tool that does not exist."""
        if not self._is_safe_to_run():
            return {"success": False, "reason": "Self-improvement cannot run"}

        self._running = True
        run_id = None
        error = None
        try:
            from backend.models import db, SelfImprovementRun
            run_record = SelfImprovementRun(
                trigger="directed",
                status="running",
                node_id=local_node_id(),
            )
            db.session.add(run_record)
            db.session.commit()
            run_id = run_record.id

            self._current_run_id = run_id
            severity = (finding or {}).get("severity") or priority
            turned_down: List[str] = []
            verification = None
            if proposal:
                change = self._stage_proposal(proposal, run_record.id)
            else:
                brief = self._finding_brief(finding)
                failure = {
                    "file": ", ".join(target_files) if target_files else "unknown",
                    "test_name": "directed_improvement",
                    "error": description,
                    "about": (f"System Map finding {finding['id']} ({finding.get('kind')}): {finding.get('summary')}"
                              if finding else description),
                    "places": self._finding_places(finding),
                }
                worked = self._work_until_it_holds(
                    failure, self._directed_message(description, target_files, brief),
                    label="the directed task", finding=finding, severity=severity)
                change, turned_down = worked["answer"], worked["turned_down"]
                if worked["verifications"]:
                    verification = worked["verifications"][-1]
                    run_record.test_results_after = json.dumps(worked["verifications"])

            # A directed run succeeded only if something was actually staged.
            # The agent's closing prose is not a change: on 2026-08-29 two runs
            # burned 15 iterations on execute_python, answered with a directory
            # listing, and were recorded as "success" with nothing in the queue.
            from backend.models import PendingFix
            staged = [f for f in PendingFix.query.filter_by(run_id=run_record.id).order_by(PendingFix.id)
                      if f.reviewed_by != self.CHECKS_REVIEWER]
            changes = [{"file": f.file_path, "pending_fix_id": f.id,
                        "fix_description": (f.fix_description or "")[:500]} for f in staged]
            if proposal and staged and not self._cancel_requested(run_record.id):
                verification = self._verify_staged(staged, changes, "the directed task", finding=finding)
                run_record.test_results_after = json.dumps([verification])
            elif verification:
                checked = {c["pending_fix_id"]: c.get("verification") for c in worked["changes"]}
                for c in changes:
                    c["verification"] = checked.get(c["pending_fix_id"])
            if self._cancel_requested(run_record.id):
                run_record.status = self.CANCELLED
                run_record.changes_made = "[]"
                db.session.commit()
                return {"success": False, "cancelled": True, "run_id": run_record.id,
                        "change": change, "pending_fix_ids": [f.id for f in staged]}
            if staged:
                run_record.status = "success"
                run_record.changes_made = json.dumps(changes)
            else:
                run_record.status = "failed" if turned_down else "no_change"
                run_record.changes_made = "[]"
                run_record.error_message = self._why_nothing_staged({"answer": change, "turned_down": turned_down})
            db.session.commit()
            self._keep_outcome(finding, run_record, staged, change, turned_down)

            result = {"success": bool(staged), "change": change, "run_id": run_record.id,
                      "pending_fix_ids": [f.id for f in staged]}
            if verification and staged:
                result["verified"] = verification["all_passed"]
                result["verification"] = self._verification_note(verification)
            if not staged:
                # The caller is a person or a model deciding what to do next:
                # a bare failure reads as a broken tool and gets retried.
                said = ((change or {}).get("fix_description") or "").strip()
                result["reason"] = run_record.error_message if turned_down else (
                    f"Run #{run_record.id} finished without proposing a change, so nothing was "
                    "added to the pending fixes. "
                    + (f"What it concluded: {said}" if said else
                       "The code agent gave no answer; the task may need a narrower description "
                       "that names the file and what is wrong in it.")
                    + " Sending the same task again will end the same way.")
            return result
        except Exception as e:
            error = e
            logger.error(f"Directed improvement failed: {e}", exc_info=True)
            return {"success": False, "reason": str(e)}
        finally:
            if run_id is not None:
                self._fail_if_still_running(run_id, error)
            self._running = False
            self._current_run_id = None

    @staticmethod
    def _why_nothing_staged(worked: Dict[str, Any]) -> str:
        """Why a run ended with no fix for a person to review."""
        said = ((worked.get("answer") or {}).get("fix_description") or "").strip()
        tried = worked.get("turned_down") or []
        if not tried:
            return said or "agent produced no answer"
        reasons = "; ".join(t.split(". The change was:", 1)[0] for t in tried)
        return f"{len(tried)} fix(es) proposed, each turned down by its checks: {reasons}"

    @staticmethod
    def _root() -> Path:
        return Path(os.environ.get("GUAARDVARK_ROOT", ".")).resolve()

    @staticmethod
    def _finding_places(finding: Optional[Dict[str, Any]]) -> list:
        from backend.services.system_mapper.actions import places
        return places(finding) if finding else []

    def _finding_brief(self, finding: Optional[Dict[str, Any]]) -> str:
        if not finding:
            return ""
        try:
            from backend.services.system_mapper.actions import brief
            return brief(finding, self._root())
        except Exception as e:  # noqa: BLE001 - the agent can still read the files itself
            logger.warning(f"No System Map brief for finding {finding.get('id')}: {e}")
            return ""

    def _keep_outcome(self, finding, run_record, staged, answer, turned_down) -> None:
        """Tell the System Map how the run on its finding ended. A run the
        agent never answered decided nothing, so it is left to be tried again."""
        if not finding:
            return
        try:
            from backend.services.system_mapper import actions
            if not (staged or answer or turned_down):
                actions.clear_dispatch(self._root(), finding)
                return
            outcome = actions.STAGED if staged else actions.NOT_SOLVED if turned_down else actions.NO_CHANGE
            reason = (answer or {}).get("fix_description") if staged or not turned_down else run_record.error_message
            actions.record_outcome(self._root(), finding, outcome, reason or "", run_record.id)
        except Exception as e:  # noqa: BLE001 - the run itself is already recorded
            logger.warning(f"Could not keep the outcome of finding {finding.get('id')}: {e}")

    def work_on_finding(self, finding: Dict[str, Any], priority: str = "medium") -> Dict[str, Any]:
        """Run on one System Map finding now, in this process."""
        from backend.services.system_mapper.actions import dispatch_finding
        return dispatch_finding(finding, priority=priority, root=self._root())

    def work_on_next_finding(self) -> Dict[str, Any]:
        """After a clean self-check, take the worst System Map finding nobody
        has looked into yet, when the person switched that on."""
        if not map_findings_enabled():
            return {"skipped": True, "reason": "working through System Map findings is off"}
        from backend.services.system_mapper import actions, store
        root = self._root()
        snapshot, _age = store.read_snapshot(root)
        if not store.is_current(snapshot, store.current_key(root)):
            snapshot = store.build(root)
        waiting = actions.waiting_findings(snapshot, root, severities=("high", "medium"))
        if not waiting:
            return {"skipped": True, "reason": "no System Map finding is waiting"}
        return {"finding_id": waiting[0]["id"], **self.work_on_finding(waiting[0])}

    def _stage_proposal(self, proposal: Dict[str, Any], run_id: int) -> Optional[Dict[str, Any]]:
        """Stage a mechanical proposal through the guarded path (path, lock,
        protected-file and exact-match checks apply). Returns the change record,
        or a description of why staging was refused."""
        from backend.services.guarded_code_service import GuardedCodeError, stage_pending_fix
        try:
            fix_id = stage_pending_fix(
                proposal["path"], proposal["old_text"], proposal["new_text"],
                proposal.get("description") or "mechanical proposal",
                severity=proposal.get("severity") or "medium", run_id=run_id,
            )
        except GuardedCodeError as exc:
            logger.warning("mechanical proposal refused: %s", exc)
            return {"file": proposal.get("path"), "fix_description": f"not staged: {exc}"}
        return {"file": proposal.get("path"), "pending_fix_id": fix_id,
                "fix_description": (proposal.get("description") or "")[:500]}

    @staticmethod
    def _directed_message(description: str, target_files: List[str] = None, brief: str = "") -> str:
        """Prompt for a dispatched finding — a change proposal, not a test repair."""
        files = ", ".join(target_files) if target_files else "(find them with search_code)"
        return (
            f"Directed improvement task. This is not a failing test.\n\n{description}\n\n"
            + (f"What the System Map and the history know about it:\n\n{brief}\n\n" if brief else "")
            + f"Target file(s): {files}.\n"
            "Steps: read what you still need with read_code; decide the smallest correct "
            "change; propose it with edit_code (in this context edit_code stages a "
            "proposal for human review — it does not write to disk). "
            "Do not use execute_python. If no change is warranted, say why and stop."
        )


    def optimize_servo(self) -> Dict[str, Any]:
        """Mode 2: Analyze servo knowledge archive and propose reflex updates.

        Reads Tier 2 (archives), discovers patterns, proposes changes
        to Tier 1 (reflexes) in servo_knowledge_store.py.

        The loop:
          1. Read archive stats (success rate, avg error, per-model data)
          2. Check if current reflexes match observed behavior
          3. If a better scale factor is found, propose a code change
          4. Uncle Claude reviews the change
          5. If approved, stage as pending fix
        """
        if not self._is_safe_to_run():
            return {"success": False, "reason": "Self-improvement cannot run"}

        self._running = True
        try:
            from backend.services.servo_knowledge_store import get_servo_archive, get_vision_config

            archive = get_servo_archive()
            stats = archive.get_stats()

            result = {
                "archive_stats": stats,
                "recommendations": [],
                "changes_proposed": 0,
            }

            if stats["total"] < 10:
                result["reason"] = f"Not enough data yet ({stats['total']} interactions, need 10+)"
                return result

            # Check each model's calibration
            for model_name, model_stats in stats.get("by_model", {}).items():
                if model_stats["total"] < 5:
                    continue

                suggested = archive.suggest_scale_factor(model_name)
                if not suggested:
                    continue

                # Get current config for this model — the actual source of truth
                model_config = get_vision_config(model_name)
                current_sx = model_config.get("scale_x", 1.0)
                current_sy = model_config.get("scale_y", 1.0)
                new_sx = suggested["scale_x"]
                new_sy = suggested["scale_y"]

                # Only propose change if difference is significant (>2%)
                drift_x = abs(new_sx - current_sx) / current_sx
                drift_y = abs(new_sy - current_sy) / current_sy

                if drift_x > 0.02 or drift_y > 0.02:
                    recommendation = {
                        "type": "scale_factor_update",
                        "model": model_name,
                        "current": {"x": current_sx, "y": current_sy},
                        "suggested": {"x": new_sx, "y": new_sy},
                        "drift_percent": {"x": round(drift_x * 100, 1), "y": round(drift_y * 100, 1)},
                        "sample_count": suggested["sample_count"],
                        "model_success_rate": model_stats["success_rate"],
                        "model_avg_error": model_stats["avg_error_px"],
                    }
                    result["recommendations"].append(recommendation)

                    # Propose the code change
                    self._propose_reflex_update(recommendation)
                    result["changes_proposed"] += 1
                else:
                    result["recommendations"].append({
                        "type": "calibration_ok",
                        "model": model_name,
                        "message": f"Scale factors within 2% of optimal (drift: x={drift_x*100:.1f}%, y={drift_y*100:.1f}%)",
                        "success_rate": model_stats["success_rate"],
                    })

            # Analyze correction directions for systematic bias
            # If the model consistently needs corrections in the same direction,
            # that reveals a spatial estimation bias we can compensate for
            bias = self._analyze_correction_bias(archive)
            if bias:
                result["correction_bias"] = bias

            logger.info(f"Servo optimization: {stats['total']} interactions, "
                        f"{stats['success_rate']}% success, "
                        f"{result['changes_proposed']} changes proposed")

            return {"success": True, **result}

        except Exception as e:
            logger.error(f"Servo optimization failed: {e}", exc_info=True)
            return {"success": False, "reason": str(e)}
        finally:
            self._running = False

    @staticmethod
    def _analyze_correction_bias(archive) -> Optional[Dict[str, Any]]:
        """Mine correction logs for systematic directional bias.

        If the model consistently needs nudging in the same direction,
        that's a learnable offset the self-improvement engine can fix.
        No ground truth needed — just "which way did we have to correct?"
        """
        if not archive._archive_path.exists():
            return None

        direction_counts = {}
        total_corrections = 0

        with open(archive._archive_path) as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                    for corr in entry.get("correction_log", []):
                        d = corr.get("direction", "")
                        if d:
                            direction_counts[d] = direction_counts.get(d, 0) + 1
                            total_corrections += 1
                except (json.JSONDecodeError, KeyError):
                    continue

        if total_corrections < 10:
            return None

        # Find dominant correction direction
        sorted_dirs = sorted(direction_counts.items(), key=lambda x: -x[1])
        top_dir, top_count = sorted_dirs[0]
        top_pct = round(top_count / total_corrections * 100, 1)

        return {
            "total_corrections": total_corrections,
            "dominant_direction": top_dir,
            "dominant_pct": top_pct,
            "all_directions": {k: round(v / total_corrections * 100, 1) for k, v in sorted_dirs},
            "interpretation": (
                f"Model needs '{top_dir}' correction {top_pct}% of the time — "
                f"consider adding a {top_dir} offset to raw coordinates"
                if top_pct > 40 else
                "No strong directional bias detected"
            ),
        }

    def _propose_reflex_update(self, recommendation: Dict[str, Any]):
        """Propose a scale factor update for Uncle Claude review.

        Targets the MODEL_VISION_CONFIGS dict in servo_knowledge_store.py —
        that's where per-model scale factors actually live. Previous version
        targeted non-existent REFLEXES keys (coordinate_scale_x/y) which was
        like mailing a letter to a house that doesn't exist.
        """
        try:
            from backend.services.claude_advisor_service import get_claude_advisor

            file_path = "backend/services/servo_knowledge_store.py"
            root = os.environ.get("GUAARDVARK_ROOT", ".")
            full_path = os.path.join(root, file_path)

            with open(full_path) as f:
                current_content = f.read()

            sx = recommendation["suggested"]["x"]
            sy = recommendation["suggested"]["y"]
            model = recommendation["model"]
            samples = recommendation["sample_count"]
            old_sx = recommendation["current"]["x"]
            old_sy = recommendation["current"]["y"]

            reasoning = (
                f"Servo archive analysis ({samples} interactions with {model}) "
                f"suggests scale factors should be x={sx}, y={sy} "
                f"(currently x={old_sx}, y={old_sy}). "
                f"Success rate: {recommendation['model_success_rate']}%. "
                f"Avg error: {recommendation['model_avg_error']}px."
            )

            # Build a proposed diff targeting the model's entry in MODEL_VISION_CONFIGS
            # We search for the model key and its scale_x/scale_y lines
            proposed_diff = (
                f'--- a/{file_path}\n+++ b/{file_path}\n'
                f'@@ MODEL_VISION_CONFIGS["{model}"] @@\n'
                f'-        "scale_x": {old_sx},\n'
                f'+        "scale_x": {sx},\n'
                f'-        "scale_y": {old_sy},\n'
                f'+        "scale_y": {sy},\n'
            )

            # Uncle Claude reviews it only when scheduled sends are on: this runs
            # from beat, and the review uploads source to Anthropic.
            from backend.services.claude_advisor_service import scheduled_sends_allowed
            advisor = get_claude_advisor()
            reviewed = scheduled_sends_allowed()
            if reviewed:
                review = advisor.review_change(
                    file_path=file_path,
                    current_content=current_content[:2000],
                    proposed_diff=proposed_diff,
                    reasoning=reasoning,
                )
            else:
                review = {"approved": None, "directive": None,
                          "reason": "not sent: scheduled sends to Uncle Claude are off"}

            logger.info(f"Scale factor review: approved={review.get('approved')} "
                        f"directive={review.get('directive')}")

            # Only a review that returned approved True or False happened;
            # anything else is recorded as not reviewed, never as approved.
            approved = review.get("approved")
            reason = review.get("reason") or ""
            if approved is True:
                reviewed_by, review_notes = "uncle_claude", reason or None
            elif approved is False:
                reviewed_by, review_notes = "uncle_claude", f"rejected: {reason or 'no reason given'}"
            else:
                reviewed_by, review_notes = None, f"not reviewed: {reason or 'no verdict returned'}"

            # Stage as pending fix regardless of review outcome —
            # human can always approve/reject from the Settings UI
            try:
                from backend.models import db, PendingFix
                if not getattr(self, '_current_run_id', None):
                    logger.info("PendingFix created without run_id (ad-hoc from _attempt_fix; per team audit)")

                fix = PendingFix(
                    file_path=file_path,
                    proposed_diff=proposed_diff,
                    severity="low",
                    status="proposed",
                    reviewed_by=reviewed_by,
                    review_notes=review_notes,
                )
                db.session.add(fix)
                db.session.commit()
                logger.info(f"Scale factor update staged as pending fix #{fix.id}")
            except Exception as e:
                logger.warning(f"Could not stage pending fix: {e}")

        except Exception as e:
            logger.error(f"Failed to propose scale factor update: {e}", exc_info=True)


    # ── Distillation: extract learned strategies from successful tasks ──
    # This + lesson_reconciler is the foundation for SkillOpt-style automatic skill (recipe/knowledge) optimization
    # without touching model weights. Trajectories from ACS/screen runs or general tool calls feed propose-edit-validate
    # on external artifacts (recipes.json as structured skills, self_knowledge as heuristics/tool policies).
    # Future: add mini-batch optimizer pass on recent Facts/memory trajectories, propose specific recipe edits
    # (e.g. "add wait_until_visible after hotkey", "new recipe for pattern", "shorten target to <=6 words"),
    # validate with success_proof/verification scorer + edit budget, use negative memory for rejections, epoch meta-reflection.
    # See VentureBeat SkillOpt article for the deep-learning-style controls on text skills. Recipes have proven
    # high-leverage for cross-model reliability (Gemma4+ and others).

    _DISTILL_PROMPT = (
        "You are analyzing an agent's task execution that succeeded after initial failures.\n"
        "Extract ONLY the key insight or strategy that made it work.\n"
        "Write a single concise bullet point — focus on the STRATEGY, not specific coordinates or UI state.\n"
        "Keep it under 2 sentences. Do not include markdown formatting, just plain text.\n\n"
        "Task: {task}\n"
        "Steps taken:\n{steps}\n"
    )

    _DISTILL_MAX_ENTRIES = 20

    @staticmethod
    def _distill_llm():
        """The active chat model, bound for this one call.

        The distiller runs in the Celery worker, whose app carries no shared
        model handle; without its own the call always came back unavailable.
        None falls back to that shared handle.
        """
        try:
            from flask import current_app
            from backend.services.ollama_chat_model import active_chat_model
            from backend.utils.llm_service import get_llm_instance
            model = active_chat_model(current_app._get_current_object())
            return get_llm_instance(model=model, num_predict=200) if model else None
        except Exception as e:
            logger.debug(f"Distillation falls back to the shared model handle: {e}")
            return None

    def distill_task_learning(self, task: str, steps: list, model_name: str = ""):
        """
        Extract the winning strategy from a multi-step task and keep it with
        this install's learned strategies (data/agent/local/), which
        self_knowledge.md is read with.

        Called async via Celery after tasks that succeeded with retries.
        """
        # Format steps into a readable trace
        step_lines = []
        for i, s in enumerate(steps, 1):
            status = "FAILED" if s.get("failed") else "OK"
            action = s.get("action_type", "?")
            target = s.get("target", "")
            text = s.get("text", "")
            keys = s.get("keys", "")
            detail = target or text or (str(keys) if keys else "")
            step_lines.append(f"  {i}. {action}: {detail} [{status}]")
        formatted_steps = "\n".join(step_lines)

        # Count failures — only distill if there were actual failures to learn from
        failure_count = sum(1 for s in steps if s.get("failed"))
        if failure_count == 0:
            logger.debug("No failures in trace, skipping distillation (nothing to learn)")
            return

        # Call LLM to extract the insight
        try:
            from backend.utils.llm_service import is_llm_failure_reply, run_llm_chat_prompt
            prompt = self._DISTILL_PROMPT.format(task=task, steps=formatted_steps)
            insight = run_llm_chat_prompt(prompt, llm_instance=self._distill_llm())
            if is_llm_failure_reply(insight):
                logger.warning(f"Distillation skipped: the model call failed ({insight.strip()})")
                return
            if not insight or len(insight.strip()) < 10:
                logger.warning("Distillation returned empty/short result, skipping")
                return
            insight = insight.strip()
            # Clean up any markdown the model might add
            insight = re.sub(r'^[-*•]\s*', '', insight)
            insight = re.sub(r'^\*\*.*?\*\*\s*', '', insight)
        except Exception as e:
            logger.error(f"Distillation LLM call failed: {e}")
            return

        # What this install learned is its own: the strategy goes to the
        # local layer (agent_knowledge), never into the shipped file, and is
        # read into self_knowledge.md under its strategies marker.
        from backend.services import agent_knowledge

        learned = agent_knowledge.learned_strategies()

        # Deduplicate: skip if >60% word overlap with any strategy the agent
        # already reads, shipped or learned.
        insight_words = set(insight.lower().split())
        for entry in learned + agent_knowledge.shipped_strategies():
            entry_text = re.sub(r'^\- \*\*\[.*?\]\*\*\s*', '', entry)
            entry_words = set(entry_text.lower().split())
            if insight_words and entry_words:
                overlap = len(insight_words & entry_words) / max(len(insight_words), 1)
                if overlap > 0.6:
                    logger.info(f"Distillation skipped — similar entry exists: {entry[:60]}...")
                    return

        today = datetime.now().strftime("%Y-%m-%d")
        model_tag = model_name or "unknown"
        new_entry = f"- **[{today}, {model_tag}]** {insight}"
        # Newest first; the oldest fall off the end.
        entries = [new_entry] + learned[:self._DISTILL_MAX_ENTRIES - 1]

        # The strategies ride in agent prompts, so the inbound guard reads the
        # lesson first. While enforcing, a held lesson waits in the review list.
        target = agent_knowledge.learned_strategies_path()
        old_content = agent_knowledge.learned_strategies_text(learned) if target.exists() else None
        new_content = agent_knowledge.learned_strategies_text(entries)
        from backend.services import inbound_guard_service as guard
        verdict = None
        if guard.is_on():
            try:
                verdict = guard.check_and_gate(
                    [guard.change_for_file(target, old_content, new_content)],
                    source="self_knowledge",
                    subject="distilled lesson for the agent's learned strategies",
                    payload={"kind": "write_file", "path": guard.relative(target), "content": new_content},
                )
            except guard.InboundRefused as refused:
                logger.warning(f"Distilled learning not written: {refused}")
                return

        try:
            agent_knowledge.save_learned_strategies(entries)
            logger.info(f"Distilled learning saved to the local layer: {insight[:80]}...")
            if verdict is not None:
                guard.landed([str(target)], source="self_knowledge", subject="distilled lesson", verdict=verdict)
        except Exception as e:
            logger.error(f"Failed to save the distilled learning: {e}")


def get_self_improvement_service() -> SelfImprovementService:
    return SelfImprovementService()
