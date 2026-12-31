"""Every self-improvement mode reaches the agent and tests what it stages.

A failing test, a repeated runtime error or a directed task sends the code
agent after a fix; each fix it stages is tried in a scratch copy of the
checkout, against the failing test and the tests that cover the changed files,
and the result is written on the pending fix. Nothing is applied to the checkout.

Stubbed seams: the agent (_attempt_fix), and in the scheduled tests the pytest
subprocess. The reactive and directed tests run the real pytest and the real
System Mapper. git runs for real against a throwaway repository; the database
is in-memory SQLite.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from backend.services.self_improvement_service import _UNREACHABLE_DATABASE_URL

SVC = "backend.services.self_improvement_service"
REAL_RUN = subprocess.run

ONE_FAILURE = "FAILED backend/tests/test_a.py::test_one - AssertionError: no\n1 failed\n"
TWO_FAILURES = (
    "FAILED backend/tests/test_a.py::test_one - AssertionError: no\n"
    "FAILED backend/tests/test_a.py::test_two - AssertionError: no\n2 failed\n"
)
LIVE_SOURCE = "def value():\n    return 1  # uncommitted\n"


@pytest.fixture
def app():
    from backend.models import db
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _git(repo, *args):
    return REAL_RUN(["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A throwaway git checkout as GUAARDVARK_ROOT, with an uncommitted change
    the scratch copy has to carry, and a DATABASE_URL the tests must not see."""
    repo = tmp_path / "checkout"
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "a.py").write_text("def value():\n    return 1\n")
    (repo / "backend" / "tests" / "test_a.py").write_text(
        "from backend.a import value\n\n\ndef test_one():\n    assert value() == 2\n")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "start")
    (repo / "backend" / "a.py").write_text(LIVE_SOURCE)
    monkeypatch.setenv("GUAARDVARK_ROOT", str(repo))
    monkeypatch.setenv("GUAARDVARK_STORAGE_DIR", str(tmp_path / "storage"))  # where the System Map is kept
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:secret@db.invalid:5432/live")
    return repo


@pytest.fixture
def temp_root(tmp_path, monkeypatch):
    """Where the scratch copies are made, so a test can see they are gone."""
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


@pytest.fixture
def gates_open():
    with patch(f"{SVC}._is_codebase_locked", return_value=False), \
         patch(f"{SVC}._is_self_improvement_enabled", return_value=True):
        yield


def _service():
    """A service that is not the process singleton, with its real run guard."""
    from backend.services.self_improvement_service import SelfImprovementService
    svc = object.__new__(SelfImprovementService)
    svc._initialized = False
    svc.__init__()
    SelfImprovementService._cancel_requested_ids.clear()
    return svc


def _pytest_runs(checkout, verify_runs, verify_stdout="1 passed\n", verify_rc=0, check_output=ONE_FAILURE):
    """subprocess.run as the service calls it: pytest answered here, git and the rest for real.

    The self-check's own run (in the checkout) fails; each verification run (in
    a scratch copy) is recorded with the source it saw and answered as given.
    """
    def run(cmd, *args, **kwargs):
        if "pytest" not in cmd:
            return REAL_RUN(cmd, *args, **kwargs)
        cwd = Path(kwargs["cwd"])
        if cwd.resolve() == checkout.resolve():
            return MagicMock(returncode=1, stdout=check_output, stderr="")
        verify_runs.append({"cmd": cmd, "cwd": cwd, "env": kwargs["env"],
                            "source": (cwd / "backend" / "a.py").read_text()})
        return MagicMock(returncode=verify_rc, stdout=verify_stdout, stderr="")
    return run


def _stages_a_fix(svc, checkout, old_text="    return 1  # uncommitted\n", new_text="    return 2\n"):
    """An agent that stages one exact replacement, as edit_code does under self-improvement."""
    def attempt(failure, message=None):
        from backend.models import db, PendingFix
        db.session.add(PendingFix(
            run_id=svc._current_run_id, file_path=str(checkout / "backend" / "a.py"),
            original_content=old_text, proposed_new_content=new_text,
            proposed_diff="-    return 1\n+    return 2\n", fix_description="Fix this failing test.",
            severity="medium", status="proposed"))
        db.session.commit()
        return {"fix_description": "Made value() return 2.", "iterations": 3}
    return attempt


