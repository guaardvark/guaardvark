#!/usr/bin/env python3
"""Dry run of the Interconnector's file inventory for a checkout.

Compares what the hand-kept sync allowlist covers with what the repository
itself lists, and prints what would be missed today. Reads the local disk
only: no backend, no database, no network, nothing written.

    python3 scripts/sync_inventory_report.py                 # this checkout
    python3 scripts/sync_inventory_report.py --root /path    # another install
    python3 scripts/sync_inventory_report.py --json --full
"""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _print_section(title, section, limit):
    files = section["files"] if isinstance(section, dict) else section
    count = section["count"] if isinstance(section, dict) else len(section)
    print(f"\n{title}: {count}")
    if isinstance(section, dict) and section.get("by_top"):
        print("  by folder: " + ", ".join(f"{k} {v}" for k, v in section["by_top"].items()))
    for item in files[:limit]:
        if isinstance(item, dict):
            print(f"  {item['path']}    ({item['reason']})")
        else:
            print(f"  {item}")
    if count > limit:
        print(f"  ... {count - limit} more (--full or --json --full for all)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(REPO_ROOT), help="install to inspect (default: this checkout)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--full", action="store_true", help="list every file instead of a sample")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")

    # The exclude rules read paths relative to the install being inspected.
    os.environ["GUAARDVARK_ROOT"] = str(root)
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(REPO_ROOT))
    from backend.services.interconnector_file_sync_service import InterconnectorFileSyncService
    from backend.services.interconnector_sync_inventory import build_report

    report = build_report(InterconnectorFileSyncService(), root, full=args.full)
    if args.json:
        json.dump(report, sys.stdout, indent=2)
        print()
        return 0

    limit = 10 ** 9 if args.full else 40
    c = report["counts"]
    print(f"Install:                      {report['root']}")
    print(f"Inventory source:             {report['source']}")
    print(f"Allowlist syncs today:        {c['allowlist_sync_today']} files")
    print(f"Repository tracks:            {c['repository_tracked']} files")
    print(f"With the inventory switch on: {c['with_inventory_switch_on']} files")
    if report["source"] == "none":
        print("\nNo git checkout and no .sync-manifest here: the inventory has nothing to add.")
    _print_section("Missed today (tracked, allowed, outside the allowlist)", report["missed_today"], limit)
    _print_section("Missed today and over the per-file size cap (stay behind either way)", report["missed_too_large"], limit)
    _print_section("Withheld by the inventory's never-sync list", report["withheld_by_never_sync"], limit)
    _print_section("Tracked but stopped by the sync's exclude rules (stay behind either way)", report["tracked_but_excluded"], limit)
    _print_section("Untracked files outside the allowlist (not sent until committed)", report["untracked_outside_allowlist"], limit)
    _print_section("Synced today though untracked", report["synced_today_untracked"], limit)
    _print_section("Synced today though git ignores them", report["synced_today_git_ignored"], limit)
    _print_section("Synced today and named like a credential or local notes", report["synced_today_looks_sensitive"], limit)
    _print_section("In the allowlist but over the per-file size cap", report["allowlist_too_large"], limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
