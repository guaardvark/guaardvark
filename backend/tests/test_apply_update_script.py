"""scripts/apply_update.py on a throwaway checkout. start.sh, the health wait,
pg_dump and the backend's busy answer are replaced; git and the signature
check are real."""

import importlib.util
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from backend.tests.updater_fixtures import git, needs_ssh_signing

pytestmark = needs_ssh_signing
# The `origin` fixture: a throwaway signed repository.
pytest_plugins = ["backend.tests.updater_fixtures"]

REPO_ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = "refs/guaardvark-update/candidate"


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("apply_update_under_test", REPO_ROOT / "scripts" / "apply_update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        module, "dump_database",
        lambda url, dest: dest.parent.mkdir(parents=True, exist_ok=True) or dest.write_text("dump"),
    )
    monkeypatch.setattr(module, "running_work", lambda port: [])
    monkeypatch.setattr(module, "run_start", lambda root, log: 0)
    monkeypatch.setattr(module, "wait_for_version", lambda port, version, timeout: True)
    yield module
    sys.modules.pop("guaardvark_release_verify", None)


def _install(origin, tmp_path, tag="v3.9.0"):
    """A 3.8.0 checkout carrying the real verifier, with ``tag`` fetched and a job written."""
    checkout = origin.clone(tmp_path / "install")
    target = checkout / "backend" / "utils"
    target.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "backend" / "utils" / "release_verify.py", target)
    (checkout / ".git" / "info" / "exclude").write_text("backend/\n")
    git(checkout, "-c", "protocol.file.allow=always", "fetch", "-q", "--depth", "1", "--no-tags",
        origin.url, f"+refs/tags/{tag}:{CANDIDATE}")
    job = {
        "tag": tag, "version": tag[1:], "candidate_ref": CANDIDATE,
        "tag_sha": git(checkout, "rev-parse", CANDIDATE),
        "commit": git(checkout, "rev-parse", CANDIDATE + "^{commit}"),
        "from_version": "3.8.0", "from_sha": git(checkout, "rev-parse", "HEAD"), "from_branch": "main",
        "port": 1, "started_ts": time.time(),
    }
    _write_job(checkout, job)
    return checkout, job


def _write_job(checkout, job):
    state = checkout / "data" / "updater"
    state.mkdir(parents=True, exist_ok=True)
    (state / "job.json").write_text(json.dumps(job))


def _journal(checkout):
    return json.loads((checkout / "data" / "updater" / "journal.json").read_text())


def _steps(checkout):
    return [entry["step"] for entry in _journal(checkout)["steps"]]


def test_a_verified_release_is_installed_and_recorded(origin, tmp_path, script):
    checkout, job = _install(origin, tmp_path)
    assert script.apply(checkout) == 0
    journal = _journal(checkout)
    assert journal["outcome"] == "updated"
    assert _steps(checkout) == ["verify", "backup", "idle", "stash", "switch", "restart", "health", "done"]
    assert (checkout / "VERSION").read_text().strip() == "3.9.0"
    assert git(checkout, "rev-parse", "HEAD") == job["commit"]
    assert Path(journal["backup_path"]).is_file()
    assert git(checkout, "rev-parse", "refs/tags/v3.9.0") == job["tag_sha"]
    assert git(checkout, "rev-parse", "-q", "--verify", CANDIDATE, check=False) == ""


def test_tracked_edits_are_stashed_and_listed(origin, tmp_path, script):
    checkout, _job = _install(origin, tmp_path)
    (checkout / ".gitignore").write_text("data/\nlogs/\nmine\n")
    assert script.apply(checkout) == 0
    journal = _journal(checkout)
    assert journal["stashed_files"] == [".gitignore"]
    assert "git stash pop" in journal["message"]
    assert git(checkout, "stash", "list").count("guaardvark update 3.8.0 to 3.9.0") == 1


def test_a_release_that_does_not_start_is_rolled_back(origin, tmp_path, script, monkeypatch):
    checkout, job = _install(origin, tmp_path)
    (checkout / ".gitignore").write_text("data/\nlogs/\nmine\n")
    codes = iter([1, 0])
    monkeypatch.setattr(script, "run_start", lambda root, log: next(codes))
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert journal["outcome"] == "rolled_back"
    assert "went back to 3.8.0" in journal["message"]
    assert _steps(checkout)[-2:] == ["restart", "rollback"]
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert "mine" in (checkout / ".gitignore").read_text()
    assert git(checkout, "stash", "list") == ""


