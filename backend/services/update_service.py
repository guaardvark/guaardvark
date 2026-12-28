"""Update a git-checkout install to the newest signed release, when a person asks.

Nothing here runs by itself: there is no timer and no check at startup. A
person presses Check for updates (Settings) or runs ``guaardvark update``.

**Check.** Asks GitHub for the newest published release of this project, and
if its number is higher than the installed one, fetches that one tag into
``refs/guaardvark-update/candidate`` and verifies it
(backend/utils/release_verify.py) against the release keys of the installed
version. Only a verified release is offered; a refused one is deleted again.

**Apply.** Takes nothing from the caller. It re-verifies the candidate that
the check stored, refuses while work is running or the checkout has commits of
its own, then hands over to ``scripts/apply_update.py``, a detached process
that dumps the database, switches the checkout, restarts through start.sh and
switches back if the new version does not come up.

Both are refused unless Network Access is set to Internet,
while the kill switch has the codebase locked, or when a registered outbound
policy (backend/utils/outbound_policy.py) refuses the host. The only hosts contacted
are ``api.github.com`` (the release lookup) and ``github.com`` (the git fetch).
The requests carry a fixed user agent and nothing about this install.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

from backend.utils import changelog_section, release_verify
from backend.utils.outbound_policy import OutboundDecision, check_outbound

logger = logging.getLogger(__name__)

REPO_SLUG = "guaardvark/guaardvark"
API_HOST = "api.github.com"
GIT_HOST = "github.com"
ALLOWED_HOSTS = (API_HOST, GIT_HOST)
LATEST_RELEASE_URL = f"https://{API_HOST}/repos/{REPO_SLUG}/releases/latest"
GIT_URL = f"https://{GIT_HOST}/{REPO_SLUG}.git"
RELEASE_PAGE = f"https://{GIT_HOST}/{REPO_SLUG}/releases/tag/{{tag}}"
USER_AGENT = "guaardvark-updater"
PURPOSE = "update-check"

CANDIDATE_REF = "refs/guaardvark-update/candidate"
STATE_DIR = Path("data") / "updater"
STATE_FILE = "state.json"
# The last version this install ran and the one before it, so "Updated to X" is said only after a real update.
VERSIONS_FILE = "versions.json"
JOB_FILE = "job.json"
JOURNAL_FILE = "journal.json"
APPLY_SCRIPT = Path("scripts") / "apply_update.py"
DOCKER_COMMAND = "git pull && ./start-docker.sh --pull"

_API_TIMEOUT_S = 20
_API_MAX_BYTES = 1024 * 1024
_FETCH_TIMEOUT_S = 900
_GIT_TIMEOUT_S = 60
# A detached apply that has written nothing and whose process is gone for this
# long was interrupted (power loss, a kill).
_INTERRUPTED_AFTER_S = 30

# Refusal codes. The web UI words each from its locale; the message is the
# English sentence the CLI prints.
WEB_ACCESS_OFF = "web_access_off"
KILL_SWITCH_ON = "kill_switch_on"
NETWORK_GUARD = "network_guard"
CONTAINER = "container"
NOT_A_CHECKOUT = "not_a_checkout"
BUSY = "busy"
LOCAL_COMMITS = "local_commits"
NO_CANDIDATE = "no_candidate"
ALREADY_RUNNING = "already_running"
NETWORK_ERROR = "network_error"
RATE_LIMITED = "rate_limited"
BAD_ANSWER = "bad_answer"
FETCH_FAILED = "fetch_failed"
INTERCONNECTOR_CLIENT = "interconnector_client"


class UpdateRefused(Exception):
    def __init__(self, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


# -- what the install is ------------------------------------------------------------------------

def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def in_container() -> bool:
    if (os.environ.get("GUAARDVARK_DOCKER") or "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def install_kind(root: Path) -> str:
    """"container", "checkout" (a git working tree) or "other"."""
    if in_container():
        return "container"
    return "checkout" if (root / ".git").exists() else "other"


def installed_version(root: Path) -> Optional[str]:
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


# -- the three switches -------------------------------------------------------------------------

def _internet_on() -> bool:
    from backend.utils import network_access as na

    return na.get_mode() == na.INTERNET


def _codebase_locked() -> bool:
    from backend.services.guarded_code_service import is_codebase_locked

    return is_codebase_locked()


def outbound_refusal(
    hosts=ALLOWED_HOSTS,
    *,
    internet: Callable[[], bool] = _internet_on,
    locked: Callable[[], bool] = _codebase_locked,
    policy: Callable[..., OutboundDecision] = check_outbound,
) -> Optional[UpdateRefused]:
    """Why this install may not contact GitHub for an update now, or None.

    Needs an app context: Network Access and the lock are settings.
    """
    if not internet():
        return UpdateRefused(
            WEB_ACCESS_OFF,
            "Guaardvark didn't contact GitHub: checking for updates needs Network Access "
            "set to Internet. Change it in Settings → Network Access, then check again.",
        )
    if locked():
        return UpdateRefused(
            KILL_SWITCH_ON,
            "The kill switch is on (Codebase locked), so nothing may change Guaardvark's code. "
            "Turn off Codebase locked in Settings, then check again.",
        )
    for host in hosts:
        decision = policy(host, purpose=PURPOSE)
        if not decision.allowed:
            why = f" ({decision.reason})" if decision.reason else ""
            return UpdateRefused(
                NETWORK_GUARD,
                f"Your network guard blocked the connection to {host}{why}. "
                f"Allow {host} there, then check again.",
                host=host,
                policy=decision.policy,
                reason=decision.reason,
            )
    return None


# -- GitHub -------------------------------------------------------------------------------------

class _PinnedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another allowed host over HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname not in ALLOWED_HOSTS:
            raise urllib.error.HTTPError(req.full_url, code, "redirect to a host that is not allowed", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_latest_release_tag(url: str = LATEST_RELEASE_URL) -> str:
    """The tag name of the newest published release, as GitHub reports it.

    This is a claim, not a fact: the tag is verified after it is fetched.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    opener = urllib.request.build_opener(_PinnedRedirects)
    try:
        with opener.open(request, timeout=_API_TIMEOUT_S) as response:
            body = response.read(_API_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateRefused(
                RATE_LIMITED,
                "GitHub is limiting requests from this network right now. Try again in an hour.",
            ) from exc
        raise UpdateRefused(
            NETWORK_ERROR, f"GitHub answered with an error ({exc.code}). Try again later. Nothing was changed."
        ) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpdateRefused(
            NETWORK_ERROR,
            "Couldn't reach GitHub. Check the internet connection and try again. Nothing was changed.",
        ) from exc
    try:
        if len(body) > _API_MAX_BYTES:
            raise ValueError("answer too large")
        tag = json.loads(body.decode("utf-8")).get("tag_name")
    except (ValueError, AttributeError) as exc:
        raise UpdateRefused(BAD_ANSWER, "GitHub's answer couldn't be read. Try again later.") from exc
    if not isinstance(tag, str) or release_verify.parse_tag(tag) is None:
        raise UpdateRefused(
            BAD_ANSWER,
            "The newest release on GitHub doesn't have a version number this install understands. "
            "Nothing was changed.",
        )
    return tag


def _git(root: Path, *args: str, timeout: float = _GIT_TIMEOUT_S, env: Optional[dict] = None):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, timeout=timeout, check=False, env=env,
    )


