#!/usr/bin/env python3
"""Install the release the updater verified, restart, and go back if it fails.

    apply_update.py <checkout>

The backend starts this as a detached process (backend/services/update_service.py)
after its own checks, and writes what to install to data/updater/job.json. The
job names a tag that is already fetched into the checkout; nothing here uses
the network. The steps, each written to data/updater/journal.json before it
starts:

    verify    the fetched tag again, against the installed release keys
    backup    pg_dump of the database into data/updater/backups/
    idle      ask the running backend once more that no job is in flight
    stash     check that every folder the release changes can be written, then
              set tracked-file edits aside in a git stash, and move files git
              does not track out of the way where the release has the same path
              (data/updater/set-aside/), and list both
    switch    git checkout --detach <release commit>
    restart   start.sh (it stops the running services, installs changed
              dependencies, syncs the schema and rebuilds the interface)
    health    wait for /api/health to report the new version

A failure before ``switch`` leaves the install as it was. A failure after it
switches back to the recorded commit or branch, puts both back and runs
start.sh again; the journal then says ``rolled_back`` and why. The database
dump is kept for a manual restore and is never restored automatically: the
schema sync only adds, so the previous version runs on the newer schema.

Standard library only: it runs outside the backend, with whatever Python
started it, and keeps running while the code under it is replaced.
"""

from __future__ import annotations

import errno
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    import fcntl
except ImportError:  # not POSIX: one update at a time is then not enforced here
    fcntl = None

STATE_DIR = Path("data") / "updater"
# start.sh on a release that changed dependencies installs packages and
# rebuilds the interface; an hour covers a slow link and a slow disk.
START_TIMEOUT_S = int(os.environ.get("GUAARDVARK_UPDATE_START_TIMEOUT_S", "3600"))
HEALTH_TIMEOUT_S = int(os.environ.get("GUAARDVARK_UPDATE_HEALTH_TIMEOUT_S", "600"))
HEALTH_POLL_S = 3
DUMP_TIMEOUT_S = 1800
DATABASE_URL_ENV = "GUAARDVARK_UPDATE_DATABASE_URL"


class StepFailed(Exception):
    pass


