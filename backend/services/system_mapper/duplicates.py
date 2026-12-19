"""The same job written more than once.

Two signals, both from the per-file facts:

  * Copies: functions in different files whose bodies are the same once local
    names and literal values are taken out (the ``shape`` hash in facts.py,
    for functions of CLONE_MIN_LINES lines or more). A helper pasted into a
    second module and left to drift shows up here while the two still match.
  * Same-name families: a module-level function with a specific name (two
    words or more when private, three when public) defined in three or more
    files with a real body in each. The bodies have usually diverged, so this
    is a list of places to look, not proof of duplication.

Both are advisory and never dispatched: which copy should be the one place is
a decision, not a mechanical fix.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .core import Finding, FindingKind, Severity
from .corpus import is_test_path

# A same-name family needs this many files, and a body this long in each.
FAMILY_MIN_FILES = 3
FAMILY_MIN_LINES = 8
# Names every module is entitled to.
_COMMON_NAMES = frozenset({
    "main", "run", "register", "setup", "create_app", "health", "handler", "execute", "init", "get",
    "start", "stop", "parse_args", "cli", "app", "index", "status", "wrapper", "decorator", "load",
    "save", "register_blueprints", "upgrade", "downgrade", "build_parser", "list", "create", "delete",
    "update", "validate", "process", "handle", "build", "render", "generate", "close", "reset", "info",
    "health_check", "healthz", "get_status", "get_config", "configure", "initialize", "cleanup", "ping",
    "lifespan", "root", "version", "models", "search", "download", "upload", "cancel", "progress",
})
_MAX_MEMBERS = 30


def analyze(corpus) -> dict[str, Any]:
    """Find copied functions and same-name families. Never raises."""
    findings: list[Finding] = []
    stats: dict[str, Any] = {"applicable": True, "clone_groups": 0, "cloned_functions": 0,
                             "cloned_lines": 0, "name_families": 0}
    graph: dict[str, Any] = {"clones": [], "families": []}
    try:
        by_shape: dict[str, list[dict]] = defaultdict(list)
        by_name: dict[str, list[dict]] = defaultdict(list)
        for rel in corpus.python_files():
            if is_test_path(rel):
                continue
            f = corpus.facts[rel]
            for d in f.get("defs", []):
                if d["kind"] == "class":
                    continue
                lines = d["end"] - d["line"] + 1
                member = {"file": rel, "name": d["qualname"], "line": d["line"], "lines": lines}
                if d.get("shape"):
                    by_shape[d["shape"]].append(member)
                if d["kind"] == "function" and lines >= FAMILY_MIN_LINES and "." not in d["qualname"]:
                    by_name[d["name"]].append(member)

        cloned: set[tuple[str, str]] = set()
        groups = []
        for shape, members in by_shape.items():
            files = {m["file"] for m in members}
            if len(files) < 2:
                continue
            members.sort(key=lambda m: (m["file"], m["line"]))
            groups.append((shape, members))
        groups.sort(key=lambda g: -sum(m["lines"] for m in g[1]))
        for shape, members in groups:
            copies = len(members)
            lines = max(m["lines"] for m in members)
            names = sorted({m["name"].rsplit(".", 1)[-1] for m in members})
            for m in members:
                cloned.add((m["file"], m["name"]))
            stats["clone_groups"] += 1
            stats["cloned_functions"] += copies
            stats["cloned_lines"] += sum(m["lines"] for m in members[1:])
            graph["clones"].append({"shape": shape, "names": names, "members": members})
            where = ", ".join(f"{m['file']}:{m['line']}" for m in members[:4])
            more = f", and {copies - 4} more" if copies > 4 else ""
            findings.append(Finding(
                kind=FindingKind.DUPLICATE_CODE,
                severity=Severity.LOW if (copies >= 3 or lines >= 30) else Severity.INFO,
                summary=(f"{'/'.join(names[:3])}: the same {lines}-line body in {copies} places "
                         f"({where}{more})"),
                paths=sorted({m["file"] for m in members}),
                evidence={"key": f"clone:{shape}", "type": "same body", "lines": lines,
                          "members": members[:_MAX_MEMBERS], "members_total": copies},
            ))

        for name, members in sorted(by_name.items()):
            if name in _COMMON_NAMES or name.startswith("__") or name.startswith("test"):
                continue
            # One-word names are interfaces by design (publish, probe, _load);
            # a helper someone copied has a specific name.
            words = [w for w in name.strip("_").split("_") if w]
            if len(words) < (2 if name.startswith("_") else 3):
                continue
            files = {m["file"] for m in members}
            if len(files) < FAMILY_MIN_FILES:
                continue
            if all((m["file"], m["name"]) in cloned for m in members):
                continue        # already reported as copies
            members.sort(key=lambda m: (m["file"], m["line"]))
            stats["name_families"] += 1
            graph["families"].append({"name": name, "members": members})
            where = ", ".join(f"{m['file']}:{m['line']}" for m in members[:4])
            more = f", and {len(members) - 4} more" if len(members) > 4 else ""
            findings.append(Finding(
                kind=FindingKind.DUPLICATE_CODE,
                severity=Severity.INFO,
                summary=f"{name}() is defined in {len(files)} modules ({where}{more})",
                paths=sorted(files),
                evidence={"key": f"name:{name}", "type": "same name",
                          "members": members[:_MAX_MEMBERS], "members_total": len(members)},
            ))
    except Exception as exc:  # never breaks the map
        stats["error"] = repr(exc)
    return {"graph": graph, "findings": findings, "stats": stats}
