#!/usr/bin/env python3
"""Do a release in the one order that works, and refuse any other.

    scripts/release.py                 dry run: every check that only reads, and
                                       every command the real run would use
    scripts/release.py --go            do it
    scripts/release.py --resume        carry on a run that stopped part-way

The steps, in order. Each one checks its own preconditions against the real
state of the repository and the remote, not against what an earlier step said,
and refuses with a sentence saying what to fix:

  1. preflight   clean tree on main, level with the remote, VERSION above the
                 latest tag, a CHANGELOG section for it
  2. guards      check_portable.sh and check_inbound.py over what would be pushed
  3. tag         scripts/sign_release_tag.sh (the hardware key is touched here),
                 then the tag is verified with the updater's own code
  4. push        main and the tag in one atomic push; never forced
  5. publish     the tag's workflows finish, then PyPI serves the version
  6. release     gh release create --verify-tag --latest, notes from CHANGELOG
  7. site        the version-bearing pages of the website; deployed only with
                 --deploy-site
  8. issues      open issues the CHANGELOG section names; closed only with
                 --close-issues

Main and the tag travel together because install.sh and the updater accept only
a release whose tag is signed by a key in packaging/release-signers: main on its
own would publish an installer with no release it can accept.

Nothing here announces a release. Standard library only.

Settings that differ per clone come from arguments or git config, never from
this file:

    git config guaardvark.releaseKey <key file>        the signing key
    git config guaardvark.siteDir <dir>                the website's web root
    git config guaardvark.siteDeployCommand <command>  how that site is deployed

A run keeps a journal in the git directory (release-journal/vX.Y.Z.json), which
is what --resume reads.
"""
from __future__ import annotations

import argparse
import datetime
import html
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# The run imports the guard's modules and starts its scripts; neither may leave
# compiled files behind in a tree that preflight has just found clean.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "guaardvark"
CANONICAL_REMOTE = "guaardvark/guaardvark"
DEFAULT_PYPI_URL = "https://pypi.org/pypi/" + PACKAGE + "/{version}/json"
DEFAULT_SITE_URL = "https://guaardvark.com"
USER_AGENT = "guaardvark-release-script"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_SEMVER = r"\d+\.\d+\.\d+"

# Printed by preflight. They are the parts of a release no command can check.
REMINDERS = (
    "The CHANGELOG section covers everything since the previous tag, with anything a person must do "
    "before updating listed first.",
    "Every inbound-guard hold in the range has been read by the owner, not only approved.",
    "The hardware release key is plugged in, and its public half is registered on GitHub as a signing "
    "key so the tag shows Verified.",
    "Nothing is announced until PyPI serves the version; the GitHub release and the website follow in "
    "that order.",
    "Docker images are built by the same tag; a failed image build stops the run before the GitHub release.",
)


class Refusal(Exception):
    """A step will not run. Each reason is one plain sentence saying what to fix."""

    def __init__(self, *reasons: str):
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


# -- small helpers -------------------------------------------------------------

def sh(cmd: Sequence[str], *, cwd: Optional[Path] = None, capture: bool = True,
       env: Optional[dict] = None) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), cwd=str(cwd or ROOT), text=True, check=False, env=env,
                          capture_output=capture)


def git(*args: str) -> subprocess.CompletedProcess:
    return sh(["git", "-C", str(ROOT), *args])


def git_out(*args: str) -> str:
    done = git(*args)
    return done.stdout.strip() if done.returncode == 0 else ""


def quote(cmd: Sequence[str]) -> str:
    return " ".join(shlex.quote(str(part)) for part in cmd)