def _load_release_verify(root: Path):
    """The installed verifier, loaded by path so that no backend package is imported."""
    path = root / "backend" / "utils" / "release_verify.py"
    spec = importlib.util.spec_from_file_location("guaardvark_release_verify", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Journal:
    def __init__(self, path: Path, started_ts: float):
        self.path = path
        self.data = {"pid": os.getpid(), "started_ts": started_ts, "steps": []}

    def write(self, **changes) -> None:
        self.data.update(changes)
        self.data["ts"] = time.time()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def step(self, name: str) -> None:
        self.data["steps"].append({"step": name, "ts": time.time()})
        self.write(step=name)


def _git(root: Path, *args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, check=False
    )


def _must_git(root: Path, *args: str) -> str:
    done = _git(root, *args)
    if done.returncode != 0:
        raise StepFailed(f"git {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()[:400]}")
    return done.stdout.strip()


def database_parameters(url: str) -> dict:
    """host, port, user, password and dbname of a PostgreSQL URL."""
    parts = urlsplit(url)
    if not parts.scheme.startswith("postgres"):
        raise StepFailed("the database is not PostgreSQL, so it could not be backed up before the update")
    options = parse_qs(parts.query)  # ?host= names a socket folder
    return {
        "host": options.get("host", [""])[0] or unquote(parts.hostname or "") or "localhost",
        "port": options.get("port", [""])[0] or str(parts.port or 5432),
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "dbname": unquote(parts.path.lstrip("/")),
    }


def dump_database(url: str, dest: Path, run=subprocess.run) -> None:
    params = database_parameters(url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PGPASSWORD"] = params["password"]
    try:
        done = run(
            ["pg_dump", "-h", params["host"], "-p", params["port"], "-U", params["user"],
             "--no-owner", "--no-acl", "-F", "c", "-f", str(dest), params["dbname"]],
            env=env, capture_output=True, text=True, timeout=DUMP_TIMEOUT_S, check=False,
        )
    except FileNotFoundError as exc:
        raise StepFailed("pg_dump is not installed, so the database could not be backed up") from exc
    except subprocess.TimeoutExpired as exc:
        raise StepFailed("the database backup took too long and was stopped") from exc
    if done.returncode != 0:
        raise StepFailed(f"the database backup failed: {(done.stderr or '').strip()[:300]}")
    try:
        listed = run(["pg_restore", "--list", str(dest)], capture_output=True, text=True, timeout=300, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise StepFailed("the database backup could not be read back") from exc
    if listed.returncode != 0 or " TABLE " not in listed.stdout:
        raise StepFailed("the database backup could not be read back")


def _api(port: int, path: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def running_work(port: int) -> list:
    try:
        return list((_api(port, "/api/update/running", 15.0).get("data") or {}).get("running") or [])
    except (OSError, ValueError, urllib.error.URLError):
        # A backend that no longer answers has nothing left to interrupt.
        return []


def wait_for_version(port: int, version: str, timeout_s: int, sleep=time.sleep) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if str(_api(port, "/api/health").get("version") or "") == version:
                return True
        except (OSError, ValueError, urllib.error.URLError):
            pass
        sleep(HEALTH_POLL_S)
    return False


def run_start(root: Path, log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n[{time.strftime('%H:%M:%S')}] update: running start.sh\n")
        log.flush()
        try:
            return subprocess.run(
                ["bash", str(root / "start.sh")],
                cwd=str(root), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                timeout=START_TIMEOUT_S, check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            log.write("update: start.sh did not finish in time\n")
            return 124


def stash_edits(root: Path, label: str) -> tuple:
    """Set tracked-file edits aside. Returns (stash commit or None, files)."""
    # Not through _must_git: stripping the output would eat the first line's status column.
    status = _git(root, "status", "--porcelain", "--untracked-files=no").stdout
    files = [line[3:] for line in status.splitlines() if len(line) > 3]
    if not files:
        return None, []
    _must_git(root, "stash", "push", "-m", label)
    return _must_git(root, "rev-parse", "stash@{0}"), files


def restore_stash(root: Path, stash_sha: str) -> bool:
    if _git(root, "rev-parse", "stash@{0}").stdout.strip() == stash_sha:
        return _git(root, "stash", "pop").returncode == 0
    return _git(root, "stash", "apply", stash_sha).returncode == 0


def files_in_the_way(root: Path, commit: str) -> list:
    """Paths on disk that git does not track and the release needs for its own files.

    git refuses to switch over an untracked file and silently overwrites an
    ignored one. Both happen on an install whose files are newer than its
    commit, as after a release zip was unpacked over it.
    """
    tracked = {path for path in _git(root, "ls-files", "-z").stdout.split("\0") if path}
    # On a disk that ignores case, a renamed file is found under its old name.
    folded = {path.casefold() for path in tracked}
    listed = _git(root, "ls-tree", "-r", "-z", "--name-only", commit)
    if listed.returncode != 0:
        raise StepFailed("the files of the release could not be listed")
    found = set()
    for path in listed.stdout.split("\0"):
        if not path or path.casefold() in folded:
            continue
        parts = path.split("/")
        for depth in range(1, len(parts) + 1):
            part = "/".join(parts[:depth])
            here = root / part
            if not os.path.lexists(here):
                break
            if depth < len(parts) and here.is_dir() and not here.is_symlink():
                continue
            holds_tracked = any(name.startswith(part + "/") for name in tracked) if here.is_dir() else False
            if part.casefold() not in folded and not holds_tracked:
                found.add(part)
            break
    return sorted(found)


def unwritable_folders(root: Path, commit: str) -> list:
    """Folders the switch has to write in and cannot.

    git reports success after a switch that left files in such a folder at
    their old version, so this is asked before anything is touched.
    """
    paths = set()
    for against in (["HEAD"], ["HEAD", commit]):  # the edits to set aside, then the release
        listed = _git(root, "diff", "--name-only", "--no-renames", "-z", *against)
        if listed.returncode != 0:
            raise StepFailed("the files the release changes could not be listed")
        paths.update(path for path in listed.stdout.split("\0") if path)
    folders = set()
    for path in paths:
        folder = (root / path).parent
        while not folder.is_dir():
            folder = folder.parent
        folders.add(folder)
    return sorted(
        str(folder.relative_to(root)) for folder in folders if not os.access(folder, os.W_OK | os.X_OK)
    )


def move_files(paths: list, source: Path, dest: Path) -> list:
    """Move ``paths`` from one root to another; returns those that could not be moved."""
    left = []
    for path in paths:
        here, target = source / path, dest / path
        if os.path.lexists(target) or not os.path.lexists(here):
            left.append(path)
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.rename(here, target)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                shutil.move(str(here), str(target))  # data/ is on another disk
        except OSError:
            left.append(path)
    return left


def _names(files: list, shown: int = 8) -> str:
    more = len(files) - shown
    return ", ".join(files[:shown]) + (f" and {more} more" if more > 0 else "")


class SetAside:
    """What was taken out of the way of the switch, and how to put it back."""

    def __init__(self, root: Path, journal: Journal, folder: Path):
        self.root, self.journal, self.folder = root, journal, folder
        self.stash_sha, self.edited, self.moved = None, [], []
        self.half_stashed = False

    def _newest_stash(self) -> str:
        return _git(self.root, "rev-parse", "--verify", "--quiet", "refs/stash").stdout.strip()

    def take(self, label: str, commit: str) -> None:
        locked = unwritable_folders(self.root, commit)
        if locked:
            raise StepFailed(
                f"Guaardvark may not write in {_names(locked)}. Give the account that runs it "
                "ownership of the Guaardvark folder, then update again"
            )
        before = self._newest_stash()
        try:
            self.stash_sha, self.edited = stash_edits(self.root, label)
        except StepFailed:
            # git saves the stash first and reverts the files after, so a
            # failure in between leaves a complete stash and some files reverted.
            newest = self._newest_stash()
            if newest and newest != before:
                self.stash_sha, self.half_stashed = newest, True
            raise
        self.journal.write(stashed_files=self.edited, stash=self.stash_sha)
        self.moved = files_in_the_way(self.root, commit)
        if self.moved:
            # Written first, so that an update cut off in the middle names the folder.
            self.journal.write(moved_files=self.moved, moved_to=str(self.folder))
            left = move_files(self.moved, self.root, self.folder)
            if left:
                self.moved = [path for path in self.moved if path not in left]
                raise StepFailed(f"these files could not be moved out of the way: {_names(left)}")

    def put_back(self) -> str:
        """Restore everything; returns what the person has to do about the rest, or ''."""
        note = ""
        if self.half_stashed:
            _git(self.root, "checkout", "--force", "HEAD")  # everything it discards is in the stash
        if self.stash_sha and not restore_stash(self.root, self.stash_sha):
            note += (
                " Your own edits are still set aside: run git stash apply "
                f"{self.stash_sha[:12]} in {self.root} to get them back."
            )
        elif self.stash_sha:
            self.edited = []
            self.journal.write(stash=None)
        # A file whose move never happened is still in its place.
        taken = [path for path in self.moved if os.path.lexists(self.folder / path)]
        self.moved = move_files(taken, self.folder, self.root)
        if self.moved:
            note += f" These files are still in {self.folder}: {_names(self.moved)}."
        self.journal.write(stashed_files=self.edited, moved_files=self.moved)
        return note

    def after_update(self) -> str:
        """What to tell the person once the new version runs."""
        if "VERSION" in self.edited:
            # Nobody edits VERSION by hand: another version's files were copied
            # over this checkout, and popping the stash would copy them back.
            self.journal.write(stashed_files=[])
            return (
                " This install's files had been copied over an older checkout. The earlier copies were set aside "
                "and are not needed, unless you changed one yourself: git checkout "
                f"{self.stash_sha[:12]} -- <file> brings that one back"
                + (f", and files that are new since then are in {self.folder}." if self.moved else ".")
            )
        note = ""
        if self.stash_sha:
            note += " Edits you had made to its files were set aside; run git stash pop to bring them back."
        if self.moved:
            note += (
                f" Files of yours that the release has too were moved to {self.folder}: {_names(self.moved)}."
            )
        return note


def roll_back(root: Path, job: dict, journal: Journal, aside: SetAside, log_path: Path, reason: str) -> None:
    journal.step("rollback")
    target = job.get("from_branch") or job["from_sha"]
    # --force: what start.sh wrote to the release's files (a lock file, say) must not stop the way back.
    back = _git(root, "checkout", "--force", *([] if job.get("from_branch") else ["--detach"]), target)
    if back.returncode != 0 or _git(root, "rev-parse", "HEAD").stdout.strip() != job["from_sha"]:
        journal.write(outcome="failed", message=(
            f"The update to {job['version']} did not start ({reason}), and going back to "
            f"{job['from_version']} failed too. In a terminal in {root} run: "
            f"git checkout --force {target} && ./start.sh"
            + (f" Your own edits are in the git stash {aside.stash_sha[:12]}." if aside.stash_sha else "")
            + (f" Files moved out of the way are in {aside.folder}." if aside.moved else "")
        ))
        return
    note = aside.put_back()
    code = run_start(root, log_path)
    healthy = code == 0 and wait_for_version(job["port"], str(job["from_version"]), HEALTH_TIMEOUT_S)
    message = (
        f"The update to {job['version']} did not start ({reason}), so Guaardvark went back to "
        f"{job['from_version']}. Your data was not changed.{note}"
    )
    if not healthy:
        message += f" It has not answered yet after going back; run ./start.sh in {root} and see {log_path}."
    journal.write(outcome="rolled_back" if healthy else "failed", message=message)


def apply(root: Path) -> int:
    state_dir = root / STATE_DIR
    job = json.loads((state_dir / "job.json").read_text(encoding="utf-8"))
    journal = Journal(state_dir / "journal.json", float(job.get("started_ts") or time.time()))
    log_path = root / "logs" / "update.log"
    journal.write(log_path=str(log_path), from_version=job.get("from_version"), to_version=job.get("version"))

    switched = False
    aside = SetAside(root, journal, state_dir / "set-aside" / time.strftime("%Y%m%d-%H%M%S"))
    try:
        journal.step("verify")
        verifier = _load_release_verify(root)
        try:
            release = verifier.verify_release_tag(
                root, job["candidate_ref"], job["tag"], verifier.signers_path(root), job.get("from_version")
            )
        except verifier.ReleaseRefused as refused:
            raise StepFailed(refused.message) from refused
        if release.commit != job["commit"] or release.tag_sha != job["tag_sha"]:
            raise StepFailed("the downloaded release changed after it was checked")
        if _git(root, "rev-parse", "HEAD").stdout.strip() != job["from_sha"]:
            raise StepFailed("the checkout changed after the update was requested")

        journal.step("backup")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dump = state_dir / "backups" / f"before-{job['version']}-{stamp}.dump"
        # Handed over in the environment and dropped from it before start.sh runs.
        dump_database(os.environ.pop(DATABASE_URL_ENV, ""), dump)
        journal.write(backup_path=str(dump))

        journal.step("idle")
        running = running_work(job["port"])
        if running:
            raise StepFailed("work started while the update was preparing: " + "; ".join(running))

        journal.step("stash")
        aside.take(f"guaardvark update {job.get('from_version')} to {job['version']}", release.commit)

        journal.step("switch")
        _must_git(root, "checkout", "--detach", release.commit)
        switched = True
        if _git(root, "diff", "--quiet", "HEAD").returncode != 0:
            raise StepFailed("some files could not be replaced with the release's")
        if _git(root, "rev-parse", "--verify", "--quiet", f"refs/tags/{release.tag}").returncode != 0:
            _git(root, "update-ref", f"refs/tags/{release.tag}", release.tag_sha)

        journal.step("restart")
        code = run_start(root, log_path)
        if code != 0:
            raise StepFailed(f"start.sh ended with code {code}")

        journal.step("health")
        if not wait_for_version(job["port"], release.version, HEALTH_TIMEOUT_S):
            raise StepFailed(f"version {release.version} did not answer within {HEALTH_TIMEOUT_S} seconds")
    except Exception as exc:  # noqa: BLE001 - every failure ends in a written outcome
        reason = str(exc) or exc.__class__.__name__
        if switched:
            roll_back(root, job, journal, aside, log_path, reason)
        else:
            note = aside.put_back()
            journal.write(outcome="failed", message=(
                f"The update to {job.get('version')} was not installed: {reason}."
                + (note or " Nothing was changed.")
            ))
        return 1

    _git(root, "update-ref", "-d", job["candidate_ref"])
    message = f"Guaardvark is now on version {release.version}.{aside.after_update()}"
    journal.step("done")
    journal.write(outcome="updated", message=message)
    return 0


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: apply_update.py <checkout>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    lock_path = root / STATE_DIR / "apply.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock:
        if fcntl is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return 3
        return apply(root)


if __name__ == "__main__":
    sys.exit(main())
