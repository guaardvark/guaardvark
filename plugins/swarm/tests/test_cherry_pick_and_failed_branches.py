"""Cherry-pick integration, and removing a failed task's branch without losing its work.

Real git repositories in a temporary directory, the real orchestrator, merge
manager and worktree manager; only the agent CLI is a shell script, which does
what the task it was started for says (the worktree folder is named after it).
"""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

import service.app as app_module
import service.orchestrator as orch
from service.config import BackendConfig, SwarmConfig, load_config
from service.merge_manager import MergeManager
from service.models import SwarmStatus, SwarmTask
from service.worktree_manager import WorktreeManager, remove_all_swarms

ID = ("-c", "user.name=t", "-c", "user.email=t@t")


def _git(repo, *args, check=True):
    return subprocess.run(["git", *ID, *args], cwd=repo, check=check, capture_output=True, text=True).stdout


def _commit(repo, name, text, message):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _subjects(repo):
    return _git(repo, "log", "--format=%s", "main").splitlines()


def _swarm_branches(repo):
    return _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/swarm").split()


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@t")
    (repo / ".gitignore").write_text("build/\n")
    _commit(repo, "README.md", "base\n", "base")
    return repo


# ---- cherry-pick ----------------------------------------------------------------

def _task(repo, swarm, task_id, commits, start_points=None, dependencies=()):
    """A finished task whose agent made ``commits`` [(file, text, message)]."""
    info = swarm.create(task_id, start_points=start_points)
    wt = repo / ".swarm-worktrees" / swarm.swarm_id / task_id
    shas = [_commit(wt, *c) for c in commits]
    task = SwarmTask(id=task_id, title=task_id, description="", status=SwarmStatus.DONE,
                     branch_name=info.branch_name, worktree_path=info.worktree_path,
                     dependencies=list(dependencies), tags={"base_head": info.start_commit})
    return task, shas


def _merge_all(repo, tasks, integration="cherry-pick"):
    manager = MergeManager(repo, "main", integration=integration)
    return manager, [manager.attempt_merge(t) for t in manager.merge_queue(tasks)]


def test_each_commit_is_replayed_without_a_merge_commit(repo):
    swarm = WorktreeManager(repo, "s1")
    one, shas = _task(repo, swarm, "one", [("a.txt", "a\n", "add a"), ("b.txt", "b\n", "add b")])
    two, _ = _task(repo, swarm, "two", [("c.txt", "c\n", "add c")])
    _, results = _merge_all(repo, [one, two])
    assert all(r.success for r in results), results
    assert _subjects(repo) == ["add c", "add b", "add a", "base"]
    assert _git(repo, "rev-list", "--merges", "main") == ""
    assert f"(cherry picked from commit {shas[0]})" in _git(repo, "log", "--format=%B", "main")
    assert one.status == two.status == SwarmStatus.MERGED


def test_merge_stays_the_default(repo):
    assert SwarmConfig().integration == load_config().integration == "merge"
    assert SwarmConfig().remove_failed_branches is load_config().remove_failed_branches is False
    one, _ = _task(repo, WorktreeManager(repo, "s1"), "one", [("a.txt", "a\n", "add a")])
    manager = MergeManager(repo, "main")
    assert manager.attempt_merge(one).success
    assert len(_git(repo, "rev-list", "--merges", "main").split()) == 1


def test_a_conflict_brings_in_none_of_the_tasks_commits(repo):
    swarm = WorktreeManager(repo, "s1")
    one, _ = _task(repo, swarm, "one", [("new.txt", "n\n", "add new"), ("README.md", "theirs\n", "edit readme")])
    before = _commit(repo, "README.md", "ours\n", "our readme")
    _, [result] = _merge_all(repo, [one])
    assert not result.success and result.conflict_files == ["README.md"]
    assert _git(repo, "rev-parse", "HEAD").strip() == before
    assert _git(repo, "status", "--porcelain") == ""
    assert one.status == SwarmStatus.NEEDS_REVIEW and _swarm_branches(repo)


