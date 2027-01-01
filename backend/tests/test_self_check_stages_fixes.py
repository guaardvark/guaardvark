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

from backend.services.agent_config import DEFAULT_AGENTS
from backend.services.agent_tools import ToolRegistry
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

    assert set(attempts) == {"test_one"}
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

    agent = DEFAULT_AGENTS["code_assistant"]
    with patch(f"{SVC}.subprocess.run", side_effect=_pytest_runs(checkout, [])), \
         patch("backend.services.agent_executor.AgentExecutor", FakeExecutor), \
         patch("backend.services.agent_config.AgentConfigManager") as manager, \
         patch("backend.services.agent_tools.get_tool_registry", return_value=ToolRegistry()):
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


def test_a_fix_that_does_not_pass_is_turned_down_and_says_why(app, checkout, temp_root, gates_open):
    from backend.models import PendingFix
    svc = _service()
    svc.MAX_FIX_ATTEMPTS = 1

    with patch(f"{SVC}.subprocess.run",
               side_effect=_pytest_runs(checkout, [], verify_stdout=ONE_FAILURE, verify_rc=1)), \
         patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        result = svc.run_self_check()

    assert result["fixes_staged"] == 0 and result["success"] is False
    assert "1 proposed and turned down" in result["message"]
    fix = PendingFix.query.one()
    assert fix.status == "rejected" and fix.reviewed_by == "self-check"
    assert "backend/tests/test_a.py fails with it" in fix.review_notes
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
    svc.MAX_FIX_ATTEMPTS = 1
    with patch.object(svc, "_attempt_fix",
                      side_effect=_stages_a_fix(svc, checkout, "    return 2\n", "    return 3\n")):
        run = mode(svc, checkout)

    assert json.loads(run.changes_made) == [] and run.status == "failed"
    assert "each turned down by its checks" in run.error_message
    fix = PendingFix.query.one()
    assert fix.status == "rejected"
    assert fix.fix_description.endswith(
        "Scratch-copy test run: backend/tests/test_a.py fails with this fix applied (test_one).")


@pytest.mark.parametrize("mode", [_heal, _direct])
def test_a_turned_down_fix_goes_back_to_the_agent_with_the_reason(
        app, checkout, temp_root, gates_open, real_pytest, mode):
    from backend.models import PendingFix
    (checkout / "backend" / "a.py").write_text("def value():\n    return 2\n")
    svc = _service()
    told = []
    fixes = iter(["    return 3\n", "    return 1 + 1\n"])

    def attempt(failure, message=None):
        told.append(message)
        return _stages_a_fix(svc, checkout, "    return 2\n", next(fixes))(failure, message)

    with patch.object(svc, "_attempt_fix", side_effect=attempt):
        run = mode(svc, checkout)

    assert len(told) == 2 and "turned down" not in told[0]
    assert "backend/tests/test_a.py fails with it" in told[1]
    assert [f.status for f in PendingFix.query.order_by(PendingFix.id)] == ["rejected", "proposed"]
    assert run.status == "success"
    [change] = json.loads(run.changes_made)
    assert change["pending_fix_id"] == 2 and change["verification"]["all_passed"] is True


