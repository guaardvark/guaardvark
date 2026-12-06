#!/usr/bin/env python3
"""Dry run of the Interconnector's file inventory for a checkout.

Prints the check to read before a sync: what will be sent, every tracked file
that stays behind with the rule that stops it, and files that are not
committed. No backend, no database, no network; nothing is written unless
--simulate-to names a folder.

    python3 scripts/sync_inventory_report.py                 # this checkout
    python3 scripts/sync_inventory_report.py --root /path    # another install
    python3 scripts/sync_inventory_report.py --json --full
    python3 scripts/sync_inventory_report.py --check         # exit 1 on a warning
    python3 scripts/sync_inventory_report.py --path cli/llx/banner_art.py
    python3 scripts/sync_inventory_report.py --compare       # sync paths against the repository
    python3 scripts/sync_inventory_report.py --inventory     # as if sync_inventory_from_repo were on
    python3 scripts/sync_inventory_report.py --simulate-to /some/empty/folder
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


def _print_preflight(check, limit):
    sent = check["will_send"]
    print(f"Install:              {check['root']}")
    print(f"Inventory source:     {check['source']}")
    print(f"Repository inventory: {'on' if check['inventory_on'] else 'off'}")
    print(f"A sync will send:     {sent['count']} files, {sent['bytes'] / (1024 * 1024):.1f} MB")
    print("\nPreflight: " + ("OK" if check["ok"] else "WARNINGS"))
    for w in check["warnings"]:
        print(f"  [{w['level']}] {w['message']}")
    not_sent = check["tracked_not_sent"]
    print(f"\nTracked files a sync will not send: {not_sent['count']}")
    for reason, count in not_sent["by_reason"].items():
        print(f"  {count:5d}  {reason}")
    for item in not_sent["files"][:limit]:
        print(f"  {item['path']}    ({item['reason']})")
    if not_sent["count"] > limit:
        print(f"  ... {not_sent['count'] - limit} more (--full)")
    _print_section("Not committed and outside the sync paths (not sent)", check["uncommitted_not_sent"], limit)
    _print_section("Not committed, sent from this disk only", check["uncommitted_sent_from_disk"], limit)
    _print_section("Tracked with changes that are not committed (disk version is sent)", check["modified_not_committed"], limit)
    _print_section("Ignored by git, inside the sync paths (sent from this disk)", check["ignored_sent_from_disk"], limit)


def _simulate(service, root, target, inventory_on, batch=200):
    """Run a sync from ``root`` into the folder ``target`` on this machine.

    The sending side lists and reads files the way a master answers Update Now
    (manifest scan, then content by path); the receiving side is the same
    apply a client runs. Returns the paths written.
    """
    os.environ["GUAARDVARK_ROOT"] = str(root)
    manifest = service.scan_files(include_content=False, use_inventory=inventory_on)
    paths = [f["path"] for f in manifest]
    written = []
    for start in range(0, len(paths), batch):
        os.environ["GUAARDVARK_ROOT"] = str(root)
        files = service.fetch_files_by_paths(paths[start:start + batch])
        os.environ["GUAARDVARK_ROOT"] = str(target)
        ok, result = service.apply_files_atomic(files, conflict_strategy="remote_wins")
        if not ok:
            raise SystemExit(f"apply failed: {result['summary']}")
        written += [d["path"] for d in result["details"] if d.get("created") or d.get("updated")]
    os.environ["GUAARDVARK_ROOT"] = str(root)
    return paths, written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(REPO_ROOT), help="install to inspect (default: this checkout)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--full", action="store_true", help="list every file instead of a sample")
    parser.add_argument("--check", action="store_true", help="exit 1 when the preflight has a warning")
    parser.add_argument("--path", action="append", default=[], metavar="FILE",
                        help="say whether this file is sent and which rule decides (repeatable)")
    parser.add_argument("--compare", action="store_true",
                        help="compare the hand-kept sync paths with the repository")
    parser.add_argument("--inventory", action="store_true",
                        help="answer as if the repository inventory (sync_inventory_from_repo) were on")
    parser.add_argument("--no-inventory", action="store_true",
                        help="answer as if the repository inventory were off (the default here)")
    parser.add_argument("--simulate-to", metavar="DIR",
                        help="sync into this empty local folder and report what arrived")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")

    # The exclude rules read paths relative to the install being inspected.
    os.environ["GUAARDVARK_ROOT"] = str(root)
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(REPO_ROOT))
    from backend.services.interconnector_file_sync_service import (
        INVENTORY_DEFAULT_ON,
        InterconnectorFileSyncService,
    )
    from backend.services import interconnector_sync_inventory as inventory

    service = InterconnectorFileSyncService()
    # No database here, so the operator's stored switch is not read: the
    # shipped default applies unless a flag says otherwise.
    inventory_on = (INVENTORY_DEFAULT_ON or args.inventory) and not args.no_inventory
    limit = 10 ** 9 if args.full else 40

    if args.path:
        listing = inventory.repository_files(root)
        answers = [inventory.explain_path(service, root, p, inventory_on, listing) for p in args.path]
        if args.json:
            json.dump(answers, sys.stdout, indent=2)
            print()
        else:
            for a in answers:
                print(f"{'SENT    ' if a['sent'] else 'NOT SENT'}  {a['path']}    ({a['reason']})")
        return 0 if all(a["sent"] for a in answers) else 1

    if args.simulate_to:
        target = Path(args.simulate_to).resolve()
        target.mkdir(parents=True, exist_ok=True)
        if any(target.iterdir()):
            parser.error(f"not empty: {target}")
        paths, written = _simulate(service, root, target, inventory_on)
        arrived = [p for p in paths if (target / p).is_file()]
        print(f"Sync set: {len(paths)} files. Written to {target}: {len(written)}. Present there: {len(arrived)}.")
        lost = sorted(set(paths) - set(arrived))
        for p in lost[:limit]:
            print(f"  did not arrive: {p}")
        return 1 if lost else 0

    listing = inventory.repository_files(root)
    walked = inventory.allowlist_files(service, root)
    check = inventory.preflight(service, root, inventory_on, full=args.full, listing=listing, walked=walked)
    if not args.compare:
        if args.json:
            json.dump(check, sys.stdout, indent=2)
            print()
        else:
            _print_preflight(check, limit)
        return 1 if args.check and not check["ok"] else 0

    report = inventory.build_report(service, root, full=args.full, listing=listing, walked=walked)
    if args.json:
        json.dump(report, sys.stdout, indent=2)
        print()
        return 0

    c = report["counts"]
    print(f"Install:                      {report['root']}")
    print(f"Inventory source:             {report['source']}")
    print(f"Sync paths alone cover:       {c['allowlist_sync_today']} files")
    print(f"Repository tracks:            {c['repository_tracked']} files")
    print(f"With the repository inventory: {c['with_inventory_switch_on']} files")
    if report["source"] == "none":
        print("\nNo git checkout and no .sync-manifest here: the inventory has nothing to add.")
    _print_section("Outside the sync paths (tracked, allowed; sent only with the inventory on)", report["missed_today"], limit)
    _print_section("Outside the sync paths and over the per-file size cap (stay behind either way)", report["missed_too_large"], limit)
    _print_section("Withheld by the never-sync list or the private-folder guard", report["withheld_by_never_sync"], limit)
    _print_section("Tracked but stopped by the sync's exclude rules (stay behind either way)", report["tracked_but_excluded"], limit)
    _print_section("Untracked files outside the sync paths (not sent until committed)", report["untracked_outside_allowlist"], limit)
    _print_section("Inside the sync paths though untracked", report["synced_today_untracked"], limit)
    _print_section("Inside the sync paths though git ignores them", report["synced_today_git_ignored"], limit)
    _print_section("Inside the sync paths and named like a credential or local notes", report["synced_today_looks_sensitive"], limit)
    _print_section("In the sync paths but over the per-file size cap", report["allowlist_too_large"], limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
