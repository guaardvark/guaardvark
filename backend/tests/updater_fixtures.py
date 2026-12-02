"""A throwaway signed repository for the updater tests: keys made on the spot
in a temp directory, never a key from this machine or from the repository."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

needs_ssh_signing = pytest.mark.skipif(
    shutil.which("ssh-keygen") is None or shutil.which("git") is None,
    reason="needs git and ssh-keygen",
)

_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=_ENV, check=check
    ).stdout.strip()


def make_key(directory: Path, name: str) -> Path:
    path = directory / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)], check=True)
    return path


def signer_line(key: Path, principal: str = "guaardvark-release", namespace: str = "git") -> str:
    kind, blob = key.with_suffix(".pub").read_text().split()[:2]
    return f'{principal} namespaces="{namespace}" {kind} {blob}\n'


class SignedOrigin:
    """A repository whose commits each set VERSION, tagged as asked."""

    def __init__(self, root: Path):
        self.root = root
        self.keys = root / "keys"
        self.repo = root / "origin"
        self.keys.mkdir(parents=True)
        self.release_key = make_key(self.keys, "release")
        self.other_key = make_key(self.keys, "other")
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True, env=_ENV)
        (self.repo / "packaging").mkdir()
        (self.repo / "packaging" / "release-signers").write_text(signer_line(self.release_key))
        (self.repo / ".gitignore").write_text("data/\nlogs/\n")

    @property
    def url(self) -> str:
        return f"file://{self.repo}"

    def commit(self, version: str, files=None) -> str:
        (self.repo / "VERSION").write_text(version + "\n")
        for name, text in (files or {}).items():
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", version)
        return git(self.repo, "rev-parse", "HEAD")

    def sign(self, tag: str, key: Path = None) -> None:
        key = key or self.release_key
        git(self.repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub", "tag", "-s", "-m", tag, tag)

    def release(self, version: str, key: Path = None, files=None) -> str:
        commit = self.commit(version, files)
        self.sign(f"v{version}", key)
        return commit

    def clone(self, dest: Path, tag: str = "v3.8.0") -> Path:
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", "--branch", tag, self.url, str(dest)],
            check=True, env=_ENV, capture_output=True,
        )
        git(dest, "checkout", "-q", "-b", "main")
        git(dest, "update-ref", "refs/remotes/origin/main", "HEAD")
        return dest


@pytest.fixture
def origin(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(name, _ENV[name])
    made = SignedOrigin(tmp_path / "signed")
    made.release("3.7.0")
    made.release("3.8.0")
    made.release("3.9.0")
    return made
