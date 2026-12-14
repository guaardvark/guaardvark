#!/usr/bin/env python3
"""
Sync the Claude plugin repository (github.com/guaardvark/guaardvark-plugin) from this repo.

Anthropic's plugin directory installs only the plugin folder and refuses large
files, so the directory listing is built from a separate repository that holds
the plugin alone. This repo stays the source of truth: the skills in
.agents/skills/, the MCP launcher, the logo and the manifest (its MCP server
split out into .mcp.json) are copied from a git ref, never from the working
tree, so the plugin cannot get ahead of what is public.

The plugin repo's README.md is its directory listing and is maintained there by
hand; this script never touches it.

Usage:
    python3 scripts/sync_claude_plugin.py <plugin-repo-checkout> [--ref origin/main]

Then, in the plugin checkout: review `git diff`, run
`claude plugin validate .`, commit and push. The directory picks up the push.

Grok Build installs the plugin from the commit .grok-plugin/marketplace.json
pins. Once the plugin commit is pushed, move that pin here and commit it:

    python3 scripts/sync_claude_plugin.py <plugin-repo-checkout> --pin-grok
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLUGIN_REPO_URL = "https://github.com/guaardvark/guaardvark-plugin"
# Repo path at the ref -> path inside the plugin repo.
COPIED_FILES = {
    "scripts/mcp_launcher.sh": "scripts/mcp_launcher.sh",
    "LICENSE": "LICENSE",
    "frontend/public/icon-512.png": "assets/logo.png",
}
LOGO = "assets/logo.png"
SKILLS_SRC = ".agents/skills"


def git_tar(ref, *paths):
    out = subprocess.run(
        ["git", "-C", project_root, "archive", "--format=tar", ref, *paths],
        check=True, capture_output=True,
    ).stdout
    return tarfile.open(fileobj=io.BytesIO(out))


GROK_MARKETPLACE = ".grok-plugin/marketplace.json"


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True).stdout.strip()


def _repo_slug(url):
    """owner/name of a git URL or path, for comparing remotes: .../guaardvark/guaardvark-plugin(.git)."""
    parts = re.split(r"[/:]", url.strip().rstrip("/"))
    return "/".join(parts[-2:]).removesuffix(".git").lower()


def pin_grok(dest):
    """Point the Grok marketplace entry at the plugin checkout's HEAD and the version that commit carries.

    Refuses uncommitted changes, a checkout whose origin is not the repository
    the marketplace names, and a HEAD that is not on origin's default branch
    after a fetch: Grok would be pinned to a commit nobody can fetch, or to an
    old commit under a new number.
    """
    if _git(dest, "status", "--porcelain"):
        sys.exit(f"{dest} has uncommitted changes; commit and push them first")
    with open(os.path.join(project_root, GROK_MARKETPLACE)) as f:
        (entry,) = [p for p in json.load(f)["plugins"] if p["name"] == "guaardvark"]
    origin = _git(dest, "remote", "get-url", "origin")
    if _repo_slug(origin) != _repo_slug(entry["source"]["url"]):
        sys.exit(f"{dest}'s origin is {origin}, not {entry['source']['url']}")
    _git(dest, "fetch", "--quiet", "origin")
    try:
        default = _git(dest, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    except subprocess.CalledProcessError:
        default = "origin/main"
    sha = _git(dest, "rev-parse", "HEAD")
    if subprocess.run(["git", "-C", dest, "merge-base", "--is-ancestor", sha, default]).returncode != 0:
        sys.exit(f"{sha[:12]} is not on {default}; push the plugin repo first")
    version = json.loads(_git(dest, "show", f"{sha}:.claude-plugin/plugin.json"))["version"]
    path = os.path.join(project_root, GROK_MARKETPLACE)
    with open(path) as f:
        text = f.read()
    (entry,) = [p for p in json.loads(text)["plugins"] if p["name"] == "guaardvark"]
    before = (entry["version"], entry["source"]["sha"])
    # Edit the two values in place so the hand-kept layout of the file survives.
    text = re.sub(r'("version":\s*)"[^"]*"', rf'\g<1>"{version}"', text, count=1)
    text = re.sub(r'("sha":\s*)"[0-9a-f]*"', rf'\g<1>"{sha}"', text, count=1)
    (entry,) = [p for p in json.loads(text)["plugins"] if p["name"] == "guaardvark"]
    if (entry["version"], entry["source"]["sha"]) != (version, sha):
        sys.exit(f"could not rewrite {GROK_MARKETPLACE}; edit it by hand")
    with open(path, "w") as f:
        f.write(text)
    print(f"{GROK_MARKETPLACE}: {before[0]} @ {before[1][:12]} -> {version} @ {sha[:12]}")


TAG = re.compile(r"<[^<>\s][^<>]*>")


def frontmatter_description(text):
    """The description field of a SKILL.md frontmatter, plain or folded (>-)."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return ""
    out, inside = [], False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("description:"):
            inside = True
            out.append(line[len("description:"):])
        elif inside and (line.startswith((" ", "\t")) or not line.strip()):
            out.append(line)
        else:
            inside = False
    return " ".join(part.strip() for part in out)