def _fetch_environment() -> Dict[str, str]:
    """git's environment for the one network call: the person's own git
    configuration (rewritten URLs, stored credentials, extra headers) stays
    out of it, and git never stops to ask a question."""
    env = dict(os.environ)
    env.update({
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
    })
    return env


def fetch_candidate(root: Path, tag: str, *, url: str = GIT_URL, protocol: str = "https") -> None:
    """Fetch one tag from the official repository into :data:`CANDIDATE_REF`."""
    shallow = _git(root, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    args = [
        "-c", "credential.helper=",
        "-c", "http.extraHeader=",
        "-c", "http.followRedirects=false",
        "-c", "protocol.allow=never",
        "-c", f"protocol.{protocol}.allow=always",
        "fetch", "--no-tags", "--force", "--no-write-fetch-head",
    ]
    # A complete clone stays complete: --depth there would cut its history
    # at the fetched commit.
    if shallow:
        args += ["--depth", "1"]
    args += [url, f"+refs/tags/{tag}:{CANDIDATE_REF}"]
    try:
        done = _git(root, *args, timeout=_FETCH_TIMEOUT_S, env=_fetch_environment())
    except subprocess.TimeoutExpired as exc:
        raise UpdateRefused(
            FETCH_FAILED, "The download from GitHub took too long and was stopped. Nothing was changed."
        ) from exc
    if done.returncode != 0:
        logger.warning("update fetch of %s failed: %s", tag, (done.stderr or "").strip()[:500])
        raise UpdateRefused(
            FETCH_FAILED,
            f"Couldn't download {tag} from GitHub. Check the internet connection and try again. "
            "Nothing was changed.",
        )


def discard_candidate(root: Path) -> None:
    _git(root, "update-ref", "-d", CANDIDATE_REF)


# -- the checkout -------------------------------------------------------------------------------

def own_commit_count(root: Path) -> int:
    """Commits on HEAD that neither origin nor a release tag has."""
    done = _git(root, "rev-list", "--count", "HEAD", "--not", "--remotes=origin", "--tags=v*")
    try:
        return int(done.stdout.strip() or 0) if done.returncode == 0 else 0
    except ValueError:
        return 0


def edited_tracked_files(root: Path) -> List[str]:
    done = _git(root, "status", "--porcelain", "--untracked-files=no")
    return [line[3:] for line in done.stdout.splitlines() if len(line) > 3]


def _dependencies_change(root: Path, commit: str) -> bool:
    from backend.utils.update_state import classify_changed_paths

    done = _git(root, "diff", "--name-only", "HEAD", commit)
    if done.returncode != 0:
        return True
    return classify_changed_paths(done.stdout.splitlines())["deps_changed"]


# -- what's new ---------------------------------------------------------------------------------

def release_notes(root: Path, commit: str, version: str) -> Optional[Dict[str, Any]]:
    """The CHANGELOG.md section for ``version`` as the verified release
    carries it: read from ``commit``, the commit the signature check
    returned, never from GitHub's description of the release. None when the
    release has no changelog or no section for its version."""
    done = subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", f"{commit}:CHANGELOG.md"],
        capture_output=True, timeout=_GIT_TIMEOUT_S, check=False,
    )
    if done.returncode != 0 or len(done.stdout) > changelog_section.MAX_CHANGELOG_BYTES:
        return None
    return changelog_section.section(done.stdout.decode("utf-8", errors="replace"), version)


