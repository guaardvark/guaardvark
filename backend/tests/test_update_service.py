"""backend/services/update_service.py with a throwaway signed origin. No network:
the release lookup and the fetch are pointed at a local repository."""

import json

import pytest

from backend.services import update_service as us
from backend.tests.updater_fixtures import git, needs_ssh_signing
from backend.utils import outbound_policy, release_verify

pytestmark = needs_ssh_signing
# The `origin` fixture: a throwaway signed repository.
pytest_plugins = ["backend.tests.updater_fixtures"]


def _allow(**_kwargs):
    return None


def _service(origin, checkout, tag, **over):
    spawned = []

    def spawn(root, env):
        spawned.append(env)
        return 4242

    collaborators = us.Collaborators(
        refusal=over.get("refusal", _allow),
        latest_tag=over.get("latest_tag", lambda: tag),
        fetch=lambda root, name: us.fetch_candidate(root, name, url=origin.url, protocol="file"),
        running=over.get("running", lambda: []),
        database_url=lambda: "postgresql://u:secret@localhost/db",
        spawn=spawn,
        kind=over.get("kind", lambda root: "checkout"),
        master=over.get("master", lambda: None),
    )
    service = us.UpdateService(checkout, collaborators)
    service.spawned = spawned
    return service


def _checked(origin, checkout, tag="v3.9.0", **over):
    service = _service(origin, checkout, tag, **over)
    service._save(**service.check_now())
    return service


def _refusal(call):
    with pytest.raises(us.UpdateRefused) as caught:
        call()
    return caught.value


# -- the three switches -------------------------------------------------------------------------

def test_web_access_off_refuses_before_anything_else():
    refusal = us.outbound_refusal(internet=lambda: False, locked=lambda: True)
    assert refusal.code == us.WEB_ACCESS_OFF
    assert "Network Access set to Internet" in refusal.message


def test_the_kill_switch_refuses():
    refusal = us.outbound_refusal(internet=lambda: True, locked=lambda: True)
    assert refusal.code == us.KILL_SWITCH_ON
    assert "Turn off Codebase locked" in refusal.message


def test_an_outbound_policy_refusal_names_the_host_and_what_to_change():
    outbound_policy.register_outbound_policy(
        "guard", lambda request: "not on the allow list" if request.host == "github.com" else None
    )
    try:
        refusal = us.outbound_refusal(internet=lambda: True, locked=lambda: False)
    finally:
        outbound_policy.unregister_outbound_policy("guard")
    assert refusal.code == us.NETWORK_GUARD
    assert refusal.extra["host"] == "github.com"
    assert "Allow github.com there" in refusal.message


def test_with_everything_on_and_no_policy_the_check_may_run():
    assert us.outbound_refusal(internet=lambda: True, locked=lambda: False) is None


def test_only_the_two_github_hosts_are_asked_about():
    asked = []

    def policy(host, purpose=""):
        asked.append((host, purpose))
        return outbound_policy.OutboundDecision(True)

    us.outbound_refusal(internet=lambda: True, locked=lambda: False, policy=policy)
    assert asked == [("api.github.com", "update-check"), ("github.com", "update-check")]


def test_a_redirect_to_another_host_is_not_followed():
    import urllib.error
    import urllib.request

    handler = us._PinnedRedirects()
    request = urllib.request.Request(us.LATEST_RELEASE_URL)
    for target in ("https://example.invalid/x", "http://api.github.com/x"):
        with pytest.raises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 302, "Found", {}, target)


# -- check --------------------------------------------------------------------------------------