def test_a_run_whose_fixes_all_fail_leaves_nothing_to_review(app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    (checkout / "backend" / "a.py").write_text("def value():\n    return 2\n")
    svc = _service()
    bad = iter(["    return 3\n", "    return 4\n", "    return 5\n"])
    with patch.object(svc, "_attempt_fix", side_effect=lambda f, message=None: _stages_a_fix(
            svc, checkout, "    return 2\n", next(bad))(f, message)):
        result = svc.submit_directed_task("make it better", ["backend/a.py"])
    assert result["success"] is False and result["pending_fix_ids"] == []
    assert result["reason"].startswith("3 fix(es) proposed, each turned down")
    assert {f.status for f in PendingFix.query} == {"rejected"}


# ---- a System Map finding, end to end --------------------------------------------

@pytest.fixture
def overlap(checkout):
    """Two files that register the same address, one of them called by the interface."""
    api = checkout / "backend" / "api"
    api.mkdir()
    (checkout / "frontend" / "src").mkdir(parents=True)
    (checkout / "frontend" / "src" / "main.jsx").write_text("import { one } from './call';\none();\n")
    (checkout / "frontend" / "src" / "call.js").write_text("export const one = () => fetch('/api/things/7/open');\n")
    for name in ("used", "spare"):
        (api / f"{name}_api.py").write_text(
            f"from flask import Blueprint\nbp = Blueprint('{name}', __name__, url_prefix='/api/things')\n\n\n"
            f"@bp.route('/<int:thing>/open')\ndef {name}(thing):\n    return '{name}'\n")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-q", "-m", "Two handlers for one address")
    from backend.services.system_mapper import store
    snapshot = store.build(checkout)
    [finding] = [f for f in snapshot["findings"] if f["kind"] == "url-path-collision"]
    return finding


def _removes(svc, checkout, names):
    """An agent that deletes one handler's route, then the next one's on a further attempt."""
    from backend.models import db, PendingFix
    left = iter(names)

    def attempt(failure, message=None):
        name = next(left)
        attempt.told.append(message)
        path = checkout / "backend" / "api" / f"{name}_api.py"
        db.session.add(PendingFix(
            run_id=svc._current_run_id, file_path=str(path), status="proposed", proposed_diff="-route",
            original_content="@bp.route('/<int:thing>/open')\n", proposed_new_content=""))
        db.session.commit()
        return {"fix_description": f"Removed the route in {name}_api.py.", "iterations": 1}
    attempt.told = []
    return attempt


def test_a_findings_fix_must_make_the_map_stop_reporting_it(app, checkout, gates_open, real_pytest, overlap):
    from backend.models import PendingFix
    from backend.services.system_mapper import actions
    svc = _service()
    agent = _removes(svc, checkout, ["spare"])
    with patch("backend.services.self_improvement_service.get_self_improvement_service", return_value=svc), \
         patch.object(svc, "_attempt_fix", side_effect=agent):
        result = svc.work_on_finding(overlap)

    # The brief put both handlers, their reason for being there and the guidance in the task.
    assert "def used(thing)" in agent.told[0] and "def spare(thing)" in agent.told[0]
    assert "Two handlers for one address" in agent.told[0] and "How to judge this" in agent.told[0]
    assert result["success"] is True, result
    fix = PendingFix.query.one()
    assert fix.status == "proposed" and fix.severity == "high" and overlap["id"] in fix.fix_description
    assert "The System Map no longer reports the finding" in fix.fix_description
    assert "Steps: read" not in fix.fix_description
    assert actions.last_outcome(checkout, overlap)["outcome"] == actions.STAGED


def test_a_fix_that_removes_a_route_in_use_is_turned_down(app, checkout, gates_open, real_pytest):
    from backend.services.system_mapper import store
    api = checkout / "backend" / "api"
    api.mkdir()
    (checkout / "frontend" / "src").mkdir(parents=True)
    (checkout / "frontend" / "src" / "main.jsx").write_text("fetch('/api/things/csv/open');\n")
    (api / "used_api.py").write_text(
        "from flask import Blueprint\nbp = Blueprint('used', __name__, url_prefix='/api/things')\n\n\n"
        "@bp.route('/<path:thing>')\ndef used(thing):\n    return 'used'\n")
    (api / "first_api.py").write_text(
        "from flask import Blueprint\nbp = Blueprint('first', __name__, url_prefix='/api/things')\n\n\n"
        "@bp.route('/<thing>')\ndef first(thing):\n    return 'first'\n")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-q", "-m", "overlap")
    [finding] = [f for f in store.build(checkout)["findings"] if f["kind"] == "url-prefix-collision"]
    svc = _service()
    svc.MAX_FIX_ATTEMPTS = 1
    text = "@bp.route('/<path:thing>')\n"

    def attempt(failure, message=None):
        from backend.models import db, PendingFix
        db.session.add(PendingFix(run_id=svc._current_run_id, file_path=str(api / "used_api.py"), status="proposed",
                                  proposed_diff="-route", original_content=text, proposed_new_content=""))
        db.session.commit()
        return {"fix_description": "Removed the duplicate.", "iterations": 1}

    with patch("backend.services.self_improvement_service.get_self_improvement_service", return_value=svc), \
         patch.object(svc, "_attempt_fix", side_effect=attempt):
        result = svc.work_on_finding(finding)
    assert result["success"] is False
    assert "it removes GET /api/things/<path:thing> (used), which is in use" in result["reason"]


def test_a_finding_looked_into_waits_until_its_files_change(app, checkout, gates_open, real_pytest, overlap):
    from backend.services.system_mapper import actions, store
    svc = _service()
    with patch("backend.services.self_improvement_service.get_self_improvement_service", return_value=svc), \
         patch.object(svc, "_attempt_fix", return_value={"fix_description": "Both are wanted.", "iterations": 1}):
        svc.work_on_finding(overlap)
    snapshot, _age = store.read_snapshot(checkout)
    assert actions.waiting_findings(snapshot, checkout) == []
    [shown] = [f for f in actions.ranked_findings(snapshot, checkout) if f["id"] == overlap["id"]]
    assert shown["last_run"]["outcome"] == "no_change" and shown["last_run"]["reason"] == "Both are wanted."
    path = checkout / "backend" / "api" / "spare_api.py"
    path.write_text(path.read_text() + "# later\n")
    assert [f["id"] for f in actions.waiting_findings(snapshot, checkout)] == [overlap["id"]]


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
    svc.MAX_FIX_ATTEMPTS = 1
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
    svc.MAX_FIX_ATTEMPTS = 1
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout, new_text=new_text)):
        run = _direct(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["all_passed"] is False and after["tests"] == [] and says in after["import_error"]
    assert "the change breaks the code it is in" in PendingFix.query.one().fix_description


def test_a_fix_that_breaks_a_test_file_with_an_old_failure_is_turned_down(app, checkout, gates_open, real_pytest):
    """The file no longer loads with the fix; that it also failed before hides nothing."""
    _add(checkout, "backend/tests/test_pair.py",
         "from backend.a import value\n\nONE = value()\nassert ONE == 1\n\n\ndef test_old():\n    assert ONE == 'never'\n")
    svc = _service()
    svc.MAX_FIX_ATTEMPTS = 1
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)):
        run = _heal(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["failed_tests"] == ["backend/tests/test_pair.py"] and run.status == "failed"


def test_a_fix_that_makes_a_test_hang_is_turned_down(app, checkout, gates_open, real_pytest, monkeypatch):
    svc = _service()
    svc.MAX_FIX_ATTEMPTS = 1
    monkeypatch.setattr(svc, "COVERING_TIMEOUT_SECONDS", 15, raising=False)
    monkeypatch.setattr(svc, "HANG_CHECK_SECONDS", 1, raising=False)
    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(
            svc, checkout, new_text="    while True:\n        pass\n")):
        run = _heal(svc, checkout)
    [after] = json.loads(run.test_results_after)
    assert after["failed_tests"] == ["backend/tests/test_a.py"] and run.status == "failed"
    assert "did not finish" in after["failures"][0]["error"]