def tagged_descriptions(skills_dir):
    """'<skill>: <tag>' for every SKILL.md whose description holds an XML-like tag."""
    bad = []
    for root, _dirs, files in os.walk(skills_dir):
        if "SKILL.md" not in files:
            continue
        with open(os.path.join(root, "SKILL.md"), encoding="utf-8") as f:
            found = TAG.findall(frontmatter_description(f.read()))
        if found:
            bad.append(f"{os.path.relpath(root, skills_dir)}: {', '.join(found)}")
    return sorted(bad)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("dest", help="checkout of the guaardvark-plugin repository")
    parser.add_argument("--ref", default="origin/main",
                        help="git ref to copy from (default: origin/main, i.e. what is public)")
    parser.add_argument("--pin-grok", action="store_true",
                        help=f"only pin {GROK_MARKETPLACE} to the plugin checkout's pushed HEAD and version")
    args = parser.parse_args()

    dest = os.path.abspath(args.dest)
    if os.path.abspath(project_root) == dest or not os.path.isdir(dest):
        sys.exit(f"not a separate plugin checkout: {dest}")
    if args.pin_grok:
        pin_grok(dest)
        return

    # Skills: replace the folder so a skill removed here disappears there too.
    skills_dest = os.path.join(dest, "skills")
    shutil.rmtree(skills_dest, ignore_errors=True)
    with git_tar(args.ref, SKILLS_SRC) as tar:
        for member in tar.getmembers():
            rel = os.path.relpath(member.name, SKILLS_SRC)
            # The skills README describes this repo's layout, not the plugin's.
            if not member.isfile() or rel == "README.md":
                continue
            target = os.path.join(skills_dest, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(tar.extractfile(member).read())

    with git_tar(args.ref, *COPIED_FILES) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            target = os.path.join(dest, COPIED_FILES[member.name])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(tar.extractfile(member).read())
            os.chmod(target, member.mode & 0o777)

    # Manifest: same name, version and MCP server as the marketplace manifest
    # here, with the skills path and repository of the plugin repo.
    manifest = json.loads(subprocess.run(
        ["git", "-C", project_root, "show", f"{args.ref}:.claude-plugin/plugin.json"],
        check=True, capture_output=True, text=True,
    ).stdout)
    manifest["skills"] = "./skills/"
    manifest["repository"] = PLUGIN_REPO_URL
    # "logo" is what cursor.directory and similar indexes read; Anthropic's
    # directory and the Claude plugin upload read "icon", a ./ path.
    manifest["logo"] = LOGO
    manifest["icon"] = f"./{LOGO}"
    # The server goes in a root .mcp.json, the one place every client reads it from:
    # plugin indexes such as cursor.directory find servers nowhere else, and Claude
    # Code and Grok load it the same as the inline entry.
    servers = manifest.pop("mcpServers")
    os.makedirs(os.path.join(dest, ".claude-plugin"), exist_ok=True)
    with open(os.path.join(dest, ".claude-plugin", "plugin.json"), "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    with open(os.path.join(dest, ".mcp.json"), "w") as f:
        json.dump({"mcpServers": servers}, f, indent=2)
        f.write("\n")

    bad = tagged_descriptions(skills_dest)
    if bad:
        sys.exit("skill descriptions contain <...>, which the plugin upload rejects as XML tags "
                 "(claude plugin validate does not catch it); reword them in "
                 f"{SKILLS_SRC}/:\n  " + "\n  ".join(bad))

    count = len(os.listdir(skills_dest))
    print(f"synced {count} skills, launcher, logo, LICENSE, .mcp.json and manifest "
          f"v{manifest['version']} from {args.ref}")
    subprocess.run(["git", "-C", dest, "status", "--short"], check=False)


if __name__ == "__main__":
    main()