def installed_notes(root: Path, version: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The CHANGELOG.md section for the version installed here, from the
    file on disk. Reads no network."""
    path = root / "CHANGELOG.md"
    try:
        if path.stat().st_size > changelog_section.MAX_CHANGELOG_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return changelog_section.section(text, version or installed_version(root))


# -- what is running ----------------------------------------------------------------------------

def running_work() -> List[str]:
    """Work a restart would end: jobs in the gate, the exclusive GPU lock,
    Celery tasks, renders and ComfyUI's queue, the audio and upscaling
    services. Each probe that cannot answer is skipped."""
    found: List[str] = []

    def probe(name: str, fn: Callable[[], List[str]]) -> None:
        try:
            for item in fn():
                if item and item not in found:
                    found.append(item)
        except Exception as exc:  # noqa: BLE001 - a dead probe must not block or hide the rest
            logger.debug("update busy probe %s failed: %s", name, exc)

    def gate() -> List[str]:
        from backend.services.job_operation_gate import get_gate

        snapshot = get_gate().snapshot()
        items = [f"{kind} ({len(ids)})" for kind, ids in (snapshot.get("in_progress") or {}).items()]
        holder = snapshot.get("gpu_holder")
        if holder:
            items.append(f"{holder.get('kind', 'a job')} on the GPU")
        return items

    def gpu_lock() -> List[str]:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator

        return ["a job holding the GPU"] if get_gpu_coordinator().lock_held() else []

    def celery_tasks() -> List[str]:
        from backend.celery_app import celery
        from backend.utils.celery_inspect import inspect_workers

        names = sorted({
            str(task.get("name") or "a task").rsplit(".", 1)[-1]
            for tasks in inspect_workers(celery, "active", 2.0).values()
            for task in (tasks or [])
        })
        return [f"background task {name}" for name in names]

    def plugins() -> List[str]:
        from backend.services.plugin_bridge import _stop_blocked_reason

        return [
            reason for reason in (
                _stop_blocked_reason(plugin) for plugin in ("comfyui", "audio_foundry", "upscaling", "lora_trainer")
            ) if reason
        ]

    def comfyui_queue() -> List[str]:
        import requests

        from backend.config import COMFYUI_URL

        try:
            queue = requests.get(f"{COMFYUI_URL.rstrip('/')}/queue", timeout=(1.0, 3.0)).json()
        except requests.ConnectionError:
            return []
        count = len(queue.get("queue_running") or []) + len(queue.get("queue_pending") or [])
        return [f"{count} ComfyUI job(s)"] if count else []

    probe("gate", gate)
    probe("gpu_lock", gpu_lock)
    probe("celery", celery_tasks)
    probe("plugins", plugins)
    probe("comfyui_queue", comfyui_queue)
    return found


# -- state --------------------------------------------------------------------------------------

def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _pid_alive(pid: Any) -> bool:
    try:
        os.kill(int(pid), 0)
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


def interconnector_master() -> Optional[str]:
    """The master's address when this machine is an Interconnector client, else None.

    A client takes its code from its master, so it is updated through the master.
    Unreadable settings count as not a client.
    """
    try:
        from backend.models import Setting, db

        setting = db.session.get(Setting, "interconnector_config")
        config = json.loads(setting.value) if setting and setting.value else {}
    except Exception:  # noqa: BLE001 - no app context or no table: not a client
        return None
    if config.get("is_enabled") and config.get("node_mode") == "client":
        return str(config.get("master_url") or "its master")
    return None


def _database_url() -> str:
    from backend.services.backup_service import _effective_db_url

    return _effective_db_url()


@dataclass
class Collaborators:
    """Everything the service reaches outside itself, replaceable in tests."""

    refusal: Callable[..., Optional[UpdateRefused]] = outbound_refusal
    latest_tag: Callable[[], str] = fetch_latest_release_tag
    fetch: Callable[[Path, str], None] = fetch_candidate
    running: Callable[[], List[str]] = running_work
    database_url: Callable[[], str] = _database_url
    spawn: Optional[Callable[[Path, Dict[str, str]], int]] = None
    kind: Callable[[Path], str] = install_kind
    master: Callable[[], Optional[str]] = interconnector_master


class UpdateService:
    def __init__(self, root: Optional[Path] = None, collaborators: Optional[Collaborators] = None):
        self.root = Path(root) if root else repo_root()
        self.c = collaborators or Collaborators()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    # paths
    @property
    def _dir(self) -> Path:
        return self.root / STATE_DIR

    def _state(self) -> Dict[str, Any]:
        return _read_json(self._dir / STATE_FILE)

    def _save(self, **changes: Any) -> Dict[str, Any]:
        with self._lock:
            state = self._state()
            state.update(changes)
            state["ts"] = time.time()
            _write_json(self._dir / STATE_FILE, state)
            return state

    # -- status ---------------------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        state = self._settle(self._state())
        kind = self.c.kind(self.root)
        phase = state.get("phase") or "idle"
        if phase == "checking" and not self._check_alive(state):
            # The check died with its process; nothing was changed.
            phase = "idle"
        current = installed_version(self.root)
        payload: Dict[str, Any] = {
            "installed_version": current,
            "updated_from": self._updated_from(current),
            "install_kind": kind,
            "set_up": bool(release_verify.signer_keys(release_verify.signers_path(self.root))),
            "phase": phase,
            "checked_at": state.get("checked_at"),
            "candidate": state.get("candidate") if phase in ("available", "applying") else None,
            "refusal": state.get("refusal") if phase == "refused" else None,
            "apply": state.get("apply") if phase in ("applying", "updated", "rolled_back", "failed") else None,
        }
        if kind == "container":
            payload["container_command"] = DOCKER_COMMAND
        return payload

    def _updated_from(self, current: Optional[str]) -> Optional[str]:
        """The version this install ran before ``current``, or None on a first install.

        A browser's own record cannot tell a fresh install from an update: the Windows app keeps its
        storage across an uninstall, so a reinstall announced an update that never happened.
        """
        if not current:
            return None
        path = self._dir / VERSIONS_FILE
        with self._lock:
            record = _read_json(path)
            if record.get("version") != current:
                record = {"version": current, "previous": record.get("version"), "ts": time.time()}
                try:
                    _write_json(path, record)
                except OSError as e:
                    logger.warning("Could not record the installed version in %s: %s", path, e)
        return record.get("previous")

    def whats_new(self) -> Optional[Dict[str, Any]]:
        """The installed version's changelog section, for "See what's new"."""
        return installed_notes(self.root)

    def _check_alive(self, state: Dict[str, Any]) -> bool:
        """Whether the check the state names is still running, in this
        process or another worker of the same backend."""
        pid = state.get("check_pid")
        if pid == os.getpid():
            return bool(self._thread and self._thread.is_alive())
        fresh = time.time() - float(state.get("ts") or 0) < _FETCH_TIMEOUT_S + _API_TIMEOUT_S
        return fresh and _pid_alive(pid)

    def _in_flight(self, state: Dict[str, Any]) -> bool:
        if state.get("phase") == "applying":
            return True
        return state.get("phase") == "checking" and self._check_alive(state)

    def _settle(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Fold the detached apply's journal into the state once it has ended."""
        if state.get("phase") != "applying":
            return state
        journal = _read_json(self._dir / JOURNAL_FILE)
        started = float((state.get("apply") or {}).get("started_ts") or 0)
        if float(journal.get("started_ts") or 0) < started:
            journal = {}
        outcome = journal.get("outcome")
        apply = {**(state.get("apply") or {}), **{
            key: journal.get(key) for key in
            ("step", "stash", "stashed_files", "moved_files", "moved_to", "backup_path", "message", "log_path") if journal.get(key) is not None
        }}
        if outcome in ("updated", "rolled_back", "failed"):
            return self._save(phase=outcome, apply=apply, candidate=None)
        pid = journal.get("pid") or (state.get("apply") or {}).get("pid")
        if not _pid_alive(pid) and time.time() - max(started, float(journal.get("ts") or 0)) > _INTERRUPTED_AFTER_S:
            apply["message"] = (
                f"The update stopped during the step '{apply.get('step') or 'start'}' before it finished. "
                f"In a terminal, run ./start.sh in {self.root}. To go back to the version before, "
                f"run: git checkout {(state.get('apply') or {}).get('from_ref') or 'main'}"
            )
            if apply.get("stash"):
                apply["message"] += f"  Edits set aside before that are in the git stash {apply['stash'][:12]}."
            if apply.get("moved_files"):
                apply["message"] += f"  Files it was moving out of the way are in {apply.get('moved_to')}."
            return self._save(phase="failed", apply=apply, candidate=None)
        return {**state, "apply": apply}

    # -- check ----------------------------------------------------------------------------------

    def _preconditions(self) -> None:
        kind = self.c.kind(self.root)
        if kind == "container":
            raise UpdateRefused(
                CONTAINER,
                "This Guaardvark runs in a container, which can't replace itself. "
                f"Update it from the folder it was started from: {DOCKER_COMMAND}",
                command=DOCKER_COMMAND,
            )
        if kind != "checkout":
            raise UpdateRefused(
                NOT_A_CHECKOUT,
                "This install isn't a git checkout, so it can't update itself. "
                "Install the new version the way this one was installed.",
            )
        master = self.c.master()
        if master:
            raise UpdateRefused(
                INTERCONNECTOR_CLIENT,
                f"This machine is an Interconnector client and gets its code from {master}. "
                "Update the master, then sync this machine from it. To update this machine on its "
                "own instead, set it to Master or turn the Interconnector off in Settings.",
                master=master,
            )
        if not release_verify.signer_keys(release_verify.signers_path(self.root)):
            raise UpdateRefused(release_verify.NOT_SET_UP, release_verify.NOT_SET_UP_MESSAGE)
        refusal = self.c.refusal()
        if refusal is not None:
            raise refusal

    def start_check(self) -> Dict[str, Any]:
        """Begin a check on a background thread. Call inside an app context."""
        state = self._settle(self._state())
        if self._in_flight(state):
            raise UpdateRefused(ALREADY_RUNNING, "An update check or an update is already running.")
        try:
            self._preconditions()
        except UpdateRefused as refused:
            self._save(phase="refused", refusal=refused.as_dict(), candidate=None, checked_at=time.time())
            raise
        self._save(phase="checking", refusal=None, candidate=None, check_pid=os.getpid())
        self._thread = threading.Thread(target=self._check, name="update-check", daemon=True)
        self._thread.start()
        return self.status()

    def _check(self) -> None:
        try:
            self._save(**self.check_now())
        except UpdateRefused as refused:
            self._save(phase="refused", refusal=refused.as_dict(), candidate=None, checked_at=time.time())
        except Exception:  # noqa: BLE001 - the thread must leave a readable state behind
            logger.exception("update check failed")
            self._save(
                phase="refused", candidate=None, checked_at=time.time(),
                refusal={"code": "error", "message": "The update check failed unexpectedly. "
                         "Nothing was changed; the backend log has the details."},
            )

    def check_now(self) -> Dict[str, Any]:
        """The network half of a check; returns the state it leaves."""
        current = installed_version(self.root)
        tag = self.c.latest_tag()
        claimed = release_verify.parse_tag(tag)
        installed = release_verify.parse_version(current)
        if installed is not None and claimed is not None and claimed <= installed:
            return {"phase": "up_to_date", "candidate": None, "refusal": None, "checked_at": time.time()}
        self.c.fetch(self.root, tag)
        try:
            release = release_verify.verify_release_tag(
                self.root, CANDIDATE_REF, tag, release_verify.signers_path(self.root), current
            )
        except release_verify.ReleaseRefused as refused:
            discard_candidate(self.root)
            logger.warning("update to %s refused (%s): %s", tag, refused.code, refused.detail or refused.message)
            raise UpdateRefused(refused.code, refused.message) from refused
        return {
            "phase": "available",
            "refusal": None,
            "checked_at": time.time(),
            "candidate": {
                "tag": release.tag,
                "version": release.version,
                "commit": release.commit,
                "notes_url": RELEASE_PAGE.format(tag=release.tag),
                "deps_changed": _dependencies_change(self.root, release.commit),
                "whats_new": release_notes(self.root, release.commit, release.version),
            },
        }

    # -- apply ----------------------------------------------------------------------------------

    def start_apply(self) -> Dict[str, Any]:
        """Apply the release the last check verified. Call inside an app context."""
        state = self._settle(self._state())
        if self._in_flight(state):
            raise UpdateRefused(ALREADY_RUNNING, "An update check or an update is already running.")
        candidate = state.get("candidate") if state.get("phase") == "available" else None
        if not candidate:
            raise UpdateRefused(NO_CANDIDATE, "There is no checked update to install. Press Check for updates first.")
        self._preconditions()

        current = installed_version(self.root)
        try:
            release = release_verify.verify_release_tag(
                self.root, CANDIDATE_REF, str(candidate.get("tag")),
                release_verify.signers_path(self.root), current,
            )
        except release_verify.ReleaseRefused as refused:
            discard_candidate(self.root)
            self._save(phase="refused", refusal={"code": refused.code, "message": refused.message}, candidate=None)
            raise UpdateRefused(refused.code, refused.message) from refused

        own = own_commit_count(self.root)
        if own:
            command = f"git fetch {GIT_URL} tag {release.tag} && git merge {release.tag}"
            raise UpdateRefused(
                LOCAL_COMMITS,
                f"This checkout has {own} commit(s) of its own, so the button leaves it alone. "
                f"Update it from a terminal in {self.root}: {command}  Then run ./start.sh.",
                command=command,
                commits=own,
            )
        running = self.c.running()
        if running:
            raise UpdateRefused(
                BUSY,
                "Still running: " + "; ".join(running) + ". Updating restarts Guaardvark and would stop it. "
                "Wait for it to finish or cancel it, then press Update now again.",
                running=running,
            )

        if _dependencies_change(self.root, release.commit):
            # start.sh installs the changed packages from PyPI and npm after the
            # restart; refused now, before anything is merged or stopped.
            from backend.utils import network_access as na

            na.require_mode(na.INTERNET, "update-apply")

        head = _git(self.root, "rev-parse", "HEAD").stdout.strip()
        branch = _git(self.root, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
        started = time.time()
        job = {
            "tag": release.tag,
            "version": release.version,
            "tag_sha": release.tag_sha,
            "commit": release.commit,
            "candidate_ref": CANDIDATE_REF,
            "from_version": current,
            "from_sha": head,
            "from_branch": branch or None,
            "port": int(os.environ.get("FLASK_PORT", 5000)),
            "started_ts": started,
        }
        _write_json(self._dir / JOB_FILE, job)
        env = dict(os.environ)
        # In the child's environment only: the URL carries the database password.
        env["GUAARDVARK_UPDATE_DATABASE_URL"] = self.c.database_url()
        pid = (self.c.spawn or _spawn_apply)(self.root, env)
        self._save(phase="applying", apply={
            "started_ts": started,
            "pid": pid,
            "step": "starting",
            "from_version": current,
            "from_ref": branch or head,
            "to_version": release.version,
            "edited_files": edited_tracked_files(self.root),
        })
        return self.status()


def _spawn_apply(root: Path, env: Dict[str, str]) -> int:
    """Start scripts/apply_update.py so that it outlives this backend. Its
    working directory is outside the install: stop.sh ends processes whose
    working directory is inside it."""
    script = root / APPLY_SCRIPT
    process = subprocess.Popen(  # noqa: S603 - fixed argv, this install's own script
        [sys.executable, str(script), str(root)],
        cwd="/",
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return process.pid


_service: Optional[UpdateService] = None
_service_lock = threading.Lock()


def get_update_service() -> UpdateService:
    global _service
    with _service_lock:
        if _service is None:
            _service = UpdateService()
        return _service