def test_a_version_that_never_answers_is_rolled_back(origin, tmp_path, script, monkeypatch):
    checkout, job = _install(origin, tmp_path)
    monkeypatch.setattr(script, "wait_for_version", lambda port, version, timeout: version == "3.8.0")
    assert script.apply(checkout) == 1
    assert _journal(checkout)["outcome"] == "rolled_back"
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]


def _release_with_new_files(origin):
    """v3.10.0 adds files that a 3.8.0 checkout does not track."""
    origin.release("3.10.0", files={"api/new.py": "release\n", "tools/run": "release\n", "other.py": "release\n"})


def _copy_newer_files_over(checkout):
    """What unpacking a release zip or a sync leaves: newer files, the old commit."""
    (checkout / "VERSION").write_text("3.9.5\n")
    (checkout / "api").mkdir()
    (checkout / "api" / "new.py").write_text("copied in\n")


def test_untracked_files_the_release_also_has_do_not_stop_it(origin, tmp_path, script):
    _release_with_new_files(origin)
    checkout, _job = _install(origin, tmp_path, tag="v3.10.0")
    (checkout / "api").mkdir()
    (checkout / "api" / "new.py").write_text("mine\n")
    (checkout / "api" / "unrelated.py").write_text("mine\n")
    assert script.apply(checkout) == 0
    journal = _journal(checkout)
    assert (checkout / "api" / "new.py").read_text() == "release\n"
    assert (checkout / "api" / "unrelated.py").read_text() == "mine\n"
    assert journal["moved_files"] == ["api/new.py"]
    assert (Path(journal["moved_to"]) / "api" / "new.py").read_text() == "mine\n"
    assert "api/new.py" in journal["message"] and journal["moved_to"] in journal["message"]


def test_an_ignored_file_the_release_also_has_is_kept(origin, tmp_path, script):
    _release_with_new_files(origin)
    checkout, _job = _install(origin, tmp_path, tag="v3.10.0")
    with open(checkout / ".git" / "info" / "exclude", "a") as exclude:
        exclude.write("other.py\n")
    (checkout / "other.py").write_text("mine\n")
    assert script.apply(checkout) == 0
    assert (Path(_journal(checkout)["moved_to"]) / "other.py").read_text() == "mine\n"


def test_a_link_where_the_release_has_a_folder_is_moved_not_followed(origin, tmp_path, script):
    _release_with_new_files(origin)
    checkout, _job = _install(origin, tmp_path, tag="v3.10.0")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "run").write_text("mine\n")
    (checkout / "tools").symlink_to(elsewhere)
    assert script.apply(checkout) == 0
    assert _journal(checkout)["moved_files"] == ["tools"]
    assert (elsewhere / "run").read_text() == "mine\n"
    assert not (checkout / "tools").is_symlink()


def test_files_copied_over_an_older_checkout_are_not_called_edits(origin, tmp_path, script):
    _release_with_new_files(origin)
    checkout, _job = _install(origin, tmp_path, tag="v3.10.0")
    _copy_newer_files_over(checkout)
    assert script.apply(checkout) == 0
    journal = _journal(checkout)
    assert (checkout / "VERSION").read_text().strip() == "3.10.0"
    assert git(checkout, "status", "--porcelain") == ""
    # git stash pop would lay the earlier version's files over the new one.
    assert journal["stashed_files"] == []
    assert "git stash pop" not in journal["message"]
    assert journal["stash"][:12] in journal["message"]


def test_a_refused_switch_puts_everything_back_and_says_so(origin, tmp_path, script, monkeypatch):
    _release_with_new_files(origin)
    checkout, job = _install(origin, tmp_path, tag="v3.10.0")
    _copy_newer_files_over(checkout)
    real = script._must_git

    def refuse(root, *args):
        if args[0] == "checkout":
            raise script.StepFailed("git checkout --detach failed: refused")
        return real(root, *args)

    monkeypatch.setattr(script, "_must_git", refuse)
    before = git(checkout, "status", "--porcelain")
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert git(checkout, "status", "--porcelain") == before
    assert (checkout / "api" / "new.py").read_text() == "copied in\n"
    assert git(checkout, "stash", "list") == ""
    assert journal["stashed_files"] == [] and journal["moved_files"] == []
    assert "Nothing was changed" in journal["message"]


