"""Checks that a running Guaardvark has nothing a phone can reach that nobody classified.

    python -m gvremote.route_audit            # the backend at GUAARDVARK_REMOTE_BACKEND_URL
    python -m gvremote.route_audit --update   # rewrite the two lists from that backend

A write route (anything but GET, HEAD and OPTIONS) is in exactly one of three
classes for a phone without "Allow running code":

  machine  refused to every phone (code_routes.MACHINE_ONLY_PREFIXES)
  switch   held back until the switch is on (code_routes.RULES)
  phone    passed on; listed in phone_safe_writes.txt after a review of what it does

A write in none of them is one the backend gained since the list was written.
The proxy holds it back like the switch's routes until it is classified, so the
audit exits 1 and names it: add a rule to code_routes.RULES, or add the line to
phone_safe_writes.txt.

A read is held back by a rule or listed in phone_safe_reads.txt. The proxy
passes a read that is in neither, so the audit is the only thing that names a
new one: it exits 1 until the read has a rule or a line.

A Socket.IO event the backend handles is in code_routes.HELD_EVENTS or
SAFE_EVENTS. The handlers are read from the checkout's source (`@socketio.on`),
and one in neither exits 1; the proxy holds it back until then.

A line or event of any list that the backend no longer has, or that a rule now
holds back, exits 1 as well: left in place it would open whatever is next
mounted at that name without a review. `--update` writes both route lists from
the backend as it is now, for the reviewer to read as a diff; it classifies
nothing by itself.

Routes of other extensions are their owner's. A write of one passes when its
extension.json lists it under "phone_safe_writes" and is held otherwise; the
audit prints those that are held and does not fail on them. Manifests are read
under the Guaardvark checkout: GUAARDVARK_ROOT, or, when that is unset, the
checkout on sys.path (the one the documented pytest command puts on
PYTHONPATH). --ignore names more prefixes to leave out.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Iterable, Optional

from . import code_routes, config

SAFE_FILE = code_routes.SAFE_FILE
SAFE_READS_FILE = code_routes.SAFE_READS_FILE
_READS = ("GET", "HEAD", "OPTIONS")
MACHINE, SWITCH, PHONE = "machine", "switch", "phone"
normalize = code_routes.normalize_rule


def sample(rule: str) -> str:
    """A path the rule would match, for the pattern rules."""
    return normalize(rule).replace("<path>", "x1/y2").replace("<>", "x1")


def classify(method: str, rule: str, safe: Iterable[tuple[str, str]]) -> Optional[str]:
    """machine, switch or phone for one write route; None when nobody has classified it."""
    path = sample(rule)
    if path.startswith(code_routes.MACHINE_ONLY_PREFIXES):
        return MACHINE
    if code_routes._rule_refusal(method, path):
        return SWITCH
    return PHONE if (method.upper(), normalize(rule)) in safe else None


load_safe = code_routes.load_safe


def _routes(routes: Iterable[dict], keep) -> list[tuple[str, str]]:
    found = set()
    for route in routes:
        for method in str(route.get("methods") or "").split(","):
            method = method.strip().upper()
            if method and keep(method):
                found.add((method, normalize(str(route.get("rule") or ""))))
    return sorted(found, key=lambda w: (w[1], w[0]))


def writes(routes: Iterable[dict]) -> list[tuple[str, str]]:
    """(method, normalized rule) for every write in the backend's /api/routes answer."""
    return _routes(routes, lambda m: m not in _READS)


def reads(routes: Iterable[dict]) -> list[tuple[str, str]]:
    """("GET", normalized rule) for every read under /api/ in the backend's /api/routes answer."""
    return [r for r in _routes(routes, lambda m: m == "GET") if r[1].startswith(code_routes.API)]


_HANDLER = re.compile(r"""socketio\.on\(\s*["']([^"']+)["']""")
# Not messages a phone sends: Socket.IO raises these itself.
_OWN_EVENTS = {"connect", "disconnect", "connect_error"}