def _worktrees(repo):
    return [line for line in _git(repo, "worktree", "list", "--porcelain").stdout.splitlines()
            if line.startswith("worktree ")]


def _latest_run():
    from backend.models import db, SelfImprovementRun
    db.session.expire_all()
    return SelfImprovementRun.query.order_by(SelfImprovementRun.id.desc()).first()


# ---- the scheduled run reaches the agent ----------------------------------------

def test_the_scheduled_check_runs_the_agent_on_a_failing_test(app, checkout, gates_open):
    svc = _service()
    attempts = []

    def attempt(failure, message=None):
        attempts.append(failure["test_name"])
        return None

    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, [])), \
         patch.object(svc, "_attempt_fix", side_effect=attempt):
        result = svc.run_self_check()

    assert attempts == ["test_one"]
    assert result["message"] == "No fix staged for 1 failure(s)"
    assert svc._running is False and svc._current_trigger is None


def test_locking_the_codebase_stops_the_check_at_the_next_failure(app, checkout):
    svc = _service()
    locked = {"now": False}
    attempts = []

    def attempt_then_lock(failure, message=None):
        attempts.append(failure["test_name"])
        locked["now"] = True
        return None

    with patch(f"{SVC}._is_codebase_locked", side_effect=lambda: locked["now"]), \
         patch(f"{SVC}._is_self_improvement_enabled", return_value=True), \
         patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, [], check_output=TWO_FAILURES)), \
         patch.object(svc, "_attempt_fix", side_effect=attempt_then_lock):
        svc.run_self_check()

    assert attempts == ["test_one"]


def test_the_scheduled_check_tells_edit_code_it_is_scheduled(app, checkout, gates_open):
    """edit_code holds the Uncle Claude review of a scheduled run for Scheduled sends."""
    svc = _service()
    contexts = []

    class FakeExecutor:
        def __init__(self, **kwargs):
            pass

        def set_tool_context(self, **kwargs):
            contexts.append(kwargs)

        def execute(self, message, session_context=""):
            return MagicMock(final_answer="nothing found", iterations=1)

    agent = MagicMock(max_iterations=3, system_prompt="")
    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, [])), \
         patch("backend.services.agent_executor.AgentExecutor", FakeExecutor), \
         patch("backend.services.agent_config.AgentConfigManager") as manager, \
         patch("backend.services.agent_tools.get_tool_registry", return_value=MagicMock()):
        manager.return_value.get_agent.return_value = agent
        svc.run_self_check()

    assert contexts[0]["_self_improvement_context"] is True
    assert contexts[0]["_trigger"] == "scheduled"
    assert contexts[0]["_run_id"] == _latest_run().id


# ---- each staged fix is tested in a scratch copy --------------------------------

def test_a_scheduled_run_stages_one_fix_with_a_verification_result(app, checkout, temp_root, gates_open):
    from backend.models import PendingFix
    svc = _service()
    verify_runs = []

    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, verify_runs)), \
         patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        result = svc.run_self_check()

    assert result["success"] is True
    assert result["fixes_staged"] == 1 and result["fixes_verified"] == 1
    change = result["changes"][0]
    assert change["fix_description"] == "Made value() return 2."
    assert change["verification"]["all_passed"] is True
    assert change["verification"]["tests"] == ["backend/tests/test_a.py"]

    # One run, of the failing file only, in the copy, off the app's database.
    assert len(verify_runs) == 1
    run = verify_runs[0]
    assert run["cmd"][:4] == ["python3", "-m", "pytest", "backend/tests/test_a.py"]
    assert run["cwd"].resolve() != checkout.resolve()
    assert run["env"]["DATABASE_URL"] == _UNREACHABLE_DATABASE_URL
    assert run["env"]["GUAARDVARK_MODE"] == "test"
    assert run["env"]["GUAARDVARK_ROOT"] == str(run["cwd"])
    # The copy had the uncommitted change, with the fix made on top of it.
    assert run["source"] == "def value():\n    return 2\n"

    # The checkout is untouched and the copy is gone.
    assert (checkout / "backend" / "a.py").read_text() == LIVE_SOURCE
    assert not run["cwd"].exists()
    assert list(temp_root.iterdir()) == []
    assert len(_worktrees(checkout)) == 1

    fix = PendingFix.query.one()
    assert fix.status == "proposed" and fix.applied_at is None
    assert fix.fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py passed with this fix applied.")
    run_row = _latest_run()
    assert run_row.status == "success"
    after = json.loads(run_row.test_results_after)
    assert after[0]["pending_fix_ids"] == [fix.id] and after[0]["all_passed"] is True