def test_a_newer_signed_release_becomes_the_candidate(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    state = _service(origin, checkout, "v3.9.0").check_now()
    assert state["phase"] == "available"
    assert state["candidate"]["version"] == "3.9.0"
    assert state["candidate"]["notes_url"].endswith("/releases/tag/v3.9.0")
    assert state["candidate"]["commit"] == git(origin.repo, "rev-parse", "v3.9.0^{commit}")


_NOTES = "# Changelog\n\n## 3.10.0 \u2014 Easy to share\n\n- **Presets.** Tall video.\n\n## 3.9.0 \u2014 Older\n\n- Old.\n"


def test_the_candidate_carries_its_changelog_section_from_the_verified_commit(origin, tmp_path):
    origin.release("3.10.0", files={"CHANGELOG.md": _NOTES})
    checkout = origin.clone(tmp_path / "install")
    # The install's own changelog says something else; it is not what is shown.
    (checkout / "CHANGELOG.md").write_text("# Changelog\n\n## 3.10.0\n\n- Written on this machine.\n")
    candidate = _service(origin, checkout, "v3.10.0").check_now()["candidate"]
    assert candidate["whats_new"] == {
        "version": "3.10.0", "title": "Easy to share", "markdown": "- **Presets.** Tall video.", "truncated": False,
    }


def test_a_release_without_a_changelog_section_has_no_notes(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    assert _service(origin, checkout, "v3.9.0").check_now()["candidate"]["whats_new"] is None


def test_whats_new_for_the_installed_version_reads_the_file_on_disk(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _service(origin, checkout, "v3.9.0")
    assert service.whats_new() is None
    (checkout / "CHANGELOG.md").write_text("# Changelog\n\n## 3.8.0 \u2014 Now\n\n- Here.\n\n## 3.7.0\n\n- Before.\n")
    assert service.whats_new()["markdown"] == "- Here."


def test_the_newest_release_already_installed_fetches_nothing(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    assert _service(origin, checkout, "v3.8.0").check_now()["phase"] == "up_to_date"
    assert git(checkout, "rev-parse", "-q", "--verify", us.CANDIDATE_REF, check=False) == ""


def test_an_unsigned_release_is_refused_and_discarded(origin, tmp_path):
    origin.commit("3.10.0")
    git(origin.repo, "tag", "-a", "-m", "v3.10.0", "v3.10.0")
    checkout = origin.clone(tmp_path / "install")
    refusal = _refusal(_service(origin, checkout, "v3.10.0").check_now)
    assert refusal.code == release_verify.UNSIGNED
    assert git(checkout, "rev-parse", "-q", "--verify", us.CANDIDATE_REF, check=False) == ""
    assert (checkout / "VERSION").read_text().strip() == "3.8.0"


def test_a_release_signed_by_another_key_is_refused(origin, tmp_path):
    origin.release("3.10.0", key=origin.other_key)
    checkout = origin.clone(tmp_path / "install")
    assert _refusal(_service(origin, checkout, "v3.10.0").check_now).code == release_verify.BAD_SIGNATURE


def test_the_fetched_tree_cannot_bring_its_own_signers(origin, tmp_path):
    """A release that lists a new key and is signed with it is judged by the
    installed list, which does not have that key."""
    from backend.tests.updater_fixtures import signer_line

    origin.release(
        "3.10.0", key=origin.other_key,
        files={"packaging/release-signers": signer_line(origin.other_key)},
    )
    checkout = origin.clone(tmp_path / "install")
    assert _refusal(_service(origin, checkout, "v3.10.0").check_now).code == release_verify.BAD_SIGNATURE


def test_without_a_listed_key_github_is_never_asked(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    (checkout / "packaging" / "release-signers").write_text("# none\n")
    asked = []
    service = _service(origin, checkout, "v3.9.0", latest_tag=lambda: asked.append(1) or "v3.9.0")
    refusal = _refusal(service.start_check)
    assert refusal.code == release_verify.NOT_SET_UP
    assert refusal.message.startswith("Updates aren't set up on this install yet")
    assert asked == []
    assert service.status()["set_up"] is False


def test_a_refused_switch_stops_the_check_before_github(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    asked = []
    service = _service(
        origin, checkout, "v3.9.0",
        latest_tag=lambda: asked.append(1) or "v3.9.0",
        refusal=lambda **_: us.outbound_refusal(internet=lambda: False, locked=lambda: False),
    )
    assert _refusal(service.start_check).code == us.WEB_ACCESS_OFF
    assert asked == []
    assert service.status()["phase"] == "refused"


def test_a_container_gets_the_command_and_no_check(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _service(origin, checkout, "v3.9.0", kind=lambda root: "container")
    refusal = _refusal(service.start_check)
    assert refusal.code == us.CONTAINER
    assert refusal.extra["command"] == us.DOCKER_COMMAND
    assert service.status()["container_command"] == us.DOCKER_COMMAND


def test_an_interconnector_client_is_sent_to_its_master_without_asking_github(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    asked = []
    service = _service(origin, checkout, "v3.9.0", master=lambda: "http://master.lan:5000",
                       latest_tag=lambda: asked.append(1) or "v3.9.0")
    refusal = _refusal(service.start_check)
    assert refusal.code == us.INTERCONNECTOR_CLIENT
    assert refusal.extra["master"] == "http://master.lan:5000"
    assert asked == []


def test_a_complete_clone_is_not_made_shallow_by_the_fetch(origin, tmp_path):
    import subprocess

    checkout = tmp_path / "full"
    subprocess.run(["git", "clone", "-q", "--branch", "v3.8.0", origin.url, str(checkout)], check=True, capture_output=True)
    us.fetch_candidate(checkout, "v3.9.0", url=origin.url, protocol="file")
    assert git(checkout, "rev-parse", "--is-shallow-repository") == "false"


def test_the_fetch_refuses_any_protocol_but_the_one_named(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    refusal = _refusal(lambda: us.fetch_candidate(checkout, "v3.9.0", url=origin.url, protocol="https"))
    assert refusal.code == us.FETCH_FAILED


# -- apply --------------------------------------------------------------------------------------

def test_apply_takes_only_the_verified_candidate(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    status = service.start_apply()
    assert status["phase"] == "applying"
    job = json.loads((checkout / "data" / "updater" / "job.json").read_text())
    assert job["tag"] == "v3.9.0"
    assert job["commit"] == git(origin.repo, "rev-parse", "v3.9.0^{commit}")
    assert job["from_sha"] == git(checkout, "rev-parse", "HEAD")
    assert job["from_branch"] == "main"
    assert "secret" not in json.dumps(job)
    assert service.spawned[0]["GUAARDVARK_UPDATE_DATABASE_URL"].endswith("/db")


def test_apply_without_a_check_is_refused(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    assert _refusal(_service(origin, checkout, "v3.9.0").start_apply).code == us.NO_CANDIDATE


def test_apply_ignores_a_candidate_written_into_the_state_file(origin, tmp_path):
    """Editing the state file cannot make an unverified ref installable."""
    origin.release("3.10.0", key=origin.other_key)
    checkout = origin.clone(tmp_path / "install")
    service = _service(origin, checkout, "v3.10.0")
    us.fetch_candidate(checkout, "v3.10.0", url=origin.url, protocol="file")
    service._save(phase="available", candidate={"tag": "v3.10.0", "version": "3.10.0"})
    assert _refusal(service.start_apply).code == release_verify.BAD_SIGNATURE
    assert service.spawned == []
    assert git(checkout, "rev-parse", "-q", "--verify", us.CANDIDATE_REF, check=False) == ""


def test_apply_says_what_is_running(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout, running=lambda: ["video_render on the GPU", "background task train_lora"])
    refusal = _refusal(service.start_apply)
    assert refusal.code == us.BUSY
    assert "video_render on the GPU; background task train_lora" in refusal.message
    assert service.spawned == []
    assert service.status()["phase"] == "available"


def test_a_checkout_with_its_own_commits_gets_the_terminal_command(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    (checkout / "mine.txt").write_text("mine")
    git(checkout, "add", "mine.txt")
    git(checkout, "commit", "-q", "-m", "mine")
    service = _checked(origin, checkout)
    refusal = _refusal(service.start_apply)
    assert refusal.code == us.LOCAL_COMMITS
    assert refusal.extra["command"] == f"git fetch {us.GIT_URL} tag v3.9.0 && git merge v3.9.0"
    assert service.spawned == []


def test_apply_is_refused_again_by_a_switch_turned_since_the_check(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    service.c.refusal = lambda **_: us.outbound_refusal(internet=lambda: True, locked=lambda: True)
    assert _refusal(service.start_apply).code == us.KILL_SWITCH_ON
    assert service.spawned == []


def test_a_second_apply_is_refused_while_one_runs(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    service.c.spawn = lambda root, env: __import__("os").getpid()
    service.start_apply()
    assert _refusal(service.start_apply).code == us.ALREADY_RUNNING


def test_the_journal_outcome_becomes_the_status(origin, tmp_path):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    started = service.start_apply()["apply"]["started_ts"]
    (checkout / "data" / "updater" / "journal.json").write_text(json.dumps({
        "pid": 4242, "started_ts": started, "ts": started, "step": "rollback", "outcome": "rolled_back",
        "message": "went back", "stashed_files": ["a.py"], "backup_path": "/x/before.dump",
    }))
    status = service.status()
    assert status["phase"] == "rolled_back"
    assert status["apply"]["message"] == "went back"
    assert status["apply"]["stashed_files"] == ["a.py"]
    assert status["candidate"] is None


def test_an_apply_whose_process_vanished_is_reported_with_the_way_back(origin, tmp_path, monkeypatch):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    service.start_apply()
    monkeypatch.setattr(us, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(us, "_INTERRUPTED_AFTER_S", -1)
    status = service.status()
    assert status["phase"] == "failed"
    assert "git checkout main" in status["apply"]["message"]


def test_an_apply_cut_off_while_moving_files_names_their_folder(origin, tmp_path, monkeypatch):
    checkout = origin.clone(tmp_path / "install")
    service = _checked(origin, checkout)
    started = service.start_apply()["apply"]["started_ts"]
    (checkout / "data" / "updater" / "journal.json").write_text(json.dumps({
        "pid": 4242, "started_ts": started, "ts": started, "step": "stash",
        "stash": "a" * 40, "stashed_files": ["VERSION"], "moved_files": ["api/new.py"], "moved_to": "/x/set-aside/1",
    }))
    monkeypatch.setattr(us, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(us, "_INTERRUPTED_AFTER_S", -1)
    message = service.status()["apply"]["message"]
    assert "/x/set-aside/1" in message and "a" * 12 in message