def test_a_fix_that_changes_the_test_itself_is_not_called_verified(app, checkout, gates_open, real_pytest):
    from backend.models import db, PendingFix
    svc = _service()

    def attempt(failure, message=None):
        db.session.add(PendingFix(
            run_id=svc._current_run_id, file_path=str(checkout / "backend" / "tests" / "test_a.py"), status="proposed",
            proposed_diff="-2", original_content="    assert value() == 2\n", proposed_new_content="    assert value()\n"))
        db.session.commit()
        return {"fix_description": "Corrected the test.", "iterations": 1}

    with patch.object(svc, "_attempt_fix", side_effect=attempt):
        svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    fix = PendingFix.query.one()
    assert json.loads(_latest_run().test_results_after)[0]["all_passed"] is False
    assert "changes the test itself (backend/tests/test_a.py)" in fix.fix_description


@pytest.fixture
def ghost_call(checkout):
    """An interface function that calls an address nothing serves, and is used."""
    src = checkout / "frontend" / "src"
    src.mkdir(parents=True)
    (src / "api.js").write_text("export const getSources = async (id) => fetch(`/api/docs/${id}/sources`);\n"
                                "export const other = () => 1;\n")
    (src / "main.jsx").write_text("import { getSources } from './api';\ngetSources(1);\n")
    (checkout / "backend" / "api").mkdir()
    (checkout / "backend" / "api" / "x_api.py").write_text(
        "from flask import Blueprint\nbp = Blueprint('x', __name__, url_prefix='/api/x')\n\n\n"
        "@bp.route('/one')\ndef one():\n    return 'one'\n")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-q", "-m", "A call nothing answers")
    from backend.services.system_mapper import store
    [finding] = [f for f in store.build(checkout)["findings"] if f["kind"] == "ghost-api-caller"]
    return finding