def test_a_fix_that_does_not_pass_says_so_on_the_pending_fix(app, checkout, temp_root, gates_open):
    from backend.models import PendingFix
    svc = _service()

    with patch(f"{SVC}.subprocess.run",
               side_effect=_pytest_runs(checkout, [], verify_stdout=ONE_FAILURE, verify_rc=1)), \
         patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        result = svc.run_self_check()

    assert result["fixes_staged"] == 1 and result["fixes_verified"] == 0
    assert result["changes"][0]["verification"]["total_failures"] == 1
    fix = PendingFix.query.one()
    assert fix.status == "proposed"
    assert fix.fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py fails with this fix applied (test_one).")
    assert list(temp_root.iterdir()) == []


def test_a_fix_that_no_longer_matches_runs_no_tests(app, checkout, temp_root, gates_open):
    from backend.models import PendingFix
    svc = _service()
    verify_runs = []

    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, verify_runs)), \
         patch.object(svc, "_attempt_fix",
                      side_effect=_stages_a_fix(svc, checkout, old_text="    return 7\n")):
        result = svc.run_self_check()

    assert verify_runs == []
    assert result["fixes_verified"] == 0
    fix = PendingFix.query.one()
    assert "not run (pending fix #" in fix.fix_description
    assert "no longer matches backend/a.py" in fix.fix_description
    assert list(temp_root.iterdir()) == []
    assert len(_worktrees(checkout)) == 1


def test_test_files_outside_the_checkout_are_not_run():
    from backend.services.self_improvement_service import SelfImprovementService
    runnable = SelfImprovementService._runnable_test_files(
        ["backend/tests/test_a.py", "/elsewhere/test_b.py", "../test_c.py",
         "backend/tests/test_a.py", "unknown", ""])
    assert runnable == ["backend/tests/test_a.py"]


# ---- reactive and directed fixes, with the real pytest and System Mapper --------

@pytest.fixture
def real_pytest(monkeypatch):
    """``python3`` is the interpreter running these tests, as it is under start.sh."""
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")


def _heal(svc, checkout):
    svc.heal(str(checkout / "backend" / "a.py"), 2, "ValueError", "Traceback ...")
    return _latest_run()


def _direct(svc, checkout):
    svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    return _latest_run()


def _add(checkout, name, text):
    (checkout / name).write_text(text)
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-q", "-m", f"add {name}")


@pytest.mark.parametrize("mode,trigger", [(_heal, "reactive"), (_direct, "directed")])
def test_a_reactive_or_directed_fix_is_run_against_the_tests_that_cover_it(
        app, checkout, temp_root, gates_open, real_pytest, mode, trigger):
    from backend.models import PendingFix
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        run = mode(svc, checkout)

    assert run.trigger == trigger and run.status == "success"
    [change] = json.loads(run.changes_made)
    assert change["verification"]["all_passed"] is True
    assert change["verification"]["tests"] == ["backend/tests/test_a.py"]
    [after] = json.loads(run.test_results_after)
    fix = PendingFix.query.one()
    assert after["pending_fix_ids"] == [fix.id] and after["all_passed"] is True
    assert fix.status == "proposed"
    assert fix.fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py passed with this fix applied.")
    assert (checkout / "backend" / "a.py").read_text() == LIVE_SOURCE
    assert list(temp_root.iterdir()) == [] and len(_worktrees(checkout)) == 1