def test_a_dependent_brings_only_its_own_commits(repo):
    swarm = WorktreeManager(repo, "s1")
    first, _ = _task(repo, swarm, "first", [("a.txt", "a\n", "add a")])
    other, _ = _task(repo, swarm, "other", [("o.txt", "o\n", "add o")])
    then, _ = _task(repo, swarm, "then", [("a.txt", "a2\n", "extend a")],
                    start_points=[first.branch_name, other.branch_name], dependencies=["first", "other"])
    _, results = _merge_all(repo, [then, first, other])
    assert all(r.success for r in results), results
    assert sorted(_subjects(repo)) == ["add a", "add o", "base", "extend a"]
    assert _git(repo, "rev-list", "--merges", "main") == ""


def test_a_dependent_waits_for_the_work_it_builds_on(repo):
    swarm = WorktreeManager(repo, "s1")
    first, _ = _task(repo, swarm, "first", [("README.md", "theirs\n", "edit readme")])
    then, _ = _task(repo, swarm, "then", [("b.txt", "b\n", "add b")],
                    start_points=[first.branch_name], dependencies=["first"])
    _commit(repo, "README.md", "ours\n", "our readme")
    _, results = _merge_all(repo, [first, then])
    assert [r.success for r in results] == [False, False]
    assert "builds on 'first'" in results[1].error
    assert not (repo / "b.txt").exists()
    assert then.status == SwarmStatus.DONE  # can go in once 'first' is settled


def test_a_commit_the_base_already_has_is_skipped(repo):
    swarm = WorktreeManager(repo, "s1")
    one, _ = _task(repo, swarm, "one", [("a.txt", "a\n", "add a"), ("b.txt", "b\n", "add b")])
    _commit(repo, "a.txt", "a\n", "same a")
    _, [result] = _merge_all(repo, [one])
    assert result.success, result.error
    assert _subjects(repo) == ["add b", "same a", "base"]


def test_an_agents_own_merge_commit_is_replayed(repo):
    swarm = WorktreeManager(repo, "s1")
    one, _ = _task(repo, swarm, "one", [("a.txt", "a\n", "add a")])
    wt = repo / ".swarm-worktrees/s1/one"
    _git(wt, "checkout", "-q", "-b", "side")
    _commit(wt, "s.txt", "s\n", "add s")
    _git(wt, "checkout", "-q", one.branch_name)
    _commit(wt, "b.txt", "b\n", "add b")
    _git(wt, "merge", "-q", "--no-edit", "side")
    _, [result] = _merge_all(repo, [one])
    assert result.success, result.error
    assert (repo / "s.txt").exists() and (repo / "b.txt").exists()
    assert _git(repo, "rev-list", "--merges", "main") == ""


@pytest.mark.parametrize("integration", ["merge", "cherry-pick"])
def test_a_merge_the_person_has_open_is_left_alone(repo, integration):
    one, _ = _task(repo, WorktreeManager(repo, "s1"), "one", [("a.txt", "a\n", "add a")])
    _git(repo, "checkout", "-q", "-b", "mine")
    _commit(repo, "README.md", "mine\n", "mine")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "README.md", "main\n", "main")
    _git(repo, "merge", "mine", check=False)
    (repo / "README.md").write_text("half resolved\n")
    result = MergeManager(repo, "main", integration=integration).attempt_merge(one)
    assert not result.success and "middle of a merge" in result.error
    assert (repo / "README.md").read_text() == "half resolved\n"
    assert (repo / ".git" / "MERGE_HEAD").exists()
    assert one.status == SwarmStatus.DONE


def test_uncommitted_edits_in_the_checkout_survive_a_refused_pick(repo):
    one, _ = _task(repo, WorktreeManager(repo, "s1"), "one",
                   [("a.txt", "a\n", "add a"), ("README.md", "theirs\n", "edit readme")])
    (repo / "README.md").write_text("not committed\n")
    before = _git(repo, "rev-parse", "HEAD")
    _, [result] = _merge_all(repo, [one])
    assert not result.success
    assert (repo / "README.md").read_text() == "not committed\n"
    assert _git(repo, "rev-parse", "HEAD") == before and not (repo / "a.txt").exists()


def test_cleanup_deletes_a_picked_branch_and_keeps_an_unpicked_one(repo):
    swarm = WorktreeManager(repo, "s1")
    one, _ = _task(repo, swarm, "one", [("a.txt", "a\n", "add a"), ("b.txt", "b\n", "add b")])
    two, _ = _task(repo, swarm, "two", [("c.txt", "c\n", "add c")])
    _merge_all(repo, [one])
    swarm.cleanup_all(delete_branches=True)
    assert swarm.kept_branches == _swarm_branches(repo) == ["swarm/s1/two"]


