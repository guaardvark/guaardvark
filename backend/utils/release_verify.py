"""Decide whether a fetched git tag is a genuine Guaardvark release.

A release is a signed, annotated tag ``vX.Y.Z``. It is accepted only when all
of these hold:

* the object is an annotated tag that points at a commit;
* it carries an SSH signature that ``ssh-keygen -Y verify`` accepts against
  the allowed-signers file of the *installed* version
  (``packaging/release-signers``), for the principal ``guaardvark-release``
  in the namespace git signs tags in;
* the name written inside the signed tag is the name that was asked for, so
  an old signed release cannot be served under a newer name;
* the ``VERSION`` file in the tagged commit says the same version;
* that version is higher than the installed one.

``ssh-keygen`` is called directly, not ``git verify-tag``: git picks the
verifier from the signature's armour, so a tag signed with any OpenPGP key in
the local keyring would pass there, and git's own configuration could point
verification at another signers file.

Standard library only, and no imports from the rest of the backend: the
detached updater (scripts/apply_update.py) loads this file by path with
whatever Python started it.

    python release_verify.py <checkout> <ref> <tag> [--installed X.Y.Z]

prints the verified version and commit, or the refusal, and exits 0 or 1.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

SIGNERS_RELPATH = Path("packaging") / "release-signers"
PRINCIPAL = "guaardvark-release"
# The namespace git signs commits and tags in.
NAMESPACE = "git"
SSH_SIGNATURE_BEGIN = b"-----BEGIN SSH SIGNATURE-----"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_KEY_TYPE_RE = re.compile(r"^(ssh-|sk-|ecdsa-)")
_GIT_TIMEOUT_S = 60

NOT_SET_UP = "not_set_up"
TOOL_MISSING = "tool_missing"
NOT_A_RELEASE = "not_a_release"
UNSIGNED = "unsigned"
BAD_SIGNATURE = "bad_signature"
NAME_MISMATCH = "name_mismatch"
VERSION_MISMATCH = "version_mismatch"
NOT_NEWER = "not_newer"

NOT_SET_UP_MESSAGE = (
    "Updates aren't set up on this install yet. This version doesn't carry a release "
    "key to check updates against; a newer version of Guaardvark will."
)
_NOTHING_CHANGED = " Nothing on this install was changed."


class ReleaseRefused(Exception):
    """The tag is not a release this install accepts. ``code`` is one of the
    constants above; the message is written for the person at the screen."""

    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        # The verifier's own output, for the log. Not shown to the person.
        self.detail = detail


@dataclass(frozen=True)
class VerifiedRelease:
    tag: str
    version: str
    tag_sha: str
    commit: str


def parse_version(text: Optional[str]) -> Optional[Tuple[int, int, int]]:
    """``X.Y.Z`` as a tuple, or None for anything else (pre-releases included)."""
    match = _VERSION_RE.match((text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def parse_tag(text: Optional[str]) -> Optional[Tuple[int, int, int]]:
    """``vX.Y.Z`` as a tuple, or None."""
    match = _TAG_RE.match((text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def signers_path(root) -> Path:
    return Path(root) / SIGNERS_RELPATH


def signer_keys(path) -> List[str]:
    """The lines of an allowed-signers file that list a key for the release
    principal. Empty when the file is missing or lists none."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    keys = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if PRINCIPAL not in fields[0].split(","):
            continue
        if any(_KEY_TYPE_RE.match(field) for field in fields[1:-1]):
            keys.append(line)
    return keys


def _git(repo, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, timeout=_GIT_TIMEOUT_S, check=False,
    )


def _tag_header(payload: bytes, name: str) -> Optional[str]:
    head = payload.split(b"\n\n", 1)[0].decode("utf-8", "replace")
    for line in head.splitlines():
        key, _, value = line.partition(" ")
        if key == name:
            return value.strip()
    return None


def _signature_accepted(payload: bytes, signature: bytes, signers: Path) -> Tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="guaardvark-release-") as tmp:
        sig_file = Path(tmp) / "tag.sig"
        sig_file.write_bytes(signature)
        done = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(signers), "-I", PRINCIPAL,
             "-n", NAMESPACE, "-s", str(sig_file)],
            input=payload, capture_output=True, timeout=_GIT_TIMEOUT_S, check=False,
        )
    detail = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    return done.returncode == 0, detail