def test_edits_that_cannot_be_put_back_are_reported(origin, tmp_path, script, monkeypatch):
    checkout, _job = _install(origin, tmp_path)
    (checkout / ".gitignore").write_text("data/\nlogs/\nmine\n")
    real = script._must_git

    def refuse(root, *args):
        if args[0] == "checkout":
            raise script.StepFailed("refused")
        return real(root, *args)

    monkeypatch.setattr(script, "_must_git", refuse)
    monkeypatch.setattr(script, "restore_stash", lambda root, sha: False)
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert journal["stashed_files"] == [".gitignore"]
    assert "Nothing was changed" not in journal["message"]
    assert "git stash apply" in journal["message"]


def test_a_rollback_brings_the_moved_files_back(origin, tmp_path, script, monkeypatch):
    _release_with_new_files(origin)
    checkout, job = _install(origin, tmp_path, tag="v3.10.0")
    _copy_newer_files_over(checkout)
    codes = iter([1, 0])
    monkeypatch.setattr(script, "run_start", lambda root, log: next(codes))
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert journal["outcome"] == "rolled_back"
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]
    assert (checkout / "VERSION").read_text().strip() == "3.9.5"
    assert (checkout / "api" / "new.py").read_text() == "copied in\n"
    assert not (checkout / "other.py").exists()
    assert journal["stashed_files"] == [] and journal["moved_files"] == []


def test_a_rollback_survives_files_the_start_changed(origin, tmp_path, script, monkeypatch):
    """npm install rewrites package-lock.json, for one."""
    _release_with_new_files(origin)
    checkout, job = _install(origin, tmp_path, tag="v3.10.0")
    _copy_newer_files_over(checkout)
    codes = iter([1, 0])

    def start(root, log):
        code = next(codes)
        if code:
            (root / "VERSION").write_text("touched\n")
            (root / "other.py").write_text("touched\n")
        return code

    monkeypatch.setattr(script, "run_start", start)
    assert script.apply(checkout) == 1
    assert _journal(checkout)["outcome"] == "rolled_back"
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]
    assert (checkout / "VERSION").read_text().strip() == "3.9.5"
    assert (checkout / "api" / "new.py").read_text() == "copied in\n"


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root can write anywhere")
@pytest.mark.parametrize("edited", [True, False])
def test_a_folder_that_cannot_be_written_stops_it_before_anything_moves(origin, tmp_path, script, edited):
    origin.release("3.9.8", files={"locked/a.py": "old\n", "free.py": "old\n"})
    origin.release("3.10.0", files={"locked/a.py": "release\n"})
    checkout = origin.clone(tmp_path / "locked-install", tag="v3.9.8")
    source, _ = _install(origin, tmp_path, tag="v3.10.0")
    shutil.copytree(source / "backend", checkout / "backend")
    (checkout / ".git" / "info" / "exclude").write_text("backend/\n")
    git(checkout, "-c", "protocol.file.allow=always", "fetch", "-q", "--no-tags", origin.url,
        f"+refs/tags/v3.10.0:{CANDIDATE}")
    _write_job(checkout, {
        "tag": "v3.10.0", "version": "3.10.0", "candidate_ref": CANDIDATE,
        "tag_sha": git(checkout, "rev-parse", CANDIDATE), "commit": git(checkout, "rev-parse", CANDIDATE + "^{commit}"),
        "from_version": "3.9.8", "from_sha": git(checkout, "rev-parse", "HEAD"), "from_branch": "main",
        "port": 1, "started_ts": time.time(),
    })
    if edited:
        (checkout / "free.py").write_text("mine\n")
    (checkout / "locked").chmod(0o555)
    try:
        assert script.apply(checkout) == 1
    finally:
        (checkout / "locked").chmod(0o755)
    journal = _journal(checkout)
    assert "locked" in journal["message"] and "Nothing was changed" in journal["message"]
    assert (checkout / "free.py").read_text() == ("mine\n" if edited else "old\n")
    assert git(checkout, "stash", "list") == ""


def test_a_stash_that_fails_half_way_is_put_back(origin, tmp_path, script, monkeypatch):
    checkout, _job = _install(origin, tmp_path)
    (checkout / ".gitignore").write_text("data/\nlogs/\nmine\n")
    (checkout / "VERSION").write_text("mine\n")
    real = script._git

    def half(root, *args, **kwargs):
        done = real(root, *args, **kwargs)
        if args[:2] == ("stash", "push"):
            (root / "VERSION").write_text("mine\n")  # the file it could not revert
            done.returncode = 1
        return done

    monkeypatch.setattr(script, "_git", half)
    assert script.apply(checkout) == 1
    assert (checkout / ".gitignore").read_text() == "data/\nlogs/\nmine\n"
    assert (checkout / "VERSION").read_text() == "mine\n"
    assert git(checkout, "stash", "list") == ""