@pytest.mark.parametrize("mode", [_heal, _direct])
def test_a_reactive_or_directed_fix_that_breaks_a_test_says_so(
        app, checkout, temp_root, gates_open, real_pytest, mode):
    from backend.models import PendingFix
    (checkout / "backend" / "a.py").write_text("def value():\n    return 2\n")
    svc = _service()
    with patch.object(svc, "_attempt_fix",
                      side_effect=_stages_a_fix(svc, checkout, "    return 2\n", "    return 3\n")):
        run = mode(svc, checkout)

    assert json.loads(run.changes_made)[0]["verification"]["all_passed"] is False
    assert PendingFix.query.one().fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py fails with this fix applied (test_one).")


def test_the_caller_of_a_directed_task_is_told_how_the_fix_did(app, checkout, gates_open, real_pytest):
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        result = svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    assert result["success"] is True and result["verified"] is True
    assert "passed with this fix applied" in result["verification"]


def test_a_covering_test_the_fix_leaves_failing_is_named_and_the_fix_not_called_verified(
        app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    _add(checkout, "backend/tests/test_broken.py",
         "from backend.a import value\n\n\ndef test_other():\n    assert value() == 'never'\n")
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        run = _heal(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["all_passed"] is False
    assert after["failed_tests"] == [] and after["still_failing"] == ["backend/tests/test_broken.py"]
    assert PendingFix.query.one().fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py passed with this fix applied. "
        "backend/tests/test_broken.py fails with this fix and without it.")


def test_a_fix_that_repairs_nothing_says_the_test_still_fails(app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout, new_text="    return 5\n")):
        result = svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    assert result["verified"] is False
    assert PendingFix.query.one().fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py fails with this fix and without it.")


def test_a_new_failure_beside_an_old_one_is_reported_alone(app, checkout, gates_open, real_pytest):
    _add(checkout, "backend/tests/test_pair.py",
         "from backend.a import value\n\n\ndef test_old():\n    assert value() == 'never'\n\n\n"
         "def test_new():\n    assert value() < 2\n")
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        run = _heal(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["all_passed"] is False
    assert [f["test_name"] for f in after["failures"]] == ["test_new"]
    assert after["failed_tests"] == ["backend/tests/test_pair.py"]


def test_a_fix_no_test_covers_is_not_called_verified(app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    (checkout / "backend" / "tests" / "test_a.py").write_text("def test_nothing():\n    pass\n")
    (checkout / "backend" / "tests" / "test_a.py").rename(checkout / "backend" / "tests" / "test_z.py")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "no test of a.py")
    svc = _service()
    with patch.object(svc, "_attempt_fix",
                      side_effect=_stages_a_fix(svc, checkout)):
        run = _heal(svc, checkout)
    assert json.loads(run.changes_made)[0]["verification"]["all_passed"] is False
    assert "not run (no test that can run here covers backend/a.py)" in PendingFix.query.one().fix_description


@pytest.mark.parametrize("new_text,says", [
    ("    return (\n", "backend/a.py: "),
    ("    return 2\n\n\nimport no_such_module_here\n", "No module named 'no_such_module_here'"),
])
def test_a_fix_that_breaks_its_own_module_is_caught_before_any_test(
        app, checkout, gates_open, real_pytest, new_text, says):
    from backend.models import PendingFix
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout, new_text=new_text)):
        run = _direct(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["all_passed"] is False and after["tests"] == [] and says in after["import_error"]
    assert "the change breaks the code it is in" in PendingFix.query.one().fix_description


def test_covering_tests_past_the_limit_are_named(app, checkout, gates_open, real_pytest, monkeypatch):
    from backend.models import PendingFix
    _add(checkout, "backend/tests/test_more.py",
         "from backend.a import value\n\n\ndef test_more():\n    assert value()\n")
    svc = _service()
    monkeypatch.setattr(svc, "MAX_COVERING_TEST_FILES", 1, raising=False)
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        _heal(svc, checkout)
    # The test named for the file comes first.
    assert PendingFix.query.one().fix_description.endswith(
        "backend/tests/test_a.py passed with this fix applied. Not run: backend/tests/test_more.py.")


def test_a_cancelled_reactive_run_is_not_tested(app, checkout, gates_open):
    svc = _service()
    stage = _stages_a_fix(svc, checkout)

    def stage_then_cancel(failure, message=None):
        answer = stage(failure, message)
        svc.request_cancel(svc._current_run_id)
        return answer

    with patch.object(svc, "_attempt_fix", side_effect=stage_then_cancel), \
         patch.object(svc, "_verify_fix", side_effect=AssertionError("not after a cancel")):
        run = _heal(svc, checkout)
    assert run.status == svc.CANCELLED


def test_verification_reaches_no_queue_or_render_server(monkeypatch):
    from backend.services.self_improvement_service import _test_env
    monkeypatch.setenv("CELERY_BROKER_URL", "redis://live:6379/0")
    monkeypatch.setenv("GUAARDVARK_COMFYUI_URL", "http://127.0.0.1:8188")
    env = _test_env()
    assert "live" not in env["CELERY_BROKER_URL"] and "8188" not in env["GUAARDVARK_COMFYUI_URL"]
    assert env["DATABASE_URL"] == _UNREACHABLE_DATABASE_URL


# ---- a run that raises is closed ------------------------------------------------

def test_a_self_check_that_breaks_the_session_still_closes_its_run(app, checkout, gates_open):
    from backend.models import db, PendingFix
    svc = _service()

    def broken_write(failure, message=None):
        db.session.add(PendingFix(run_id=svc._current_run_id, file_path=None, proposed_diff="x"))
        db.session.flush()  # file_path is NOT NULL: IntegrityError, the session needs a rollback

    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, [])), \
         patch.object(svc, "_attempt_fix", side_effect=broken_write):
        result = svc.run_self_check()

    assert result["success"] is False
    run = _latest_run()
    assert run.status == "failed"
    assert run.error_message.startswith("IntegrityError")
    assert run.duration_seconds is not None
    assert PendingFix.query.count() == 0
    assert svc._running is False