def _work_on(svc, finding, path, old, new=""):
    from backend.models import db, PendingFix

    def attempt(failure, message=None):
        db.session.add(PendingFix(run_id=svc._current_run_id, file_path=str(path), status="proposed",
                                  proposed_diff="-x", original_content=old, proposed_new_content=new))
        db.session.commit()
        return {"fix_description": "Removed it.", "iterations": 1}

    svc.MAX_FIX_ATTEMPTS = 1
    with patch("backend.services.self_improvement_service.get_self_improvement_service", return_value=svc), \
         patch.object(svc, "_attempt_fix", side_effect=attempt):
        return svc.work_on_finding(finding)


def test_a_fix_that_removes_a_function_in_use_is_turned_down(app, checkout, gates_open, real_pytest, ghost_call):
    line = "export const getSources = async (id) => fetch(`/api/docs/${id}/sources`);\n"
    result = _work_on(_service(), ghost_call, checkout / "frontend" / "src" / "api.js", line)
    assert result["success"] is False
    assert "it removes getSources, which is in use (frontend/src/main.jsx" in result["reason"]


def test_a_function_moved_with_its_users_is_not_a_removed_one(tmp_path):
    from backend.services.system_mapper import core, query

    def view(text_a, text_b, user):
        pkg = tmp_path / "backend"
        pkg.mkdir(exist_ok=True)
        for name, text in (("a", text_a), ("b", text_b), ("user", user)):
            (pkg / f"{name}.py").write_text(text)
        smap = core.codebase_map(tmp_path, with_index=True)
        return query.View(tmp_path, smap.to_dict(), smap.index)

    lazy = "def run():\n    from backend.{} import go\n    return go()\n"
    go = "def go():\n    return 1\n"
    before = view(go, "", lazy.format("a"))
    changed = ["backend/a.py"]
    assert query.removed_in_use(before, view("X = 1\n", "", lazy.format("a")), changed)[0][0] == "go"
    assert query.removed_in_use(before, view("X = 1\n", go, lazy.format("b")), changed) == []
    assert query.removed_in_use(before, view("from backend.b import go\n", go, lazy.format("a")), changed) == []


def test_a_fix_that_removes_a_function_nobody_uses_holds(app, checkout, gates_open, real_pytest, ghost_call):
    (checkout / "frontend" / "src" / "main.jsx").write_text("import { other } from './api';\nother();\n")
    _git(checkout, "commit", "-q", "-am", "No longer used")
    from backend.services.system_mapper import store
    store.build(checkout)
    line = "export const getSources = async (id) => fetch(`/api/docs/${id}/sources`);\n"
    result = _work_on(_service(), ghost_call, checkout / "frontend" / "src" / "api.js", line)
    assert result["success"] is True, result


def test_a_fix_the_map_could_not_check_is_not_called_verified(app, checkout, gates_open, real_pytest, overlap):
    from backend.models import PendingFix
    svc = _service()
    path = checkout / "backend" / "api" / "spare_api.py"
    with patch("backend.services.system_mapper.core.codebase_map", side_effect=RuntimeError("no map")):
        _work_on(svc, overlap, path, "@bp.route('/<int:thing>/open')\n")
    fix = PendingFix.query.one()
    assert json.loads(_latest_run().test_results_after)[0]["all_passed"] is False
    assert "The System Map could not check it" in fix.fix_description


def test_a_fix_is_not_offered_while_its_checks_run(app, checkout, gates_open, real_pytest):
    """Approved or applied in that time, it would be changed under the person."""
    from backend.api.self_improvement_api import self_improvement_bp
    from backend.models import PendingFix
    app.register_blueprint(self_improvement_bp)
    client = app.test_client()
    svc = _service()
    real, seen = svc._verify_fix, {}

    def during(test_files, fixes, finding=None):
        base = "/api/self-improvement/pending-fixes"
        seen["listed"] = client.get(base).get_json()["data"]
        seen["waiting"] = client.get(f"{base}/count").get_json()["data"]["waiting"]
        seen["approve"] = client.post(f"{base}/{fixes[0].id}/approve", json={})
        return real(test_files, fixes, finding)

    with patch.object(svc, "_attempt_fix", side_effect=_stages_a_fix(svc, checkout)), \
         patch.object(svc, "_verify_fix", side_effect=during):
        svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    assert seen["listed"] == [] and seen["waiting"] == 0
    assert seen["approve"].status_code == 409 and PendingFix.query.one().status == "proposed"
    assert len(client.get("/api/self-improvement/pending-fixes").get_json()["data"]) == 1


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