def test_cleanup_knows_a_pick_whose_surroundings_had_changed(repo):
    """The copy's diff differs from the original's, so only the line -x wrote tells."""
    lines = [f"line {n}\n" for n in range(1, 9)]
    _commit(repo, "list.txt", "".join(lines), "a list")
    swarm = WorktreeManager(repo, "s1")
    one, _ = _task(repo, swarm, "one", [("list.txt", "".join(lines[:4] + ["new\n"] + lines[4:]), "add a line")])
    _commit(repo, "list.txt", "".join(lines[:2] + ["changed\n"] + lines[3:]), "change a line near it")
    _, [result] = _merge_all(repo, [one])
    assert result.success, result.error
    assert _git(repo, "cherry", "main", one.branch_name).startswith("+")
    swarm.cleanup_all(delete_branches=True)
    assert _swarm_branches(repo) == []


# ---- failed branches ------------------------------------------------------------

def _failed(repo, swarm_id="s1"):
    """A failed task that left a commit, edits, new files and a binary file."""
    swarm = WorktreeManager(repo, swarm_id)
    swarm.create("broken")
    wt = repo / ".swarm-worktrees" / swarm_id / "broken"
    _commit(wt, "half.txt", "half\n", "half the work\n\nand why")
    (wt / "README.md").write_text("edited, not committed\n")
    (wt / "a name with spaces.txt").write_text("new\n")
    (wt / "data.bin").write_bytes(bytes(range(256)))
    (wt / ".swarm-agent.log").write_text("why it stopped\n")
    (wt / "build").mkdir()
    (wt / "build" / "out.o").write_text("ignored\n")
    return swarm, wt


def test_a_failed_branch_is_removed_and_its_patch_gives_the_work_back(repo):
    swarm, wt = _failed(repo)
    start = _git(repo, "rev-parse", "HEAD").strip()
    record = swarm.retire_failed("broken", "failed", "crashed")
    assert _swarm_branches(repo) == [] and not wt.exists()
    assert "broken" not in _git(repo, "worktree", "list")
    assert _git(repo, "status", "--porcelain") == ""
    assert record["start_commit"] == start and record["error"] == "crashed"
    assert record["commits"][0]["message"] == "half the work\n\nand why"
    assert sorted(record["files"]) == ["README.md", "a name with spaces.txt", "data.bin", "half.txt"]
    assert record["ignored_files_not_saved"] == ["build/"]
    assert swarm.read_saved("broken", ".log") == "why it stopped\n"

    _git(repo, "apply", str(swarm.saved_file("broken", ".patch")))
    assert (repo / "half.txt").read_text() == "half\n"
    assert (repo / "README.md").read_text() == "edited, not committed\n"
    assert (repo / "a name with spaces.txt").exists()
    assert (repo / "data.bin").read_bytes() == bytes(range(256))


def test_a_persons_git_settings_do_not_change_the_patch(repo):
    for key, value in (("diff.noprefix", "true"), ("diff.context", "0"), ("color.ui", "always"),
                       ("apply.whitespace", "fix"), ("diff.renames", "copies")):
        _git(repo, "config", key, value)
    swarm, wt = _failed(repo)
    (wt / "trailing.txt").write_text("space at the end \n")
    assert swarm.retire_failed("broken", "failed")
    assert "trailing.txt" in swarm.read_saved("broken", ".patch")


def test_work_that_cannot_be_saved_exactly_keeps_its_branch(repo):
    swarm, wt = _failed(repo)
    _git(wt, "checkout", "-q", "--detach")
    _commit(wt, "loose.txt", "x\n", "a commit off the branch")
    assert swarm.retire_failed("broken", "failed") is None
    assert swarm.kept_branches == _swarm_branches(repo) == ["swarm/s1/broken"]
    assert (wt / "README.md").read_text() == "edited, not committed\n" and (wt / "loose.txt").exists()


def _record_result(repo, status, launched_with=False):
    (repo / ".swarm-worktrees/s1/result.json").write_text(json.dumps({
        "remove_failed_branches": launched_with,
        "tasks": [{"id": "broken", "status": status, "branch_name": "swarm/s1/broken", "tags": {}}]}))