def parse_version(text: str) -> Optional[Tuple[int, int, int]]:
    match = _VERSION_RE.match((text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def say(text: str = "") -> None:
    print(text, flush=True)


def load_release_verify():
    """The updater's verifier, loaded by path the way the detached updater loads it."""
    path = ROOT / "backend" / "utils" / "release_verify.py"
    spec = importlib.util.spec_from_file_location("release_verify", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules["release_verify"] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


# -- CHANGELOG -----------------------------------------------------------------

def changelog_sections(text: str) -> List[Tuple[str, str, str]]:
    """``(version, title, body)`` for each ``## X.Y.Z — title`` section, in file order."""
    sections = []
    heading = re.compile(r"^##\s+v?(" + _SEMVER + r")\b[ \t]*(?:[—–:-]+[ \t]*)?(.*)$", re.M)
    matches = list(heading.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append((match.group(1), match.group(2).strip(), text[match.end():end].strip()))
    return sections


def changelog_section(text: str, version: str) -> Optional[Tuple[str, str]]:
    for found, title, body in changelog_sections(text):
        if found == version:
            return title, body
    return None


def issue_refs(body: str) -> Dict[int, bool]:
    """Issue numbers a CHANGELOG section names, mapped to whether it says the
    release fixes them. ``#445-#451`` counts as every number in the range."""
    refs: Dict[int, bool] = {}
    pattern = re.compile(r"(?:\b(fix(?:e[sd])?|close[sd]?|resolve[sd]?)\s+)?#(\d+)(?:\s*[-–]\s*#(\d+))?", re.I)
    for match in pattern.finditer(body):
        first, last = int(match.group(2)), int(match.group(3) or match.group(2))
        if not 0 <= last - first <= 50:
            last = first
        for number in range(first, last + 1):
            refs[number] = refs.get(number, False) or bool(match.group(1))
    return refs


# -- the website ---------------------------------------------------------------

# Places where a page states the current version as a bare fact, so the number
# can be replaced without rewriting a sentence around it. Each is
# (glob under the web root, pattern, replacement, what it is). ``{v}`` is the
# new version and ``{date}`` its release date written out.
SITE_RULES = (
    ("**/*.html", r'("softwareVersion":\s*")' + _SEMVER + r'(")', r"\g<1>{v}\g<2>", "structured-data softwareVersion"),
    ("download/index.html", r"(Download &middot; v)" + _SEMVER, r"\g<1>{v}", "download page eyebrow"),
    ("download/index.html", r"Updated for v" + _SEMVER + r" on [A-Z][a-z]+ \d{1,2}, \d{4}",
     "Updated for v{v} on {date}", "download page date line"),
    ("download/index.html", r"(primary path for <strong>v)" + _SEMVER + r"(</strong>)", r"\g<1>{v}\g<2>",
     "download page install path"),
    ("download/index.html", r"(Tagged releases: <a href=\"[^\"]*/releases/tag/v)" + _SEMVER + r"(\"[^>]*>v)"
     + _SEMVER + r"(</a>)", r"\g<1>{v}\g<2>{v}\g<3>", "download page release link"),
    ("changelog/index.html", r"(Latest is <strong>v)" + _SEMVER + r"(</strong>)", r"\g<1>{v}\g<2>",
     "changelog page latest line"),
)

# A sentence that calls a version the latest. The ones SITE_RULES cannot rewrite
# describe the release in words, so a person rewrites them; until then the site
# is not deployed, because it would name an old version as the current one.
STALE_CLAIM = re.compile(
    r"(?i)(latest release|current release|latest is|download guaardvark|primary path for)"
    r"(?:\s|<[^>]+>|[:,]|&\w+;)*v?(" + _SEMVER + r")")
SITE_TEXT_SUFFIXES = {".html", ".txt", ".md", ".xml", ".json"}
CHANGELOG_ENTRY_ANCHOR = '<div class="changelog-entry">'


def _inline_html(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" rel="noopener">\1</a>', out)
    return out


def changelog_bullets(body: str) -> List[Tuple[int, str]]:
    """``(depth, text)`` per bullet, wrapped lines joined."""
    bullets: List[Tuple[int, str]] = []
    for raw in body.splitlines():
        match = re.match(r"^(\s*)[-*]\s+(.*)$", raw)
        if match:
            bullets.append((1 if len(match.group(1)) >= 2 else 0, match.group(2).strip()))
        elif raw.strip() and bullets:
            bullets[-1] = (bullets[-1][0], bullets[-1][1] + " " + raw.strip())
    return bullets


def site_changelog_entry(version: str, date_iso: str, body: str, release_url: str) -> str:
    """The CHANGELOG section as an entry in the site changelog's markup. It is the
    full section, a starting point for the owner to shorten."""
    pad = "    "
    lines = [f'{pad}<div class="changelog-entry">',
             f'{pad}  <div class="changelog-entry__header">',
             f'{pad}    <span class="changelog-entry__version">v{version}</span>',
             f'{pad}    <span class="changelog-entry__date">{date_iso}</span>',
             f"{pad}  </div>",
             f'{pad}  <div class="changelog-entry__group">',
             f"{pad}    <h4>Release notes</h4>",
             f"{pad}    <ul>"]
    nested = False
    for depth, text in changelog_bullets(body):
        if depth and not nested:
            lines.append(f"{pad}      <ul>")
        if not depth and nested:
            lines.append(f"{pad}      </ul>")
        nested = bool(depth)
        lines.append(f"{pad}      {'  ' if depth else ''}<li>{_inline_html(text)}</li>")
    if nested:
        lines.append(f"{pad}      </ul>")
    lines += [f'{pad}      <li>Full notes: <a href="{release_url}" rel="noopener">GitHub v{version}</a></li>',
              f"{pad}    </ul>", f"{pad}  </div>", f"{pad}</div>", "", ""]
    return "\n".join(lines)


def plan_site(site: Path, version: str, date_iso: str, body: str, release_url: str):
    """What the site step would write: ``(changes, stale)`` where changes maps a
    file to ``(new text, [what changed])`` and stale lists ``file:line: excerpt``
    for sentences that still call an older version the latest."""
    new = parse_version(version)
    day = datetime.date.fromisoformat(date_iso)
    long_date = f"{day:%B} {day.day}, {day.year}"
    texts: Dict[Path, str] = {}
    notes: Dict[Path, List[str]] = {}

    def read(path: Path) -> str:
        if path not in texts:
            texts[path] = path.read_text(encoding="utf-8", errors="surrogateescape")
        return texts[path]

    for pattern, regex, replacement, what in SITE_RULES:
        compiled = re.compile(regex)
        filled = replacement.replace("{v}", version).replace("{date}", long_date)
        for path in sorted(site.glob(pattern)):
            if not path.is_file():
                continue
            before = read(path)
            after, count = compiled.subn(filled, before)
            if count and after != before:
                texts[path] = after
                notes.setdefault(path, []).append(f"{what} ({count})")

    page = site / "changelog" / "index.html"
    if page.is_file():
        text = read(page)
        if f'changelog-entry__version">v{version}<' not in text and CHANGELOG_ENTRY_ANCHOR in text:
            entry = site_changelog_entry(version, date_iso, body, release_url).lstrip()
            texts[page] = text.replace(CHANGELOG_ENTRY_ANCHOR, entry + "    " + CHANGELOG_ENTRY_ANCHOR, 1)
            notes.setdefault(page, []).append(f"new v{version} entry from the CHANGELOG section")

    stale: List[str] = []
    for path in sorted(site.rglob("*")):
        if not path.is_file() or path.suffix not in SITE_TEXT_SUFFIXES:
            continue
        text = texts[path] if path in texts else path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for match in STALE_CLAIM.finditer(line):
                claimed = parse_version(match.group(2))
                if claimed and new and claimed < new:
                    start = max(0, match.start() - 30)
                    stale.append(f"{path.relative_to(site)}:{number}: …{line[start:match.end() + 50].strip()}…")
    changes = {path: (texts[path], notes[path]) for path in notes}
    return changes, stale


# -- the run -------------------------------------------------------------------

class Run:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.go: bool = args.go
        self.remote: str = args.remote
        self.branch: str = args.branch
        self.version = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").is_file() else ""
        self.tag = f"v{self.version}"
        self.sha = git_out("rev-parse", "--verify", f"refs/heads/{self.branch}^{{commit}}")
        changelog = ROOT / "CHANGELOG.md"
        self.changelog = changelog.read_text(encoding="utf-8") if changelog.is_file() else ""
        common = Path(git_out("rev-parse", "--path-format=absolute", "--git-common-dir") or ROOT / ".git")
        self.common_dir = common
        self.journal_path = Path(args.journal) if args.journal else common / "release-journal" / f"{self.tag}.json"
        self.journal: dict = {}
        self._verifier = None

    # journal
    def load_journal(self) -> None:
        if self.journal_path.is_file():
            self.journal = json.loads(self.journal_path.read_text(encoding="utf-8"))

    def record(self, step: str, status: str, detail: object = "") -> None:
        if not self.go:
            return
        self.journal.setdefault("version", self.version)
        self.journal.setdefault("commit", self.sha)
        self.journal.setdefault("steps", {})[step] = {
            "status": status, "detail": detail,
            "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.journal_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.journal, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.journal_path)

    def done(self, step: str) -> bool:
        return self.journal.get("steps", {}).get(step, {}).get("status") == "done"

    # commands
    def do(self, cmd: Sequence[str], *, cwd: Optional[Path] = None, capture: bool = False,
           env: Optional[dict] = None) -> Optional[subprocess.CompletedProcess]:
        """Run a command that changes something. A dry run prints it instead."""
        if not self.go:
            say(f"    would run: {quote(cmd)}")
            return None
        say(f"    $ {quote(cmd)}")
        return sh(cmd, cwd=cwd, capture=capture, env=env)

    def gh(self, *args: str) -> List[str]:
        cmd = [self.args.gh, *args]
        slug = self.repo_slug()
        if slug:
            cmd += ["-R", slug]
        return cmd

    def remote_url(self) -> str:
        return git_out("remote", "get-url", self.remote)

    def repo_slug(self) -> str:
        match = re.search(r"github\.com[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", self.remote_url())
        return match.group(1) if match else ""

    def release_url(self) -> str:
        return f"https://github.com/{self.repo_slug() or CANONICAL_REMOTE}/releases/tag/{self.tag}"

    def ls_remote(self, ref: str) -> Optional[str]:
        """The remote's value for ``ref``; '' when it has none, None when unreachable."""
        done = git("ls-remote", self.remote, ref)
        if done.returncode != 0:
            return None
        for line in done.stdout.splitlines():
            sha, _, name = line.partition("\t")
            if name == ref:
                return sha
        return ""

    def local_tag(self) -> str:
        return git_out("rev-parse", "-q", "--verify", f"refs/tags/{self.tag}")

    def release_tags(self, lines: Sequence[str]) -> List[Tuple[int, int, int]]:
        found = []
        for line in lines:
            name = line.strip().rsplit("refs/tags/", 1)[-1]
            if name.startswith("v") and not name.endswith("^{}") and parse_version(name[1:]):
                found.append(parse_version(name[1:]))
        return sorted(set(found))  # type: ignore[arg-type]

    def previous_version(self) -> str:
        """The highest released version below this one, from local tags."""
        mine = parse_version(self.version)
        older = [v for v in self.release_tags(git_out("tag", "--list", "v*").splitlines()) if mine and v < mine]
        return ".".join(str(part) for part in older[-1]) if older else ""

    def section(self) -> Tuple[str, str]:
        return changelog_section(self.changelog, self.version) or ("", "")

    def release_key(self) -> str:
        key = self.args.key or os.environ.get("GUAARDVARK_RELEASE_KEY") or git_out("config", "--get", "guaardvark.releaseKey")
        return os.path.expanduser(key) if key else ""

    def pypi_serves(self) -> Tuple[bool, str]:
        url = self.args.pypi_url.format(version=self.version)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                served = json.load(response).get("info", {}).get("version")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return False, f"{url}: {exc}"
        return served == self.version, f"{url} serves {served}"

    def verify_tag(self) -> str:
        """Check the local tag the way an install will, or raise Refusal."""
        if self._verifier is None:
            self._verifier = load_release_verify()
        rv = self._verifier
        previous = self.previous_version()
        try:
            release = rv.verify_release_tag(ROOT, f"refs/tags/{self.tag}", self.tag, rv.signers_path(ROOT),
                                            previous or None)
        except rv.ReleaseRefused as refused:
            raise Refusal(f"{self.tag} does not verify against packaging/release-signers: {refused.message} "
                          f"{refused.detail}".strip())
        if release.commit != self.sha:
            raise Refusal(f"{self.tag} points at {release.commit[:12]}, but {self.branch} is {self.sha[:12]}. "
                          f"A release tag sits on the commit that is pushed with it.")
        note = f"{self.tag} verifies against this tree's packaging/release-signers"
        # An install trusts the list it already has, so a key first listed in
        # this release cannot be the one that signs it.
        if previous:
            listed = git("show", f"v{previous}:packaging/release-signers")
            with tempfile.TemporaryDirectory(prefix="release-signers-") as tmp:
                older = Path(tmp) / "release-signers"
                older.write_text(listed.stdout if listed.returncode == 0 else "", encoding="utf-8")
                if rv.signer_keys(older):
                    try:
                        rv.verify_release_tag(ROOT, f"refs/tags/{self.tag}", self.tag, older, previous)
                    except rv.ReleaseRefused as refused:
                        raise Refusal(
                            f"{self.tag} is signed by a key that v{previous} does not list, so installs of "
                            f"v{previous} would refuse it ({refused.code}). Sign with a key v{previous} lists.")
                    note += f" and against v{previous}'s"
                else:
                    note += f"; v{previous} lists no release key, so this is the first release installs can verify"
        return note


# -- steps ---------------------------------------------------------------------

def step_preflight(run: Run) -> str:
    problems: List[str] = []
    for tool in ("git", "ssh-keygen", run.args.gh):
        if shutil.which(tool) is None:
            problems.append(f"{tool} is not installed or not on PATH; install it.")
    if problems:
        raise Refusal(*problems)

    branch = git_out("symbolic-ref", "--quiet", "--short", "HEAD")
    if branch != run.branch:
        problems.append(f"This checkout is on {branch or 'a detached HEAD'}, not {run.branch}. "
                        f"Check out {run.branch} and run the release from there.")
    dirty = git_out("status", "--porcelain")
    if dirty:
        problems.append(f"The working tree has {len(dirty.splitlines())} uncommitted or untracked path(s) "
                        f"(first: {dirty.splitlines()[0].strip()}). Commit, stash or ignore them.")

    tracking = git_out("rev-parse", "-q", "--verify", f"refs/remotes/{run.remote}/{run.branch}")
    remote_main = run.ls_remote(f"refs/heads/{run.branch}")
    if remote_main is None:
        problems.append(f"The remote '{run.remote}' could not be reached ({run.remote_url() or 'no URL'}). "
                        f"Check the network and the remote, then run again.")
    elif remote_main and remote_main != tracking:
        problems.append(f"{run.remote}/{run.branch} here is {tracking[:12] or 'missing'} but the remote has "
                        f"{remote_main[:12]}. Run git fetch {run.remote}, merge what arrived, and run again.")
    elif remote_main and git("merge-base", "--is-ancestor", remote_main, run.sha).returncode != 0:
        problems.append(f"{run.branch} does not contain {run.remote}/{run.branch} ({remote_main[:12]}). "
                        f"Merge it in; a release is never force-pushed.")

    mine = parse_version(run.version)
    if mine is None:
        problems.append(f"VERSION is '{run.version}', not X.Y.Z. Write the release version in VERSION.")
    else:
        local = run.release_tags(git_out("tag", "--list", "v*").splitlines())
        listed = git("ls-remote", "--tags", run.remote, "refs/tags/v*")
        remote = run.release_tags(listed.stdout.splitlines()) if listed.returncode == 0 else []
        latest = max(local + remote) if local or remote else None
        if run.local_tag() and mine not in remote:
            problems.append(f"{run.tag} exists here but not on the remote: a release of it was started. Carry it "
                            f"on with --resume, or delete the local tag (git tag -d {run.tag}) to start over.")
        elif latest and mine <= latest:
            shown = ".".join(str(part) for part in latest)
            problems.append(f"VERSION is {run.version}, which is not above the latest tag v{shown}. "
                            f"Release tags are never moved; bump VERSION and commit it.")
        sections = changelog_sections(run.changelog)
        found = changelog_section(run.changelog, run.version)
        if found is None:
            problems.append(f"CHANGELOG.md has no '## {run.version}' section. Write it and commit it.")
        elif not found[1].strip():
            problems.append(f"The '## {run.version}' section of CHANGELOG.md is empty. Write the release notes.")
        elif sections and sections[0][0] != run.version:
            problems.append(f"The first section of CHANGELOG.md is {sections[0][0]}, not {run.version}. "
                            f"Put the new release at the top.")

    key = run.release_key()
    signers = ROOT / "packaging" / "release-signers"
    if not key:
        problems.append("No release key is named. Pass --key <file> or run: git config guaardvark.releaseKey <file>")
    elif not Path(key).is_file() or not Path(key.removesuffix(".pub") + ".pub").is_file():
        problems.append(f"The release key {key} or its .pub half is missing. Restore the key file.")
    else:
        public = Path(key.removesuffix(".pub") + ".pub").read_text(encoding="utf-8").split()
        listed_keys = signers.read_text(encoding="utf-8") if signers.is_file() else ""
        if len(public) < 2 or public[1] not in listed_keys:
            problems.append(f"The public half of {key} is not listed in packaging/release-signers. "
                            f"Sign with a listed key.")
    if sh([run.args.gh, "auth", "status"]).returncode != 0:
        problems.append(f"{run.args.gh} is not signed in. Run: gh auth login")

    previous = run.previous_version()
    if previous:
        count = git_out("rev-list", "--count", f"v{previous}..{run.sha}")
        say(f"    {count} commit(s) on {run.branch} since v{previous}.")
    say("    Before going on, confirm:")
    for reminder in REMINDERS:
        say(f"      - {reminder}")
    if problems:
        raise Refusal(*problems)
    return f"{run.version} at {run.sha[:12]}"


def step_guards(run: Run) -> str:
    base = git_out("rev-parse", "-q", "--verify", f"refs/remotes/{run.remote}/{run.branch}")
    if not base:
        raise Refusal(f"There is no {run.remote}/{run.branch} here to compare with. Run git fetch {run.remote}.")
    revs = f"{base}..{run.sha}"
    shown = f"{run.remote}/{run.branch}..{run.branch}"
    if base == run.sha:
        return f"{shown} is empty; nothing new would be pushed"

    portable = sh(["bash", str(ROOT / "scripts" / "check_portable.sh"), "--range", revs])
    say("    " + (portable.stdout + portable.stderr).strip().replace("\n", "\n    "))
    if portable.returncode != 0:
        raise Refusal(f"The portability guard found machine-specific content in {shown}. Fix every finding "
                      f"above (amend or add a commit), then run again.")

    scan = [sys.executable, str(ROOT / "scripts" / "check_inbound.py"), "scan", "--range", revs, "--json",
            "--exit-zero"] + (["--record"] if run.go else [])
    done = sh(scan)
    try:
        verdict = json.loads(done.stdout)
    except ValueError:
        raise Refusal(f"The inbound guard did not return a verdict for {shown}: "
                      f"{(done.stderr or done.stdout).strip()[:300]}")
    digest, kind = verdict.get("digest", ""), verdict.get("verdict", "")
    say(f"    inbound guard over {shown}: {kind.upper()}, digest {digest}, "
        f"{verdict.get('files')} file(s), +{verdict.get('added_lines')} line(s)")
    if kind == "allow":
        return "portability guard clean; inbound guard allows"
    for finding in verdict.get("findings", []):
        say(f"      {finding.get('severity', ''):<8} {finding.get('rule', ''):<26} "
            f"{finding.get('path')}:{finding.get('line')}  {finding.get('why', '')}")

    sys.path.insert(0, str(ROOT / "scripts"))
    from inbound_guard import ledger  # the guard's own approval log
    approval = ledger.approval_for(ledger.ledger_path(run.common_dir), digest)
    if approval:
        say(f"    approved in the guard's log by {approval.get('by')}: {approval.get('note')}")
        return f"inbound guard {kind} {digest} approved in its log"
    engine = "python3 scripts/check_inbound.py"
    if kind == "block":
        raise Refusal(f"The inbound guard blocks {shown} (digest {digest}). A block is not accepted with "
                      f"--accept-holds: read the findings, and only if they are certain to be safe run "
                      f"`{engine} scan --range {shown} --record` and "
                      f"`{engine} approve {digest} --note \"why\" --override-block`.")
    if digest in (run.args.accept_holds or []):
        say(f"    hold {digest} accepted on the command line")
        return f"inbound guard hold {digest} accepted with --accept-holds"
    raise Refusal(f"The inbound guard holds {shown} (digest {digest}) and it is not approved. Read the findings "
                  f"above, then either run `{engine} scan --range {shown} --record` and "
                  f"`{engine} approve {digest} --note \"why\"`, or pass --accept-holds {digest}.")


def step_tag(run: Run) -> str:
    key = run.release_key()
    if not key:
        raise Refusal("No release key is named. Pass --key <file> or run: git config guaardvark.releaseKey <file>")
    signer = ["bash", str(ROOT / "scripts" / "sign_release_tag.sh"), "--key", key]
    if run.local_tag():
        say(f"    {run.tag} already exists here; it is verified, not signed again.")
    else:
        if not run.go:
            run.do(signer)
            say(f"    would verify refs/tags/{run.tag} with backend/utils/release_verify.py against "
                f"packaging/release-signers, and delete the tag if it does not verify")
            return "not signed (dry run)"
        if git_out("rev-parse", "HEAD") != run.sha:
            raise Refusal(f"HEAD is not {run.branch}. Check out {run.branch}; the tag is made on HEAD.")
        say("    Touch your YubiKey now (the release key signs the tag).")
        signed = run.do(signer)
        if signed is None or signed.returncode != 0:
            if run.local_tag():
                git("tag", "-d", run.tag)
            raise Refusal(f"scripts/sign_release_tag.sh did not produce a verified {run.tag} (its message is "
                          f"above). No tag was kept. Fix that and run again with --resume.")
    try:
        return run.verify_tag()
    except Refusal as refusal:
        if run.go and run.ls_remote(f"refs/tags/{run.tag}") == "":
            git("tag", "-d", run.tag)
            refusal.reasons.append(f"The local tag {run.tag} was deleted; nothing was pushed.")
        raise


def step_push(run: Run) -> str:
    url = run.remote_url()
    say(f"    git remote get-url {run.remote}: {url}")
    allowed = run.args.allow_remote
    if not (url == allowed if allowed else CANONICAL_REMOTE in url):
        raise Refusal(f"The remote '{run.remote}' is {url}, not the {CANONICAL_REMOTE} repository. "
                      f"Point --remote at it, or pass --allow-remote '{url}' to release to this one.")
    push = ["git", "-C", str(ROOT), "push", "--atomic", run.remote,
            f"{run.sha}:refs/heads/{run.branch}", f"refs/tags/{run.tag}"]
    if not run.go and not run.local_tag():
        run.do(push)
        return "not pushed (dry run)"

    local_tag = run.local_tag()
    if not local_tag:
        raise Refusal(f"There is no {run.tag} tag here. The tag step makes it; run again with --resume.")
    say("    " + run.verify_tag())
    remote_tag = run.ls_remote(f"refs/tags/{run.tag}")
    remote_main = run.ls_remote(f"refs/heads/{run.branch}")
    if remote_tag is None or remote_main is None:
        raise Refusal(f"The remote '{run.remote}' could not be reached. Nothing was pushed; run again with --resume.")
    if remote_tag and remote_tag != local_tag:
        raise Refusal(f"The remote already has a different {run.tag} ({remote_tag[:12]}). Release tags are "
                      f"never moved: delete the local tag, bump VERSION and start a new release.")
    if remote_tag == local_tag and remote_main == run.sha:
        return f"{run.branch} and {run.tag} are already on the remote"
    if remote_main and git("merge-base", "--is-ancestor", remote_main, run.sha).returncode != 0:
        raise Refusal(f"The remote's {run.branch} ({remote_main[:12]}) is not contained in the commit being "
                      f"released. Fetch, merge and start again from preflight; a release is never force-pushed.")
    pushed = run.do(push)
    if pushed is None:
        return "not pushed (dry run)"
    if pushed.returncode != 0:
        raise Refusal(f"The push was refused (output above), and because it is atomic neither {run.branch} nor "
                      f"{run.tag} moved. Fix the cause and run again with --resume.")
    if run.ls_remote(f"refs/tags/{run.tag}") != local_tag or run.ls_remote(f"refs/heads/{run.branch}") != run.sha:
        raise Refusal(f"The push returned success but the remote does not show {run.branch} at {run.sha[:12]} "
                      f"with {run.tag}. Look at the remote before doing anything else.")
    return f"pushed {run.sha[:12]} to {run.branch} with {run.tag} in one push to {url}"


def step_publish(run: Run) -> str:
    listing = run.gh("run", "list", "--commit", run.sha, "--json", "databaseId,name,status,conclusion,event,headBranch")
    if not run.go:
        say(f"    would wait for the tag's workflow runs: {quote(listing)}")
        say(f"    would watch each: {quote(run.gh('run', 'watch', '<id>', '--exit-status'))}")
        say(f"    would poll {run.args.pypi_url.format(version=run.version)} until it serves {run.version}")
        return "not waited (dry run)"
    if run.ls_remote(f"refs/tags/{run.tag}") != run.local_tag() or not run.local_tag():
        raise Refusal(f"{run.tag} is not on the remote yet, so nothing is publishing. Run again with --resume.")

    def tag_runs() -> List[dict]:
        done = sh(listing)
        try:
            runs = json.loads(done.stdout or "[]")
        except ValueError:
            runs = []
        return [r for r in runs if r.get("headBranch") == run.tag]

    deadline = time.monotonic() + run.args.ci_timeout
    runs = tag_runs()
    while not runs and time.monotonic() < deadline:
        time.sleep(run.args.poll_interval)
        runs = tag_runs()
    if not runs:
        raise Refusal(f"No workflow run for {run.tag} appeared within {run.args.ci_timeout} s. Check the "
                      f"repository's Actions page, then run again with --resume.")
    for item in runs:
        if item.get("status") != "completed":
            say(f"    watching {item.get('name')} ({item.get('databaseId')})")
            sh(run.gh("run", "watch", str(item["databaseId"]), "--exit-status"), capture=False)
    failed = [r for r in tag_runs() if r.get("status") != "completed" or r.get("conclusion") != "success"]
    if failed:
        raise Refusal(*[
            f"The {r.get('name')} workflow for {run.tag} ended {r.get('conclusion') or r.get('status')}. "
            f"Read it with `gh run view {r.get('databaseId')} --log-failed`, rerun it with "
            f"`gh run rerun {r.get('databaseId')} --failed`, then run again with --resume."
            for r in failed])

    deadline = time.monotonic() + run.args.pypi_timeout
    while True:
        served, detail = run.pypi_serves()
        if served:
            return f"{len(runs)} workflow run(s) succeeded; {detail}"
        if time.monotonic() >= deadline:
            raise Refusal(f"PyPI does not serve {PACKAGE} {run.version} after {run.args.pypi_timeout} s "
                          f"({detail}). Nothing further was done; run again with --resume when it does.")
        say(f"    waiting for PyPI ({detail})")
        time.sleep(run.args.poll_interval)


def step_release(run: Run) -> str:
    title, body = run.section()
    name = f"{run.version} — {title}" if title else run.version
    notes = run.journal_path.parent / f"{run.tag}.notes.md"
    create = run.gh("release", "create", run.tag, "--verify-tag", "--latest", "--title", name,
                    "--notes-file", str(notes))
    if not run.go:
        run.do(create)
        say(f"    notes: the '## {run.version}' section of CHANGELOG.md ({len(body.splitlines())} lines)")
        return "not created (dry run)"
    served, detail = run.pypi_serves()
    if not served:
        raise Refusal(f"PyPI does not serve {PACKAGE} {run.version} ({detail}). The GitHub release comes "
                      f"after the package; run again with --resume once it is served.")
    if sh(run.gh("release", "view", run.tag, "--json", "url")).returncode == 0:
        return f"the GitHub release {run.tag} already exists"
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text(body + "\n", encoding="utf-8")
    created = run.do(create, capture=True)
    if created is None or created.returncode != 0:
        raise Refusal(f"gh release create failed: {(created.stderr if created else '').strip()[:400]} "
                      f"Fix that and run again with --resume.")
    return f"created {created.stdout.strip() or run.release_url()}"


def step_site(run: Run) -> str:
    if run.args.skip_site:
        return "skipped with --skip-site"
    configured = run.args.site_dir or git_out("config", "--get", "guaardvark.siteDir")
    if not configured:
        raise Refusal("No website directory is named. Pass --site-dir <web root>, set "
                      "git config guaardvark.siteDir <web root>, or pass --skip-site.")
    site = Path(os.path.expanduser(configured))
    if not (site / "index.html").is_file():
        raise Refusal(f"{site} has no index.html, so it is not the website's web root. Name the directory "
                      f"that holds the home page.")
    if run.go and sh(run.gh("release", "view", run.tag, "--json", "url")).returncode != 0:
        raise Refusal(f"There is no GitHub release for {run.tag} yet. The website is updated after the "
                      f"release exists; run again with --resume.")

    _, body = run.section()
    date_iso = git_out("log", "-1", "--format=%cs", f"refs/tags/{run.tag}") if run.local_tag() else ""
    date_iso = date_iso or datetime.date.today().isoformat()
    changes, stale = plan_site(site, run.version, date_iso, body, run.release_url())
    say(f"    {site}: {len(changes)} file(s) {'changed' if run.go else 'would change'}")
    for path, (_, what) in sorted(changes.items()):
        say(f"      {path.relative_to(site)}: {'; '.join(what)}")
    if run.go:
        for path, (text, _) in changes.items():
            path.write_text(text, encoding="utf-8", errors="surrogateescape")

    # The installer is served either as a file in the web root or by a redirect
    # to the repository. Either way it must be the released one.
    released = git("show", f"refs/tags/{run.tag}:install.sh") if run.local_tag() else None
    hosted = site / "install.sh"
    if hosted.is_file():
        if released is not None and released.returncode == 0 and hosted.read_text(encoding="utf-8") != released.stdout:
            say(f"      install.sh: {'replaced with' if run.go else 'would be replaced with'} the one in {run.tag}")
            if run.go:
                hosted.write_text(released.stdout, encoding="utf-8")
    elif run.args.site_url:
        url = run.args.site_url.rstrip("/") + "/install.sh"
        if released is None or released.returncode != 0:
            say(f"      install.sh is not a file in the web root; would compare {url} with the one in {run.tag}")
        else:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=30) as response:
                    live = response.read().decode("utf-8", "replace")
                    where = response.geturl()
            except (urllib.error.URLError, OSError) as exc:
                raise Refusal(f"{url} could not be read ({exc}). Check it serves the installer, then --resume.")
            if live != released.stdout:
                raise Refusal(f"{url} (served from {where}) is not the install.sh in {run.tag}. Make the site "
                              f"serve the released installer, then run again with --resume.")
            say(f"      install.sh: {url} serves the one in {run.tag} (from {where})")

    if stale:
        say(f"    {len(stale)} sentence(s) still call an older version the latest. They describe a release in "
            f"words, so a person rewrites them:")
        for line in stale[:40]:
            say(f"      {line}")
        if len(stale) > 40:
            say(f"      … and {len(stale) - 40} more")
    say("    Run the site's own build and checks before it is deployed; nothing here commits in the site.")

    if not run.args.deploy_site:
        return f"{len(changes)} file(s) written, not deployed (pass --deploy-site to deploy)" if run.go \
            else f"{len(changes)} file(s) would change; not deployed"
    command = run.args.site_deploy_cmd or git_out("config", "--get", "guaardvark.siteDeployCommand")
    if not command:
        raise Refusal("--deploy-site was given but no deploy command is named. Set "
                      "git config guaardvark.siteDeployCommand '<the site's own deploy command>' or pass "
                      "--site-deploy-cmd.")
    if stale:
        raise Refusal(f"The site still names an older version as the latest in {len(stale)} place(s), listed "
                      f"above. Rewrite those sentences, then run again with --resume --deploy-site.")
    deployed = run.do(["bash", "-c", command], cwd=site)
    if deployed is not None and deployed.returncode != 0:
        raise Refusal(f"The site's deploy command failed with status {deployed.returncode} (output above). "
                      f"Fix it and run again with --resume --deploy-site.")
    return f"{len(changes)} file(s) written; deployed with: {command}" if run.go else "not deployed (dry run)"


def step_issues(run: Run) -> str:
    _, body = run.section()
    refs = issue_refs(body)
    if not refs:
        return "the CHANGELOG section names no issues"
    open_issues = []
    for number in sorted(refs):
        done = sh(run.gh("issue", "view", str(number), "--json", "number,state,title,url"))
        try:
            issue = json.loads(done.stdout) if done.returncode == 0 else {}
        except ValueError:
            issue = {}
        if issue.get("state") == "OPEN" and "/issues/" in issue.get("url", ""):
            open_issues.append(issue)
            say(f"    #{number} open ({'fixes' if refs[number] else 'mentioned'}): {issue.get('title')}")
    if not open_issues:
        return f"{len(refs)} issue(s) named; none is open"
    chosen = run.args.close_issues
    if chosen is None:
        return f"{len(open_issues)} open issue(s) listed; none closed (pass --close-issues, or --close-issues 12,34)"
    wanted = None if chosen == "all" else {int(n) for n in re.findall(r"\d+", chosen)}
    viewed = sh(run.gh("release", "view", run.tag, "--json", "url"))
    if run.go and viewed.returncode != 0:
        raise Refusal(f"There is no GitHub release for {run.tag} to link to. Issues are closed with the "
                      f"release link; run again with --resume.")
    link = (json.loads(viewed.stdout).get("url") if viewed.returncode == 0 else "") or run.release_url()
    closed = []
    for issue in open_issues:
        if wanted is not None and issue["number"] not in wanted:
            continue
        done = run.do(run.gh("issue", "close", str(issue["number"]), "--comment", f"Released in {run.tag}: {link}"),
                      capture=True)
        if done is not None and done.returncode != 0:
            raise Refusal(f"Closing #{issue['number']} failed: {done.stderr.strip()[:300]} Run again with --resume.")
        closed.append(issue["number"])
    return f"closed {closed}" if run.go else f"would close {closed}"


STEPS = (
    ("preflight", step_preflight),
    ("guards", step_guards),
    ("tag", step_tag),
    ("push", step_push),
    ("publish", step_publish),
    ("release", step_release),
    ("site", step_site),
    ("issues", step_issues),
)
# These read choices the operator makes per run, so --resume runs them again
# even after they finished once.
RERUN_ON_RESUME = {"site", "issues"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Release the version in VERSION, in order. Dry run by default.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="read and print only (the default)")
    mode.add_argument("--go", action="store_true", help="do the release")
    parser.add_argument("--resume", action="store_true", help="carry on a --go run from the step that stopped")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--allow-remote", metavar="URL", help="release to this exact remote URL instead of the "
                        "project's own repository")
    parser.add_argument("--key", help="release key file (default: GUAARDVARK_RELEASE_KEY, then "
                        "git config guaardvark.releaseKey)")
    parser.add_argument("--accept-holds", action="append", metavar="DIGEST",
                        help="accept the inbound-guard hold with this digest (repeatable)")
    parser.add_argument("--gh", default="gh", help="the GitHub CLI to run")
    parser.add_argument("--pypi-url", default=DEFAULT_PYPI_URL, help="JSON endpoint; {version} is filled in")
    parser.add_argument("--pypi-timeout", type=int, default=1800, help="seconds to wait for PyPI")
    parser.add_argument("--ci-timeout", type=int, default=300, help="seconds to wait for the tag's runs to appear")
    parser.add_argument("--poll-interval", type=int, default=20)
    parser.add_argument("--site-dir", help="the website's web root (default: git config guaardvark.siteDir)")
    parser.add_argument("--site-url", default=DEFAULT_SITE_URL, help="where the site serves install.sh; '' to skip")
    parser.add_argument("--skip-site", action="store_true", help="leave the website alone in this run")
    parser.add_argument("--deploy-site", action="store_true", help="run the site's deploy command after updating it")
    parser.add_argument("--site-deploy-cmd", help="default: git config guaardvark.siteDeployCommand")
    parser.add_argument("--close-issues", nargs="?", const="all", metavar="N,N",
                        help="close the open issues the CHANGELOG section names, or only those listed")
    parser.add_argument("--journal", help="journal file (default: release-journal/vX.Y.Z.json in the git directory)")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.resume:
        if args.dry_run:
            say("release: --resume carries on a real run; it cannot be combined with --dry-run.")
            return 2
        args.go = True
    run = Run(args)
    if not run.sha:
        say(f"release: there is no '{args.branch}' branch in {ROOT}.")
        return 2
    run.load_journal()
    steps_done = run.journal.get("steps", {})
    if run.go and not args.resume and steps_done:
        if all(run.done(name) for name, _ in STEPS):
            say(f"release: {run.tag} was already released (journal: {run.journal_path}).")
            return 0
        say(f"release: a run of {run.tag} already started (journal: {run.journal_path}). "
            f"Carry it on with --resume, or delete the journal to start over.")
        return 1
    if args.resume and not steps_done:
        say(f"release: there is no journal for {run.tag} to resume ({run.journal_path}). Start with --go.")
        return 1
    if args.resume and run.journal.get("commit") != run.sha:
        say(f"release: the journal is for commit {str(run.journal.get('commit'))[:12]}, but {run.branch} is now "
            f"{run.sha[:12]}. {run.branch} must not move during a release; restore it, or delete the journal.")
        return 1

    say(f"Release {run.tag or '(no VERSION)'} of {run.branch} ({run.sha[:12]})  ·  "
        f"{'GO' if run.go else 'DRY RUN: nothing is signed, pushed, published or written'}")
    refused = 0
    for number, (name, step) in enumerate(STEPS, 1):
        say(f"\n[{number}/{len(STEPS)}] {name}")
        if args.resume and run.done(name) and name not in RERUN_ON_RESUME:
            say(f"    done earlier: {steps_done[name].get('detail')}")
            continue
        try:
            detail = step(run)
        except Refusal as refusal:
            refused += 1
            for reason in refusal.reasons:
                say(f"    REFUSED: {reason}")
            run.record(name, "refused", refusal.reasons)
            if run.go:
                say(f"\nStopped at step {number} ({name}). Fix the above, then: scripts/release.py --resume")
                return 1
            continue
        say(f"    ok: {detail}")
        run.record(name, "done", detail)
    if not run.go:
        say(f"\nDry run finished: {refused} step(s) would refuse." if refused
            else "\nDry run finished: nothing refuses. Run it with --go.")
        return 1 if refused else 0
    say(f"\n{run.tag} is released. Nothing was announced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