# ---- what the agent is given, and what counts as its answer ----------------------

def test_the_agent_is_offered_only_the_tools_a_fix_needs(app, checkout, gates_open):
    from backend.services.self_improvement_service import FIX_TOOLS
    from backend.tools.tool_registry_init import register_code_tools, register_workstation_tools
    register_code_tools()
    register_workstation_tools()
    offered = []

    class FakeExecutor:
        def __init__(self, tool_registry, agent, **kwargs):
            offered.append((tool_registry.list_tools(), agent.tools))

        def set_tool_context(self, **kwargs):
            pass

        def execute(self, message):
            return MagicMock(final_answer="nothing found", iterations=1)

    with patch("backend.services.agent_executor.AgentExecutor", FakeExecutor):
        _service()._attempt_fix({"file": "backend/a.py", "test_name": "t", "error": "e"})
    [(registry, tools)] = offered
    assert sorted(registry) == sorted(FIX_TOOLS) == sorted(tools)


@pytest.mark.parametrize("text,is_answer", [
    ("Both routes are wanted: the first serves tracking files.", True),
    ("", False),
    ('{"tool": "read_code", "status": "success", "output": "..."}', False),
    ('```json\n{"tool_calls": [{"tool_name": "read_code"}]}\n```', False),
])
def test_a_made_up_tool_result_is_not_an_answer(text, is_answer):
    from backend.services.self_improvement_service import SelfImprovementService
    assert SelfImprovementService._is_an_answer(text) is is_answer