@pytest.mark.parametrize("status,asked,launched_with,removed", [
    ("failed", None, False, False),     # stock: kept and named, as before
    ("failed", True, False, True),
    ("timed_out", None, True, True),
    ("failed", False, True, False),
    ("needs_review", True, True, False),  # a person has not looked at it yet
    ("cancelled", True, True, False),
])
def test_cleanup_removes_only_failed_branches_and_only_when_asked(repo, status, asked, launched_with, removed):
    _failed(repo)
    _record_result(repo, status, launched_with)
    swarm = WorktreeManager.load_existing(repo, "s1")
    swarm.cleanup_all(delete_branches=True, remove_failed=asked)
    saved = repo / ".swarm-worktrees/s1/.failed-work/broken.patch"
    assert (_swarm_branches(repo) == []) is removed
    assert saved.exists() is removed
    if removed:
        [task] = json.loads((repo / ".swarm-worktrees/s1/result.json").read_text())["tasks"]
        assert task["branch_name"] is None and task["tags"]["saved_work"] == ".swarm-worktrees/s1/.failed-work"
    else:
        assert swarm.kept_branches == ["swarm/s1/broken"]


def test_cleanup_leaves_the_worktree_of_work_it_could_not_save(repo):
    _, wt = _failed(repo)
    _git(wt, "checkout", "-q", "--detach")
    _commit(wt, "loose.txt", "x\n", "a commit off the branch")
    _record_result(repo, "failed")
    swarm = WorktreeManager.load_existing(repo, "s1")
    swarm.cleanup_all(delete_branches=True, remove_failed=True)
    assert (wt / "loose.txt").exists() and swarm.kept_branches == ["swarm/s1/broken"]


def test_later_cleanups_keep_saved_work_until_told_to_discard_it(repo):
    swarm, _ = _failed(repo)
    swarm.retire_failed("broken", "failed")
    patch = swarm.saved_file("broken", ".patch")
    WorktreeManager.load_existing(repo, "s1").cleanup_all(delete_branches=True)
    assert patch.exists()
    assert remove_all_swarms(repo) == [".swarm-worktrees/s1/.failed-work"]
    assert patch.exists()
    WorktreeManager.load_existing(repo, "s1").cleanup_all(discard_unmerged=True)
    assert not patch.exists()
    assert remove_all_swarms(repo) == [] and not (repo / ".swarm-worktrees").exists()


# ---- a whole run ----------------------------------------------------------------

PLAN = """# Swarm Plan: test

## Task: First
- depends_on: none

Add first.txt.

## Task: Then
- depends_on: First

Add then.txt.

## Task: Broken
- depends_on: none

Crash half way.
"""

AGENT = """#!/bin/bash
c() { git add -- "$1" && git commit -q -m "$2"; }
case "$(basename "$PWD")" in
  first) echo 1 > first.txt; c first.txt "add first" ;;
  then) test -f first.txt || exit 3; echo 2 > then.txt; c then.txt "add then" ;;
  broken) n=$(ls half-*.txt 2>/dev/null | wc -l); echo x > "half-$n.txt"; c "half-$n.txt" "half $n"
          echo loose > loose.txt; echo "it broke"; exit 1 ;;
esac
"""


