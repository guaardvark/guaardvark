"""backend/utils/release_verify.py against a throwaway signed repository."""

from pathlib import Path

import pytest

from backend.tests.updater_fixtures import git, needs_ssh_signing, signer_line
from backend.utils import release_verify as rv

pytestmark = needs_ssh_signing
# The `origin` fixture: a throwaway signed repository.
pytest_plugins = ["backend.tests.updater_fixtures"]

REPO_ROOT = Path(__file__).resolve().parents[2]


def _signers(origin):
    return origin.repo / "packaging" / "release-signers"


def _refused(origin, ref, tag, installed="3.8.0", signers=None):
    with pytest.raises(rv.ReleaseRefused) as caught:
        rv.verify_release_tag(origin.repo, ref, tag, signers or _signers(origin), installed)
    return caught.value.code


def test_a_newer_release_signed_with_the_release_key_is_accepted(origin):
    release = rv.verify_release_tag(origin.repo, "refs/tags/v3.9.0", "v3.9.0", _signers(origin), "3.8.0")
    assert (release.tag, release.version) == ("v3.9.0", "3.9.0")
    assert release.commit == git(origin.repo, "rev-parse", "v3.9.0^{commit}")
    assert release.tag_sha == git(origin.repo, "rev-parse", "v3.9.0")


def test_no_listed_key_means_updates_are_not_set_up(origin, tmp_path):
    empty = tmp_path / "signers"
    empty.write_text("# no key yet\n")
    assert _refused(origin, "refs/tags/v3.9.0", "v3.9.0", signers=empty) == rv.NOT_SET_UP
    assert _refused(origin, "refs/tags/v3.9.0", "v3.9.0", signers=tmp_path / "missing") == rv.NOT_SET_UP


def test_the_refusal_without_a_key_says_updates_are_not_set_up(origin, tmp_path):
    empty = tmp_path / "signers"
    empty.write_text("")
    with pytest.raises(rv.ReleaseRefused) as caught:
        rv.verify_release_tag(origin.repo, "refs/tags/v3.9.0", "v3.9.0", empty, "3.8.0")
    assert caught.value.message.startswith("Updates aren't set up on this install yet")


def test_an_unsigned_annotated_tag_is_refused(origin):
    git(origin.repo, "tag", "-a", "-m", "v3.9.1", "v3.9.1")
    assert _refused(origin, "refs/tags/v3.9.1", "v3.9.1") == rv.UNSIGNED


def test_a_lightweight_tag_and_a_branch_tip_are_refused(origin):
    git(origin.repo, "tag", "v3.9.2")
    assert _refused(origin, "refs/tags/v3.9.2", "v3.9.2") == rv.NOT_A_RELEASE
    assert _refused(origin, "refs/heads/main", "v3.9.0") == rv.NOT_A_RELEASE


def test_a_tag_signed_by_another_key_is_refused(origin):
    origin.release("3.10.0", key=origin.other_key)
    assert _refused(origin, "refs/tags/v3.10.0", "v3.10.0") == rv.BAD_SIGNATURE


def test_an_older_or_equal_release_is_refused(origin):
    assert _refused(origin, "refs/tags/v3.7.0", "v3.7.0") == rv.NOT_NEWER
    assert _refused(origin, "refs/tags/v3.8.0", "v3.8.0") == rv.NOT_NEWER


def test_an_old_signed_tag_served_under_a_newer_name_is_refused(origin):
    assert _refused(origin, "refs/tags/v3.9.0", "v3.10.0") == rv.NAME_MISMATCH


def test_a_tag_whose_commit_carries_another_version_is_refused(origin):
    origin.sign("v3.11.0")  # the commit's VERSION is still 3.9.0
    assert _refused(origin, "refs/tags/v3.11.0", "v3.11.0") == rv.VERSION_MISMATCH


def test_a_tag_altered_after_signing_is_refused(origin):
    import subprocess

    body = subprocess.run(
        ["git", "-C", str(origin.repo), "cat-file", "tag", "v3.9.0"], capture_output=True, check=True
    ).stdout.replace(b"tagger t ", b"tagger x ", 1)
    sha = subprocess.run(
        ["git", "-C", str(origin.repo), "hash-object", "-t", "tag", "-w", "--stdin"],
        input=body, capture_output=True, check=True,
    ).stdout.decode().strip()
    git(origin.repo, "update-ref", "refs/tags/altered", sha)
    assert _refused(origin, "refs/tags/altered", "v3.9.0") == rv.BAD_SIGNATURE


def test_a_key_listed_for_another_namespace_or_principal_does_not_count(origin, tmp_path):
    wrong_namespace = tmp_path / "ns"
    wrong_namespace.write_text(signer_line(origin.release_key, namespace="file"))
    assert _refused(origin, "refs/tags/v3.9.0", "v3.9.0", signers=wrong_namespace) == rv.BAD_SIGNATURE
    wrong_principal = tmp_path / "principal"
    wrong_principal.write_text(signer_line(origin.release_key, principal="someone-else"))
    assert _refused(origin, "refs/tags/v3.9.0", "v3.9.0", signers=wrong_principal) == rv.NOT_SET_UP


def test_pre_release_names_are_not_releases(origin):
    assert _refused(origin, "refs/tags/v3.9.0", "v3.9.0-rc1") == rv.NOT_A_RELEASE
    assert rv.parse_tag("v3.9.0") == (3, 9, 0)
    assert rv.parse_tag("3.9.0") is None
    assert rv.parse_version("3.10.0") > rv.parse_version("3.9.9")


def test_every_line_of_the_shipped_signers_file_is_a_release_key():
    """Only keys for the release principal, limited to git signatures, belong in the file."""
    path = REPO_ROOT / rv.SIGNERS_RELPATH
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines == rv.signer_keys(path)
    for line in lines:
        assert line.split()[0] == rv.PRINCIPAL
        assert 'namespaces="git"' in line
        assert "cert-authority" not in line