def backend_events(guaardvark_root: Optional[Path]) -> Optional[set[str]]:
    """The Socket.IO events the checkout's backend handles; None when there is no checkout to read."""
    backend = guaardvark_root / "backend" if guaardvark_root else None
    if backend is None or not backend.is_dir():
        return None
    found: set[str] = set()
    for source in backend.rglob("*.py"):
        if {"venv", "tests", "site-packages", "node_modules"} & set(source.relative_to(backend).parts):
            continue
        try:
            found.update(_HANDLER.findall(source.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return found - _OWN_EVENTS


def audit_events(handled: Iterable[str]) -> dict:
    """{"unclassified": [...], "stale": [...]} for the events a backend handles."""
    handled = set(handled)
    known = set(code_routes.HELD_EVENTS) | code_routes.SAFE_EVENTS
    return {"unclassified": sorted(handled - known), "stale": sorted(known - handled)}


def fetch_routes(backend_url: str, timeout: float = 15) -> list[dict]:
    with urllib.request.urlopen(f"{backend_url.rstrip('/')}/api/routes", timeout=timeout) as r:
        return json.loads(r.read()).get("routes") or []


def checkout_on_path(entries: Optional[Iterable[str]] = None) -> Optional[Path]:
    """A Guaardvark checkout on sys.path, the one pytest is given via PYTHONPATH."""
    for entry in sys.path if entries is None else entries:
        if not entry:
            continue
        root = Path(entry).resolve()
        if (root / "backend").is_dir() and (root / "extensions").is_dir():
            return root
    return None


def install_root(explicit: Optional[Path] = None) -> Optional[Path]:
    """The checkout whose extensions this audit leaves out.

    `explicit` is the root from config, which is GUAARDVARK_ROOT. When that is
    unset, the checkout on sys.path is used."""
    return explicit if explicit is not None else checkout_on_path()


def _manifests(guaardvark_root: Optional[Path]) -> list[dict]:
    found = []
    if guaardvark_root is None:
        return found
    for manifest in sorted((guaardvark_root / "extensions").glob("*/extension.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            found.append(data)
    return found


def _prefixes(manifest: dict) -> list[str]:
    declared = manifest.get("url_prefixes")
    return [p.rstrip("/") for p in declared if isinstance(p, str) and p.startswith("/")] if isinstance(declared, list) else []


def extension_prefixes(guaardvark_root: Optional[Path]) -> list[str]:
    """URL prefixes of the extensions installed in that Guaardvark."""
    return [p for manifest in _manifests(guaardvark_root) for p in _prefixes(manifest)]


def extensions(guaardvark_root: Optional[Path]) -> code_routes.Extensions:
    """The other extensions installed in that Guaardvark, with the writes each lists as safe for a phone."""
    declared = []
    for manifest in _manifests(guaardvark_root):
        lines = manifest.get("phone_safe_writes")
        declared.append((_prefixes(manifest), code_routes.parse_lines(lines if isinstance(lines, list) else ())))
    return code_routes.Extensions(declared)


def audit_extensions(routes: Iterable[dict], ext: code_routes.Extensions) -> dict:
    """{"held": [...], "stale": [...], "misplaced": [...]} for the writes of other extensions.

    `held` are writes no manifest lists, `stale` listed writes the backend does not have, and
    `misplaced` lines a manifest lists outside its own prefixes, which count for nothing."""
    theirs = [(m, r) for m, r in writes(routes) if _under(r, ext.prefixes)]
    return {"held": [f"{m} {r}" for m, r in theirs if (m, r) not in ext.safe],
            "stale": sorted(f"{m} {r}" for m, r in ext.safe - set(theirs)),
            "misplaced": sorted(ext.misplaced)}


def _under(rule: str, prefixes: Iterable[str]) -> bool:
    return any(rule == p or rule.startswith(p + "/") for p in prefixes)


def audit(routes: Iterable[dict], safe: set[tuple[str, str]], ignore: Iterable[str] = (),
          safe_reads: Optional[set[tuple[str, str]]] = None) -> dict:
    """{"unclassified": [...], "stale": [...], "counts": {...}} for a backend's routes.

    `stale` are lines of a list that a rule now holds back, or that the backend no longer has.
    Reads are judged only when `safe_reads` is given; "reads" then counts them by class."""
    ignore = list(ignore)
    counts = {MACHINE: 0, SWITCH: 0, PHONE: 0}
    unclassified, stale = [], []

    def judge(found: list[tuple[str, str]], listed: set[tuple[str, str]], tally: dict) -> None:
        seen = set()
        for method, rule in found:
            if _under(rule, ignore):
                continue
            seen.add((method, rule))
            cls = classify(method, rule, listed)
            if cls is None:
                unclassified.append(f"{method} {rule}")
            else:
                tally[cls] += 1
        stale.extend(f"{m} {r}" for m, r in listed if (m, r) not in seen or classify(m, r, ()) is not None)

    judge(writes(routes), safe, counts)
    result = {"unclassified": unclassified, "stale": stale, "counts": counts}
    if safe_reads is not None:
        result["reads"] = {MACHINE: 0, SWITCH: 0, PHONE: 0}
        judge(reads(routes), safe_reads, result["reads"])
    stale.sort()
    return result


_HEADERS = {
    SAFE_FILE: [
        "# Write routes of the Guaardvark backend that a paired phone may use without",
        "# \"Allow running code\". Each line was reviewed and found to run no code, install",
        "# nothing, and leave the network setting and the desktop alone. route_audit.py",
        "# fails on a backend write that is neither here nor held back in code_routes.py,",
        "# and on a line here that the backend no longer has.",
    ],
    SAFE_READS_FILE: [
        "# Read routes (GET) of the Guaardvark backend that a paired phone may use without",
        "# \"Allow running code\". None shows the agent's screen or reads files outside",
        "# Guaardvark's own folders; those are held back in code_routes.py. The proxy passes",
        "# a read that is not listed, so route_audit.py is what names a new one: it fails on",
        "# a backend read that is neither here nor held back, and on a line here that the",
        "# backend no longer has.",
    ],
}


def write_safe(routes: Iterable[dict], ignore: Iterable[str], path: Path = SAFE_FILE) -> int:
    """Writes the write list; `write_safe_reads` writes the read list."""
    return _write_list(writes(routes), ignore, path, _HEADERS[SAFE_FILE])


def write_safe_reads(routes: Iterable[dict], ignore: Iterable[str], path: Path = SAFE_READS_FILE) -> int:
    return _write_list(reads(routes), ignore, path, _HEADERS[SAFE_READS_FILE])


def _write_list(found: list[tuple[str, str]], ignore: Iterable[str], path: Path, header: list[str]) -> int:
    ignore = list(ignore)
    lines = [f"{m} {r}" for m, r in found if not _under(r, ignore) and classify(m, r, ()) is None]
    path.write_text("\n".join(header + [""] + lines) + "\n", encoding="utf-8")
    return len(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--backend", help="backend address (default: the configured one)")
    parser.add_argument("--ignore", action="append", default=[], help="a URL prefix to leave out; repeatable")
    parser.add_argument("--update", action="store_true", help="rewrite the two route lists from the backend")
    args = parser.parse_args(argv)
    cfg = config.load()
    try:
        routes = fetch_routes(args.backend or cfg.backend_url)
    except (OSError, ValueError) as e:
        print(f"ERROR: could not read the backend's routes: {e}", file=sys.stderr)
        return 2
    root = install_root(cfg.guaardvark_root)
    ignore = extension_prefixes(root) + [p.rstrip("/") for p in args.ignore]
    if args.update:
        print(f"Wrote {write_safe(routes, ignore)} routes to {SAFE_FILE} and {write_safe_reads(routes, ignore)} "
              f"to {SAFE_READS_FILE}. Read the diff before committing it.")
        return 0
    result = audit(routes, load_safe(), ignore, load_safe(SAFE_READS_FILE))
    c, r = result["counts"], result["reads"]
    print(f"Writes: {c[SWITCH]} held back by the switch, {c[MACHINE]} at the machine only, {c[PHONE]} open to phones.")
    print(f"Reads: {r[SWITCH]} held back by the switch, {r[MACHINE]} at the machine only, {r[PHONE]} open to phones.")
    handled = backend_events(root)
    events = audit_events(handled) if handled is not None else {"unclassified": [], "stale": []}
    if handled is None:
        print("Live-connection events were not checked: no Guaardvark checkout to read them from.")
    else:
        print(f"Events: {len(handled & set(code_routes.HELD_EVENTS))} held back by the switch, "
              f"{len(handled & code_routes.SAFE_EVENTS)} open to phones.")
    theirs = audit_extensions(routes, extensions(root))
    for line in theirs["held"]:
        print(f"held back until its extension lists it under phone_safe_writes: {line}")
    for line in theirs["stale"]:
        print(f"listed by an extension that has no such route: {line}")
    for line in theirs["misplaced"]:
        print(f"listed by an extension outside its own prefixes, and ignored: {line}")
    for line in result["stale"]:
        print(f"stale: {line}")
    for event in events["stale"]:
        print(f"stale event in code_routes.py: {event}")
    for line in result["unclassified"]:
        print(f"UNCLASSIFIED: {line}")
    for event in events["unclassified"]:
        print(f"UNCLASSIFIED EVENT: {event}")
    failed = False
    if result["unclassified"] or events["unclassified"]:
        print("Hold each back in code_routes.py (RULES, HELD_EVENTS), or add it to phone_safe_writes.txt, "
              "phone_safe_reads.txt or SAFE_EVENTS after reading what it does.", file=sys.stderr)
        failed = True
    if result["stale"] or events["stale"]:
        print("Remove each stale line or event. A name left on a list is open to a phone when something new is "
              "mounted on it.", file=sys.stderr)
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
