#!/usr/bin/env python3
"""Write .sync-manifest: the file list of this checkout, for installs without .git.

The Interconnector's inventory reads git when the install is a git checkout.
A release that ships without .git (an image, an unpacked archive) carries this
manifest instead. Run it from a git checkout at release time:

    python3 scripts/build_sync_manifest.py            # writes <repo>/.sync-manifest
    python3 scripts/build_sync_manifest.py --stdout   # print, write nothing
"""
import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_NAME = ".sync-manifest"


def tracked_files(root: Path):
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached"],
        capture_output=True, check=True,
    )
    return sorted(p for p in out.stdout.decode("utf-8", "surrogateescape").split("\0") if p)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(REPO_ROOT))
    parser.add_argument("--output", help=f"default: <root>/{MANIFEST_NAME}")
    parser.add_argument("--stdout", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        files = tracked_files(root)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"not a git checkout, no manifest written: {exc}", file=sys.stderr)
        return 1
    body = "# Files of this release; read by backend/services/interconnector_sync_inventory.py\n"
    body += "\n".join(files) + "\n"
    if args.stdout:
        sys.stdout.write(body)
        return 0
    target = Path(args.output) if args.output else root / MANIFEST_NAME
    target.write_text(body, encoding="utf-8")
    print(f"{target}: {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