@pytest.fixture
def run(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(orch, "POLL_INTERVAL", 0.2)
    monkeypatch.setattr(orch, "_spawn_freeze_guard_block_reason", lambda: None)

    class _Healthy:
        def is_healthy(self):
            return True

        def get_system_stats(self):
            return {}

    monkeypatch.setattr(orch, "get_resource_monitor", lambda: _Healthy())
    monkeypatch.setattr(orch.SwarmOrchestrator, "_emit_event", lambda self, *a, **k: None)
    agent = tmp_path / "agent"
    agent.write_text(AGENT)
    agent.chmod(0o755)
    (tmp_path / "plan.md").write_text(PLAN)

    def go(**launch):
        config = SwarmConfig(
            max_concurrent_agents=2, enable_diagnostic_agent=False,
            backends={"claude": BackendConfig(name="claude", command=str(agent), args=[],
                                             requires_internet=False, priority=1)})
        o = orch.SwarmOrchestrator(repo, config)
        o.max_retries = 1
        return o, {t.id: t for t in o.launch(tmp_path / "plan.md", **launch).tasks}

    return go


def test_a_run_picks_what_succeeded_and_leaves_no_trace_of_what_failed(repo, run):
    o, tasks = run(auto_merge=True, integration="cherry-pick", remove_failed_branches=True)
    assert {i: t.status.value for i, t in tasks.items()} == {
        "first": "merged", "then": "merged", "broken": "failed"}
    assert _subjects(repo) == ["add then", "add first", "base"]
    assert _swarm_branches(repo) == [f"swarm/{o.swarm_id}/first", f"swarm/{o.swarm_id}/then"]
    assert "broken" not in _git(repo, "worktree", "list")
    assert tasks["broken"].tags["saved_work"] == f".swarm-worktrees/{o.swarm_id}/.failed-work"
    # Both attempts are in the patch, and the page's diff and log still answer.
    diff = o.get_task_diff("broken")
    assert "half-0.txt" in diff and "half-1.txt" in diff and "loose.txt" in diff
    assert "it broke" in o.get_task_logs("broken")

    WorktreeManager.load_existing(repo, o.swarm_id).cleanup_all(delete_branches=True)
    assert _swarm_branches(repo) == []


def test_what_a_crashed_attempt_committed_is_picked_with_the_retry(repo, run, tmp_path):
    (tmp_path / "plan.md").write_text("# Swarm Plan: t\n\n## Task: Flaky\n- depends_on: none\n\nTwo files.\n")
    (tmp_path / "agent").write_text("""#!/bin/bash
if [ -f one.txt ]; then echo 2 > two.txt; git add two.txt; git commit -q -m "add two"; exit 0; fi
echo 1 > one.txt; git add one.txt; git commit -q -m "add one"; exit 1
""")
    o, tasks = run(auto_merge=True, integration="cherry-pick")
    assert tasks["flaky"].status == SwarmStatus.MERGED
    assert _subjects(repo) == ["add two", "add one", "base"]
    WorktreeManager.load_existing(repo, o.swarm_id).cleanup_all(delete_branches=True)
    assert _swarm_branches(repo) == []


def test_a_stock_run_keeps_the_failed_branch(repo, run):
    o, tasks = run(auto_merge=True)
    assert tasks["broken"].status == SwarmStatus.FAILED
    assert tasks["broken"].branch_name in _swarm_branches(repo)
    assert not (o.worktree_mgr.swarm_dir / ".failed-work").exists()
    assert len(_git(repo, "rev-list", "--merges", "main").split()) == 2


def test_the_service_takes_both_choices(repo, run, monkeypatch):
    o, _ = run(auto_merge=False)
    secret = {"X-Swarm-Internal-Token": "s"}
    monkeypatch.setattr(app_module, "_internal_secret", "s")
    monkeypatch.setattr(app_module, "_config", o.config, raising=False)
    monkeypatch.setattr(app_module, "_active_orchestrators", {o.swarm_id: o})
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8210", headers=secret)
    assert client.post("/swarm/merge", json={"swarm_id": o.swarm_id, "integration": "rebase"}).status_code == 422
    # The pre-merge tests need pytest in the agent's checkout; none cover these files.
    merged = client.post("/swarm/merge", json={"swarm_id": o.swarm_id, "integration": "cherry-pick"}).json()
    assert merged["merged"] == 2 and merged["integration"] == "cherry-pick"
    assert _git(repo, "rev-list", "--merges", "main") == ""
    saved = json.loads((repo / ".swarm-worktrees" / o.swarm_id / "result.json").read_text())
    assert "2 merged" in saved["summary"]
    cleaned = client.post("/swarm/cleanup", json={
        "swarm_id": o.swarm_id, "delete_branches": True, "remove_failed": True}).json()
    assert cleaned["branches_kept"] == [] and cleaned["failed_removed"] == [f"swarm/{o.swarm_id}/broken"]
    assert _swarm_branches(repo) == []
    # The service no longer tracks the run; its record still answers.
    monkeypatch.setattr(app_module, "_get_default_repo", lambda: repo)
    assert "half-0.txt" in client.get(f"/swarm/{o.swarm_id}/diff/broken").json()["diff"]
    assert "it broke" in client.get(f"/swarm/{o.swarm_id}/logs/broken").json()["logs"]