def verify_release_tag(repo, ref: str, expected_tag: str, signers,
                       installed_version: Optional[str]) -> VerifiedRelease:
    """Return the release ``ref`` holds, or raise :class:`ReleaseRefused`.

    ``ref`` names the fetched tag object in ``repo``. ``signers`` is the
    allowed-signers file of the installed version. ``installed_version`` is
    the version to beat; None skips that comparison (a first install has none).
    """
    signers = Path(signers)
    if not signer_keys(signers):
        raise ReleaseRefused(NOT_SET_UP, NOT_SET_UP_MESSAGE)
    for tool in ("git", "ssh-keygen"):
        if shutil.which(tool) is None:
            raise ReleaseRefused(
                TOOL_MISSING,
                f"Checking an update needs {tool}, which isn't installed here. "
                f"Install it (OpenSSH 8.2 or newer for ssh-keygen), then check again.",
            )
    wanted = parse_tag(expected_tag)
    if wanted is None:
        raise ReleaseRefused(
            NOT_A_RELEASE, f"'{expected_tag}' isn't a release name this install understands." + _NOTHING_CHANGED
        )

    kind = _git(repo, "cat-file", "-t", ref)
    if kind.returncode != 0 or kind.stdout.strip() != b"tag":
        raise ReleaseRefused(
            NOT_A_RELEASE,
            f"{expected_tag} isn't a signed release tag, so it wasn't installed." + _NOTHING_CHANGED,
        )
    tag_sha = _git(repo, "rev-parse", "--verify", ref).stdout.decode().strip()
    raw = _git(repo, "cat-file", "tag", ref).stdout

    cut = raw.find(SSH_SIGNATURE_BEGIN)
    if cut < 0:
        raise ReleaseRefused(
            UNSIGNED,
            f"{expected_tag} doesn't carry the Guaardvark release signature, so it wasn't installed."
            + _NOTHING_CHANGED,
        )
    payload, signature = raw[:cut], raw[cut:]

    accepted, detail = _signature_accepted(payload, signature, signers)
    if not accepted:
        raise ReleaseRefused(
            BAD_SIGNATURE,
            f"{expected_tag} wasn't signed with the Guaardvark release key, so it wasn't installed."
            + _NOTHING_CHANGED,
            detail=detail,
        )

    if _tag_header(payload, "type") != "commit" or _tag_header(payload, "tag") != expected_tag:
        raise ReleaseRefused(
            NAME_MISMATCH,
            f"The download offered as {expected_tag} is a different signed release "
            f"({_tag_header(payload, 'tag') or 'unnamed'}), so it wasn't installed." + _NOTHING_CHANGED,
        )
    commit = _tag_header(payload, "object") or ""

    version_file = _git(repo, "show", f"{commit}:VERSION")
    version = version_file.stdout.decode("utf-8", "replace").strip() if version_file.returncode == 0 else ""
    if parse_version(version) != wanted:
        raise ReleaseRefused(
            VERSION_MISMATCH,
            f"{expected_tag} says it is version {version or 'unknown'} inside, so it wasn't installed."
            + _NOTHING_CHANGED,
        )

    if installed_version is not None:
        installed = parse_version(installed_version)
        if installed is None or wanted <= installed:
            raise ReleaseRefused(
                NOT_NEWER,
                f"{expected_tag} isn't newer than the version installed here ({installed_version}), "
                "so there is nothing to update to.",
            )
    return VerifiedRelease(tag=expected_tag, version=version, tag_sha=tag_sha, commit=commit)


def main(argv: List[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Verify a fetched release tag against this checkout's signers file.")
    parser.add_argument("checkout")
    parser.add_argument("ref")
    parser.add_argument("tag")
    parser.add_argument("--installed", default=None, help="version the release must be newer than")
    parser.add_argument("--signers", default=None, help="allowed-signers file (default: the checkout's own)")
    args = parser.parse_args(argv)
    signers = Path(args.signers) if args.signers else signers_path(args.checkout)
    try:
        release = verify_release_tag(args.checkout, args.ref, args.tag, signers, args.installed)
    except ReleaseRefused as refused:
        print(f"refused ({refused.code}): {refused.message}", file=sys.stderr)
        return 1
    print(f"{release.tag} {release.version} {release.commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