def test_an_agent_that_only_describes_its_fix_is_asked_once_to_send_it(app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    svc = _service()
    told = []

    def attempt(failure, message=None):
        told.append(message)
        if len(told) == 1:
            return {"fix_description": "value() should return 2 instead of 1.", "iterations": 2}
        return _stages_a_fix(svc, checkout)(failure, message)

    with patch.object(svc, "_attempt_fix", side_effect=attempt):
        result = svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    assert result["success"] is True and PendingFix.query.one().status == "proposed"
    assert len(told) == 2 and "value() should return 2 instead of 1." in told[1] and "call edit_code now" in told[1]


def test_a_no_change_conclusion_stands_after_one_question(app, checkout, gates_open):
    svc = _service()
    with patch.object(svc, "_attempt_fix", return_value={"fix_description": "It is right as it is.", "iterations": 1}) as agent:
        result = svc.submit_directed_task("look at value()", ["backend/a.py"])
    assert agent.call_count == 2 and result["success"] is False
    assert "It is right as it is." in result["reason"] and _latest_run().status == "no_change"


def test_an_edit_written_out_in_the_answer_is_sent_through_the_edit_tool(app, checkout, gates_open, real_pytest):
    from backend.models import PendingFix
    from backend.tools.tool_registry_init import register_code_tools
    register_code_tools()
    answer = ('The value is wrong, so:\n\n```python\nedit_code(\n    filepath="backend/a.py",\n'
              '    old_text="""def value():\n    return 1""",\n    new_text="""def value():\n    return (2)"""\n)\n```')
    svc = _service()

    class WritesItOut:
        def __init__(self, tool_registry, **kwargs):
            self.tool_registry, self._tool_context = tool_registry, {}

        def set_tool_context(self, **kwargs):
            self._tool_context.update(kwargs)

        def execute(self, message):
            return MagicMock(final_answer=answer, iterations=1)

    with patch("backend.services.agent_executor.AgentExecutor", WritesItOut), \
         patch("backend.services.guarded_code_service.default_repo_root", return_value=checkout), \
         patch("backend.services.claude_advisor_service.get_claude_advisor") as advisor:
        advisor.return_value.review_change.return_value = {"approved": None, "reason": "no key"}
        result = svc.submit_directed_task("value() should return 2", ["backend/a.py"])
    fix = PendingFix.query.one()
    assert result["success"] is True and fix.status == "proposed"
    assert "+    return (2)  # uncommitted" in fix.proposed_diff
    assert "The value is wrong, so:" in fix.fix_description and "edit_code(" not in fix.fix_description


@pytest.mark.parametrize("text", [
    "I would call edit_code(filepath) here.", "edit_code(filepath='a.py', old_text=x, new_text='')", "edit_code(", "No change is needed."])
def test_an_incomplete_written_edit_is_not_sent(text):
    from backend.services.self_improvement_service import SelfImprovementService
    assert SelfImprovementService._written_edit(text) is None


@pytest.mark.parametrize("chat_model,pinned,installed,expected", [
    ("qwen3.5:4b", None, True, "gemma4:12b"),
    ("qwen3.5:4b", None, False, None),        # nothing better here: the chat model
    ("qwen3.8:27b", None, True, None),         # the person's own larger model stays
    ("qwen3.5:4b", "devstral-small-2:24b", True, "devstral-small-2:24b"),
])
def test_a_chat_model_too_small_for_fixes_hands_them_to_one_that_can(monkeypatch, chat_model, pinned, installed, expected):
    from backend.services.self_improvement_service import SelfImprovementService
    monkeypatch.setattr("backend.utils.llm_service.get_saved_active_model_name", lambda: chat_model)
    monkeypatch.setattr("backend.utils.ollama_resource_manager.model_installed", lambda name: installed)
    monkeypatch.setattr("backend.utils.llm_service.get_llm_instance", lambda model=None, **kwargs: model)
    assert SelfImprovementService._fix_llm(pinned) == expected


def test_a_fix_quoted_without_the_files_trailing_spaces_is_staged_with_its_own_text(app, checkout):
    from backend.models import PendingFix
    from backend.services.guarded_code_service import GuardedCodeError, stage_pending_fix
    path = checkout / "backend" / "b.py"
    path.write_text("def one():\n    total = 1\n        \n    return total\n")
    stage_pending_fix("backend/b.py", "    total = 1\n\n    return total\n", "    total = 2\n\n    return total\n", "x", repo_root=checkout)
    fix = PendingFix.query.one()
    assert path.read_text().count(fix.original_content) == 1 and "total = 2" in fix.proposed_new_content
    with pytest.raises(GuardedCodeError, match="was not found"):
        stage_pending_fix("backend/b.py", "    b = 1\n", "    b = 2\n", "x", repo_root=checkout)


def test_a_fix_that_leaves_its_file_broken_is_not_staged(app, checkout):
    from backend.models import PendingFix
    from backend.services.guarded_code_service import GuardedCodeError, stage_pending_fix
    with pytest.raises(GuardedCodeError, match="no longer parse"):
        stage_pending_fix("backend/a.py", "def value():\n", "@value = value\ndef value():\n", "x", repo_root=checkout)
    assert PendingFix.query.count() == 0


def test_a_repeated_text_is_taken_in_the_function_the_finding_names(app, checkout):
    from backend.models import PendingFix
    from backend.services.guarded_code_service import GuardedCodeError, stage_pending_fix
    path = checkout / "backend" / "c.py"
    path.write_text("def one(x):\n    if x:\n        return 400\n\n\ndef two(x):\n    if x:\n        return 400\n")
    old, new = "    if x:\n        return 400\n", "    if x:\n        return one(x)\n"
    for meant in (None, [("backend/other.py", 7)], [("backend/c.py", 1), ("backend/c.py", 7)]):
        with pytest.raises(GuardedCodeError, match="not unique"):
            stage_pending_fix("backend/c.py", old, new, "x", repo_root=checkout, meant=meant)
    stage_pending_fix("backend/c.py", old, new, "x", repo_root=checkout, meant=[("backend/c.py", 6)])
    fix = PendingFix.query.one()
    assert fix.original_content == "def two(x):\n" + old and fix.proposed_new_content == "def two(x):\n" + new


def test_a_run_that_concluded_nothing_leaves_its_finding_free_to_send_again(app, checkout, gates_open, overlap):
    from backend.services.system_mapper import actions, store
    svc = _service()
    with patch("backend.services.self_improvement_service.get_self_improvement_service", return_value=svc), \
         patch.object(svc, "_attempt_fix", return_value=None):
        svc.work_on_finding(overlap)
    assert actions.open_dispatch(checkout, overlap) is None and actions.last_outcome(checkout, overlap) is None
    assert [f["id"] for f in actions.waiting_findings(store.read_snapshot(checkout)[0], checkout)] == [overlap["id"]]