def test_a_directed_run_that_raises_closes_its_run_as_failed(app, gates_open):
    svc = _service()
    with patch.object(svc, "_attempt_fix", side_effect=RuntimeError("agent crashed")):
        result = svc.submit_directed_task("tidy x", ["x.py"])

    assert result == {"success": False, "reason": "agent crashed"}
    run = _latest_run()
    assert run.trigger == "directed"
    assert run.status == "failed"
    assert run.error_message == "RuntimeError: agent crashed"
    assert svc._running is False and svc._current_run_id is None


def test_a_failure_that_passes_on_a_re_run_is_left_alone(app, checkout):
    """Model-driven tests fail now and then; only a failure that repeats reaches the agent."""
    svc = _service()
    attempts = []
    checkout_runs = []

    def run(cmd, *args, **kwargs):
        if "pytest" not in cmd:
            return REAL_RUN(cmd, *args, **kwargs)
        checkout_runs.append(cmd)
        if len(checkout_runs) == 1:
            return MagicMock(returncode=1, stdout=ONE_FAILURE, stderr="")
        return MagicMock(returncode=0, stdout="1 passed\n", stderr="")

    with patch(f"{SVC}.subprocess.run", side_effect=run), \
         patch.object(svc, "_attempt_fix", side_effect=lambda f, message=None: attempts.append(f) or None):
        svc.run_self_check()

    assert attempts == []
    assert checkout_runs[1][3:4] == ["backend/tests/test_a.py::test_one"]
    from backend.models import SelfImprovementRun
    run_row = SelfImprovementRun.query.order_by(SelfImprovementRun.id.desc()).first()
    before = json.loads(run_row.test_results_before)
    assert before["total_failures"] == 0
    assert [f["test_name"] for f in before["flaky"]] == ["test_one"]


def test_the_health_run_leaves_out_tests_that_drive_a_live_model(app, checkout):
    """Tests marked integration (requires_llm) pass or fail by the model's draw."""
    svc = _service()
    commands = []

    def run(cmd, *args, **kwargs):
        if "pytest" not in cmd:
            return REAL_RUN(cmd, *args, **kwargs)
        commands.append(cmd)
        return MagicMock(returncode=0, stdout="12 passed\n", stderr="")

    with patch(f"{SVC}.subprocess.run", side_effect=run):
        svc.run_self_check()

    assert commands, "the check ran pytest"
    first = commands[0]
    assert first[first.index("-m", 3) + 1] == "not integration"