def test_a_move_that_fails_half_way_is_undone(origin, tmp_path, script, monkeypatch):
    _release_with_new_files(origin)
    checkout, _job = _install(origin, tmp_path, tag="v3.10.0")
    _copy_newer_files_over(checkout)
    (checkout / "other.py").write_text("copied in\n")
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        return real(source, target)

    monkeypatch.setattr(script.os, "rename", rename)
    before = git(checkout, "status", "--porcelain")
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert git(checkout, "status", "--porcelain") == before
    assert journal["outcome"] == "failed" and journal["moved_files"] == []
    assert "Nothing was changed" in journal["message"]


def test_a_switch_that_left_old_files_is_not_called_updated(origin, tmp_path, script, monkeypatch):
    checkout, job = _install(origin, tmp_path)
    real = script._must_git

    def partial(root, *args):
        out = real(root, *args)
        if args[0] == "checkout":
            (root / "VERSION").write_text("3.8.0\n")
        return out

    monkeypatch.setattr(script, "_must_git", partial)
    assert script.apply(checkout) == 1
    assert _journal(checkout)["outcome"] == "rolled_back"
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]


def test_a_job_naming_another_commit_changes_nothing(origin, tmp_path, script):
    checkout, job = _install(origin, tmp_path)
    _write_job(checkout, {**job, "commit": job["from_sha"]})
    assert script.apply(checkout) == 1
    journal = _journal(checkout)
    assert journal["outcome"] == "failed" and "Nothing was changed" in journal["message"]
    assert _steps(checkout) == ["verify"]
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]


def test_a_tag_signed_by_another_key_is_refused_again_here(origin, tmp_path, script):
    origin.release("3.10.0", key=origin.other_key)
    checkout, job = _install(origin, tmp_path, tag="v3.10.0")
    assert script.apply(checkout) == 1
    assert _steps(checkout) == ["verify"]
    assert (checkout / "VERSION").read_text().strip() == "3.8.0"


def test_a_failed_backup_stops_before_the_switch(origin, tmp_path, script, monkeypatch):
    checkout, job = _install(origin, tmp_path)

    def fail(url, dest):
        raise script.StepFailed("the database backup failed: no space")

    monkeypatch.setattr(script, "dump_database", fail)
    assert script.apply(checkout) == 1
    assert _steps(checkout) == ["verify", "backup"]
    assert "no space" in _journal(checkout)["message"]
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]


def test_work_that_started_meanwhile_stops_before_the_switch(origin, tmp_path, script, monkeypatch):
    checkout, job = _install(origin, tmp_path)
    monkeypatch.setattr(script, "running_work", lambda port: ["video_render on the GPU"])
    assert script.apply(checkout) == 1
    assert _steps(checkout) == ["verify", "backup", "idle"]
    assert "video_render on the GPU" in _journal(checkout)["message"]
    assert git(checkout, "rev-parse", "HEAD") == job["from_sha"]


def test_database_parameters_decode_the_url():
    spec = importlib.util.spec_from_file_location("apply_update_params", REPO_ROOT / "scripts" / "apply_update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    params = module.database_parameters("postgresql+psycopg2://us%40er:p%2Fw@db.local:5544/guaardvark")
    assert params == {"host": "db.local", "port": "5544", "user": "us@er", "password": "p/w", "dbname": "guaardvark"}
    params = module.database_parameters("postgresql://me@/db?host=/run/postgresql&port=5433")
    assert params == {"host": "/run/postgresql", "port": "5433", "user": "me", "password": "", "dbname": "db"}
    with pytest.raises(module.StepFailed):
        module.database_parameters("sqlite:///x.db")


def test_pg_dump_gets_the_password_in_the_environment_only(tmp_path):
    spec = importlib.util.spec_from_file_location("apply_update_dump", REPO_ROOT / "scripts" / "apply_update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    class Done:
        returncode = 0
        stdout = "1; 0 0 TABLE public t owner"
        stderr = ""

    def run(argv, **kwargs):
        calls.append((argv, kwargs.get("env") or {}))
        return Done()

    module.dump_database("postgresql://u:secret@localhost:5432/db", tmp_path / "d" / "x.dump", run=run)
    argv, env = calls[0]
    assert argv[0] == "pg_dump" and "secret" not in " ".join(argv)
    assert env["PGPASSWORD"] == "secret"
    assert calls[1][0][:2] == ["pg_restore", "--list"]
