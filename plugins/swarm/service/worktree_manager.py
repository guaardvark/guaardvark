"""
Worktree Manager — git worktree lifecycle for swarm agents.

Each agent gets its own worktree (a full working copy of the repo on
its own branch) so they can all edit files without stepping on each
other. Worktrees share the .git directory so they're lightweight.

Layout:
    {repo}/.swarm-worktrees/{swarm_id}/{task_id}/    ← agent works here
    {repo}/.swarm-worktrees/{swarm_id}/manifest.json ← we track state here
    {repo}/.swarm-worktrees/{swarm_id}/result.json   ← the finished run
    {repo}/.swarm-worktrees/{swarm_id}/.failed-work/ ← work of failed tasks whose branch was removed
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .agent_backends.base_backend import SWARM_OWN_FILES as _SWARM_OWN_FILES
from .models import FAILED_STATUSES

logger = logging.getLogger("swarm.worktree")

# Holds the work of removed branches. Task ids are slugs, which never start
# with a dot, so no worktree can have this name.
FAILED_WORK_DIR = ".failed-work"
_AGENT_LOG = ".swarm-agent.log"

# Caches an agent leaves by running its code or tests. In a repository whose
# .gitignore does not list them they show as untracked, and a task that had
# committed its work was sent to review for "uncommitted changes".
_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})


def not_the_agents_work(path: str) -> bool:
    """An untracked path that is bookkeeping or a cache, not something the
    agent was asked to write."""
    return (path in _SWARM_OWN_FILES or path.endswith(".pyc")
            or any(part in _CACHE_DIRS for part in path.split("/")))


def branch_is_integrated(repo_path: str | Path, base_branch: str, branch: str, start: str | None = None) -> bool:
    """Whether the base branch already has the work of ``branch``.

    True when every commit is reachable from the base (a merge, or a branch
    nobody committed to), or, given the commit the task started from, when
    each of the task's own commits was cherry-picked: named by the base's
    "cherry picked from commit" lines, or present there as the same change.
    """
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(repo_path), *args], capture_output=True, text=True, timeout=60)

    if git("merge-base", "--is-ancestor", branch, base_branch).returncode == 0:
        return True
    if not start or git("merge-base", "--is-ancestor", start, branch).returncode != 0:
        return False
    own = git("rev-list", "--first-parent", f"{start}..{branch}")
    log = git("log", "--format=%B", f"{start}..{base_branch}")
    if own.returncode != 0 or log.returncode != 0:
        return False
    picked = set(re.findall(r"^\(cherry picked from commit ([0-9a-f]{40,64})\)$", log.stdout, re.MULTILINE))
    left = set(own.stdout.split()) - picked
    if not left:
        return True
    same = {line[2:] for line in git("cherry", base_branch, branch, start).stdout.splitlines() if line.startswith("- ")}
    return left <= same


@dataclass
class WorktreeInfo:
    """What we know about one worktree."""

    task_id: str
    swarm_id: str
    branch_name: str
    worktree_path: str
    created: bool = False  # did we actually create it yet?
    # The commit the agent started on, after its dependencies' branches were
    # merged in: everything after it on the branch is this task's own work.
    start_commit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorktreeManifest:
    """Tracks all worktrees for a swarm run."""

    swarm_id: str
    repo_path: str
    base_branch: str
    worktrees: dict[str, WorktreeInfo] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "swarm_id": self.swarm_id,
            "repo_path": self.repo_path,
            "base_branch": self.base_branch,
            "worktrees": {k: v.to_dict() for k, v in self.worktrees.items()},
        }


class WorktreeManager:
    """
    Manages git worktrees for swarm agents.

    Create one of these per swarm run. It handles creating worktrees,
    tracking them, and cleaning them up when you're done.
    """

    def __init__(self, repo_path: str | Path, swarm_id: str, worktree_base: str = ".swarm-worktrees"):
        self.repo_path = Path(repo_path).resolve()
        self.swarm_id = swarm_id
        self.swarm_dir = self.repo_path / worktree_base / swarm_id
        self.manifest_path = self.swarm_dir / "manifest.json"
        # Branches a cleanup left in place because their work is not merged.
        self.kept_branches: list[str] = []
        # Dependency branches the last create() could not merge into the worktree.
        self.dependency_problems: list[str] = []
        # Tasks a cleanup removed after saving their work, as saved.
        self.retired: list[dict[str, Any]] = []

        # figure out what branch we're on — that's the base for all worktrees
        self.base_branch = self._get_current_branch()

        self.manifest = WorktreeManifest(
            swarm_id=swarm_id,
            repo_path=str(self.repo_path),
            base_branch=self.base_branch,
        )

        # make sure .swarm-worktrees is in .git/info/exclude so it never gets committed
        self._ensure_git_excluded(worktree_base)

    def create(self, task_id: str, start_points: list[str] | None = None) -> WorktreeInfo:
        """
        Create a worktree for a task.

        Returns a WorktreeInfo with the path and branch name.
        The worktree starts as a copy of the current branch, or, for a task
        that depends on others, of their branches (``start_points``): the
        first is the starting commit and the rest are merged in, so the agent
        works on top of the code it depends on. A dependency that does not
        merge cleanly is left out and named in ``dependency_problems``.
        """
        self.dependency_problems: list[str] = []
        start_points = [b for b in (start_points or []) if b]
        branch_name = f"swarm/{self.swarm_id}/{task_id}"
        worktree_path = self.swarm_dir / task_id

        if worktree_path.exists():
            logger.warning(f"Worktree already exists at {worktree_path}, reusing")
            earlier = self.manifest.worktrees.get(task_id)
            info = WorktreeInfo(
                task_id=task_id,
                swarm_id=self.swarm_id,
                branch_name=branch_name,
                worktree_path=str(worktree_path),
                created=True,
                start_commit=earlier.start_commit if earlier else None,
            )
            self.manifest.worktrees[task_id] = info
            self._save_manifest()
            return info

        # create the directory structure
        self.swarm_dir.mkdir(parents=True, exist_ok=True)

        # git worktree add -b <branch> <path>
        result = self._git(
            "worktree", "add", "-b", branch_name, str(worktree_path), *start_points[:1],
            check=False,
        )

        if result.returncode != 0:
            # branch might already exist from a previous run — try without -b
            logger.info(f"Branch {branch_name} might exist, trying checkout instead")
            result = self._git(
                "worktree", "add", str(worktree_path), branch_name,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"Failed to create worktree for {task_id}: {result.stderr}"
                )
        else:
            for other in start_points[1:]:
                merged = subprocess.run(
                    ["git", "-C", str(worktree_path), "merge", "--no-edit", other],
                    capture_output=True, text=True, timeout=120,
                )
                if merged.returncode != 0:
                    subprocess.run(["git", "-C", str(worktree_path), "merge", "--abort"],
                                   capture_output=True, text=True, timeout=60)
                    self.dependency_problems.append(other)
                    logger.warning(f"Task {task_id}: dependency branch {other} did not merge cleanly; left out")

        info = WorktreeInfo(
            task_id=task_id,
            swarm_id=self.swarm_id,
            branch_name=branch_name,
            worktree_path=str(worktree_path),
            created=True,
            start_commit=self._git("-C", str(worktree_path), "rev-parse", "HEAD").stdout.strip(),
        )
        self.manifest.worktrees[task_id] = info
        self._save_manifest()

        logger.info(f"Created worktree: {worktree_path} on branch {branch_name}")
        return info

    def list_worktrees(self) -> list[WorktreeInfo]:
        """List all worktrees for this swarm."""
        return list(self.manifest.worktrees.values())

    def get_worktree(self, task_id: str) -> WorktreeInfo | None:
        """Get info about a specific worktree."""
        return self.manifest.worktrees.get(task_id)

    def _branch_is_merged(self, info: WorktreeInfo) -> bool:
        """Whether the base branch already has this task's work, merged or cherry-picked."""
        return branch_is_integrated(
            self.repo_path, self.manifest.base_branch, info.branch_name, info.start_commit)

    # -------------------------------------------------------------------
    # Failed tasks: save the work, then remove every trace
    # -------------------------------------------------------------------

    def saved_file(self, task_id: str, suffix: str) -> Path:
        """Where a removed task's saved ``.patch``, ``.log`` or ``.json`` is."""
        return self.swarm_dir / FAILED_WORK_DIR / f"{task_id}{suffix}"

    def read_saved(self, task_id: str, suffix: str) -> str | None:
        """The text of a removed task's saved file, or None when there is none."""
        try:
            return self.saved_file(task_id, suffix).read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            return None

    def retire_failed(self, task_id: str, status: str, error: str | None = None) -> dict[str, Any] | None:
        """Remove a failed task's worktree and branch, its work saved first.

        The patch is applied to the starting commit and compared with what the
        agent left before anything is removed. When the work cannot be saved
        exactly, the worktree and the branch stay, the branch is named in
        ``kept_branches``, and None is returned.
        """
        info = self.manifest.worktrees.get(task_id)
        if not info:
            return None
        try:
            record = self._save_failed_work(info, status, error)
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            logger.error(f"Kept {info.branch_name}: its work could not be saved ({e})")
            self.kept_branches.append(info.branch_name)
            return None

        worktree_path = Path(info.worktree_path)
        self._git("worktree", "remove", "--force", "--force", str(worktree_path), check=False)
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        self._git("worktree", "prune", check=False)
        self._git("branch", "-D", info.branch_name, check=False)
        if self._git("rev-parse", "--verify", "--quiet", f"refs/heads/{info.branch_name}", check=False).returncode == 0:
            logger.error(f"Git did not delete {info.branch_name}; its work is saved in {record['folder']}")
            self.kept_branches.append(info.branch_name)
        del self.manifest.worktrees[task_id]
        self._save_manifest()
        self.retired.append(record)
        logger.info(f"Removed the branch of failed task {task_id}; its work is saved in {record['folder']}")
        return record

    def _save_failed_work(self, info: WorktreeInfo, status: str, error: str | None) -> dict[str, Any]:
        """Write a task's patch, log and record; raises unless the patch gives
        back exactly what the agent left, committed or not."""
        worktree = Path(info.worktree_path)
        if not worktree.is_dir():
            raise RuntimeError("its worktree is missing")

        def git(*args: str, index: Path | None = None, data: bytes | None = None) -> bytes:
            env = {**os.environ, "GIT_INDEX_FILE": str(index)} if index else None
            done = subprocess.run(["git", "-C", str(worktree), *args], input=data,
                                  capture_output=True, timeout=300, env=env)
            if done.returncode != 0:
                raise RuntimeError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()}")
            return done.stdout

        def names(output: bytes) -> list[str]:
            return [os.fsdecode(n) for n in output.split(b"\0") if n]

        tip = git("rev-parse", "HEAD").decode().strip()
        if tip != git("rev-parse", f"refs/heads/{info.branch_name}").decode().strip():
            raise RuntimeError("its worktree is not on its branch")
        start = info.start_commit or git("merge-base", self.manifest.base_branch, tip).decode().strip()

        folder = self.swarm_dir / FAILED_WORK_DIR
        folder.mkdir(parents=True, exist_ok=True)
        patch_path = self.saved_file(info.task_id, ".patch")
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            # The state the agent left, in an index of its own: its commits,
            # its edits, and the new files it wrote.
            left = Path(scratch) / "left"
            git("read-tree", "HEAD", index=left)
            git("add", "-u", "--", ":/", index=left)
            new = names(git("ls-files", "-z", "--others", "--exclude-standard"))
            new += names(git("diff", "-z", "--cached", "--name-only", "--no-renames", "--diff-filter=A", "HEAD"))
            new = [n for n in dict.fromkeys(new)
                   if not not_the_agents_work(n) and os.path.lexists(worktree / n)]
            if new:
                git("--literal-pathspecs", "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul",
                    index=left, data=b"\0".join(os.fsencode(n) for n in new))
            tree = git("write-tree", index=left).strip()
            patch_path.write_bytes(git(
                "diff-tree", "-p", "-U3", "--binary", "--full-index", "--no-renames", "--no-color",
                "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", start, tree.decode()))

            again = Path(scratch) / "again"
            git("read-tree", start, index=again)
            if patch_path.stat().st_size:
                git("apply", "--cached", "--binary", "--whitespace=nowarn", str(patch_path), index=again)
            if git("write-tree", index=again).strip() != tree:
                raise RuntimeError("the saved patch does not give back the same files")

        log = worktree / _AGENT_LOG
        if log.is_file():
            shutil.copyfile(log, self.saved_file(info.task_id, ".log"))
        ignored = [n for n in names(git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"))
                   if not not_the_agents_work(n)]
        commits = []
        for entry in git("log", "-z", "--reverse", "--format=%H%x1f%aI%x1f%B", f"{start}..{tip}").split(b"\0"):
            if entry.strip():
                sha, date, message = entry.decode(errors="replace").split("\x1f", 2)
                commits.append({"commit": sha, "date": date, "message": message.strip()})
        record = {
            "task_id": info.task_id,
            "status": status,
            "error": error,
            "branch_name": info.branch_name,
            "base_branch": self.manifest.base_branch,
            "start_commit": start,
            "commits": commits,
            "files": names(git("diff-tree", "-r", "-z", "--name-only", "--no-renames", start, tree.decode())),
            # Files the repository's .gitignore covers are not in the patch.
            "ignored_files_not_saved": ignored[:50],
            "ignored_files_not_saved_count": len(ignored),
            "folder": str(folder.relative_to(self.repo_path)),
            "patch": patch_path.name if patch_path.stat().st_size else None,
            "saved_at": time.time(),
        }
        self.saved_file(info.task_id, ".json").write_text(json.dumps(record, indent=2))
        return record

    def _retire_recorded_failures(self, asked: bool) -> None:
        """Retire each task the run's result.json records as failed, and note
        in it where the work went. Unless ``asked``, only for a run launched
        with remove_failed_branches."""
        result_path = self.swarm_dir / "result.json"
        try:
            result = json.loads(result_path.read_text())
        except (OSError, ValueError):
            return  # no finished run on record, so nothing is known to have failed
        if not asked and not result.get("remove_failed_branches"):
            return
        changed = False
        for task in result.get("tasks", []):
            if (task.get("status") not in FAILED_STATUSES or task.get("id") not in self.manifest.worktrees
                    or (task.get("tags") or {}).get("process_left_running")):
                continue
            record = self.retire_failed(task["id"], task["status"], task.get("error"))
            if record:
                task["tags"] = {**(task.get("tags") or {}), "saved_work": record["folder"]}
                task["branch_name"] = task["worktree_path"] = None
                changed = True
        if changed:
            result_path.write_text(json.dumps(result, indent=2))

    def cleanup(self, task_id: str, delete_branch: bool = False, discard_unmerged: bool = False) -> bool:
        """
        Remove a worktree and optionally its branch.

        A branch holding commits that are not in the base branch is the only
        copy of that work, so it is kept (and named in ``kept_branches``)
        unless ``discard_unmerged`` is set.

        Returns True if cleanup succeeded.
        """
        info = self.manifest.worktrees.get(task_id)
        if not info:
            logger.warning(f"No worktree found for task {task_id}")
            return False

        worktree_path = Path(info.worktree_path)

        # remove the git worktree reference
        self._git("worktree", "remove", str(worktree_path), "--force", check=False)

        # nuke the directory if git didn't clean it up
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)

        # optionally delete the branch
        if delete_branch and info.branch_name:
            if discard_unmerged or self._branch_is_merged(info):
                self._git("branch", "-D", info.branch_name, check=False)
                logger.info(f"Deleted branch {info.branch_name}")
            else:
                self.kept_branches.append(info.branch_name)
                logger.info(f"Kept branch {info.branch_name}: it has commits not in {self.manifest.base_branch}")

        del self.manifest.worktrees[task_id]
        self._save_manifest()

        logger.info(f"Cleaned up worktree for task {task_id}")
        return True

    def cleanup_all(self, delete_branches: bool = False, discard_unmerged: bool = False,
                    remove_failed: bool | None = None) -> int:
        """
        Remove all worktrees for this swarm. Returns count of cleaned up worktrees.

        Branches with unmerged commits are kept unless ``discard_unmerged``;
        ``kept_branches`` lists them afterwards.

        With ``remove_failed``, the branch of a failed task goes too, whatever
        ``delete_branches`` says, once its work is saved (``retired`` lists
        them); None goes by what the run was launched with. Saved work and the run's record outlive the cleanup;
        ``discard_unmerged`` removes them as well.
        """
        total = len(self.manifest.worktrees)
        unsaved: set[str] = set()
        if not discard_unmerged and remove_failed is not False:
            self._retire_recorded_failures(asked=bool(remove_failed))
            unsaved = set(self.kept_branches)
        count = total - len(self.manifest.worktrees)
        for task_id, info in list(self.manifest.worktrees.items()):
            if info.branch_name in unsaved:
                continue  # the worktree may hold edits that are nowhere else
            if self.cleanup(task_id, delete_branch=delete_branches, discard_unmerged=discard_unmerged):
                count += 1

        # prune any orphaned worktree refs
        self._git("worktree", "prune", check=False)

        if discard_unmerged:
            shutil.rmtree(self.swarm_dir, ignore_errors=True)
        else:
            _remove_swarm_dir(self.swarm_dir, keep=set(self.manifest.worktrees))

        logger.info(f"Cleaned up {count} worktrees for swarm {self.swarm_id}")
        return count

    def disk_usage_mb(self) -> float:
        """How much disk space are we using? People worry about this."""
        if not self.swarm_dir.exists():
            return 0.0
        total = 0
        for f in self.swarm_dir.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                continue  # agents delete files while this walks
        return total / (1024 * 1024)

    # -------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        """Run a git command in the repo."""
        cmd = ["git", "-C", str(self.repo_path), *args]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if check and result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr}")
        return result

    def _get_current_branch(self) -> str:
        """What branch is the main repo on right now?"""
        result = self._git("rev-parse", "--abbrev-ref", "HEAD")
        return result.stdout.strip()

    def _ensure_git_excluded(self, worktree_base: str) -> None:
        """
        Add .swarm-worktrees to .git/info/exclude so it never shows up in git status.

        We do NOT touch .gitignore — that's the user's file.
        """
        exclude_file = self.repo_path / ".git" / "info" / "exclude"
        exclude_file.parent.mkdir(parents=True, exist_ok=True)

        pattern = f"/{worktree_base}/"
        if exclude_file.exists():
            content = exclude_file.read_text()
            if pattern in content:
                return  # already excluded
            # append to existing file
            with open(exclude_file, "a") as f:
                f.write(f"\n# Swarm plugin worktrees\n{pattern}\n")
        else:
            exclude_file.write_text(f"# Swarm plugin worktrees\n{pattern}\n")

        logger.debug(f"Added {pattern} to .git/info/exclude")

    def _save_manifest(self) -> None:
        """Persist the manifest to disk."""
        self.swarm_dir.mkdir(parents=True, exist_ok=True)
        with open(self.manifest_path, "w") as f:
            json.dump(self.manifest.to_dict(), f, indent=2)

    @classmethod
    def load_existing(cls, repo_path: str | Path, swarm_id: str, worktree_base: str = ".swarm-worktrees") -> WorktreeManager | None:
        """
        Load a WorktreeManager from an existing manifest.

        Returns None if no manifest found (swarm doesn't exist or was cleaned up).
        """
        repo_path = Path(repo_path).resolve()
        manifest_path = repo_path / worktree_base / swarm_id / "manifest.json"

        if not manifest_path.exists():
            return None

        with open(manifest_path) as f:
            data = json.load(f)

        mgr = cls(repo_path, swarm_id, worktree_base)
        mgr.manifest.base_branch = data.get("base_branch", mgr.base_branch)

        for task_id, wt_data in data.get("worktrees", {}).items():
            mgr.manifest.worktrees[task_id] = WorktreeInfo(
                task_id=wt_data["task_id"],
                swarm_id=wt_data["swarm_id"],
                branch_name=wt_data["branch_name"],
                worktree_path=wt_data["worktree_path"],
                created=wt_data.get("created", True),
                start_commit=wt_data.get("start_commit"),
            )

        logger.info(f"Loaded existing swarm manifest: {swarm_id} ({len(mgr.manifest.worktrees)} worktrees)")
        return mgr


def _remove_swarm_dir(swarm_dir: Path, keep: set[str] = frozenset()) -> bool:
    """Remove a swarm's folder. When it holds saved work, or a worktree named
    in ``keep``, those stay, with the run's record. True when the folder is gone."""
    if not swarm_dir.exists():
        return True
    if not keep and not (swarm_dir / FAILED_WORK_DIR).is_dir():
        shutil.rmtree(swarm_dir, ignore_errors=True)
        return not swarm_dir.exists()
    keep = {*keep, FAILED_WORK_DIR, "manifest.json", "result.json"}
    for child in swarm_dir.iterdir():
        if child.name in keep:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    return False


def remove_all_swarms(repo_path: str | Path, worktree_base: str = ".swarm-worktrees") -> list[str]:
    """Remove every swarm's worktrees under a repository. Returns the folders
    that stay because they hold the only copy of a removed branch's work."""
    base = Path(repo_path) / worktree_base
    kept = []
    for folder in sorted(base.iterdir()):
        if not folder.is_dir():
            folder.unlink(missing_ok=True)
        elif not _remove_swarm_dir(folder):
            kept.append(f"{worktree_base}/{folder.name}/{FAILED_WORK_DIR}")
    if not kept:
        shutil.rmtree(base, ignore_errors=True)
    # After the folders are gone: git only prunes worktrees it cannot find.
    subprocess.run(["git", "-C", str(repo_path), "worktree", "prune"], capture_output=True, timeout=60)
    return kept
