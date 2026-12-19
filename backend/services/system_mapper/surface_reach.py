"""What the product's real surfaces reach, function by function.

The dependency graph answers "is this module imported"; an API file is
imported at startup whether or not anything calls its routes, so by that test
nearly everything is active. This analyzer starts from the places a person, a
client or a schedule actually enters the code and follows references from
there, marking every function, class and method with the first tier that
reaches it:

    surface  startup code, a route some client calls or that fired at runtime,
             a registered tool, a scheduled task, a command-line entry, a
             handler registered by a decorator (Socket.IO, signals, commands)
    ghost    only a route no client calls and that never fired
    script   only a hand-run script or an ``if __name__ == "__main__"`` block
    tests    only tests
    none     nothing

Resolution is static and by name where the type is unknown: ``obj.save()``
keeps every ``save`` method of a reached class. The bias is therefore toward
calling code used, and what lands in ghost, script, tests and none is the
dependable part. It is still advisory: a function reached through a string
built at run time, a path computed from a folder listing or a framework
convention this analyzer does not know reads as unreached.

For frontend/src the same question is asked per file (does the app entry
import it, directly or through other files) and per export of a loaded file
(does any other loaded file import that name).
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any

from .core import Finding, FindingKind, Severity
from .corpus import is_test_path

TIERS = ("surface", "ghost", "script", "tests", "none")

# Decorators that change how a function behaves, not who calls it.
_PASSIVE_DECORATORS = frozenset({
    "dataclass", "staticmethod", "classmethod", "property", "abstractmethod", "contextmanager",
    "asynccontextmanager", "lru_cache", "cache", "cached_property", "wraps", "setter", "getter",
    "deleter", "overload", "total_ordering", "final", "override", "no_grad", "inference_mode",
    "validates", "hybrid_property", "option", "argument", "describe", "autocomplete", "choices",
    "pass_context", "pass_obj", "retry", "singledispatch", "register",
})
_HTTP_DECORATORS = frozenset({"route", "get", "post", "put", "patch", "delete", "websocket", "api_route"})
_TASK_DECORATORS = frozenset({"task", "shared_task", "periodic_task"})

# Methods a base class or framework calls by name on a subclass.
_CALLBACK_METHOD = re.compile(
    r"^(on_[a-z_]+|setup_hook|cog_[a-z_]+|callback|interaction_check|visit_[A-Za-z_]+|generic_visit"
    r"|do_[A-Z]+|emit|filter|default|run|handle|log_message|setUp|tearDown)$")

# A file with less unreached code than this is not reported.
MIN_REPORT_LINES = 25
_SYMBOLS_IN_EVIDENCE = 40

# Scripts under these folders are run by hand, not by the product.
_HAND_RUN_DIRS = ("scripts/",)
_CONSOLE_SCRIPT = re.compile(r"""=\s*["']([A-Za-z_][\w.]*):([A-Za-z_]\w*)["']""")
_FRONTEND_ENTRY = re.compile(r"""<script[^>]+src=["']/?(src/[^"']+)["']""")


class _Node:
    __slots__ = ("rel", "qual", "kind", "line", "end", "lines", "decorators")

    def __init__(self, rel, qual, kind, line, end, decorators=()):
        self.rel, self.qual, self.kind, self.line, self.end = rel, qual, kind, line, end
        self.lines = 0
        self.decorators = decorators


def _hand_run(rel: str) -> bool:
    """A file a person runs: anything under the top-level scripts folder, and
    Python under any other scripts folder. A plugin's scripts/start.sh is how
    the product starts that plugin, so shell files there are not hand-run."""
    return rel.startswith(_HAND_RUN_DIRS) or (rel.endswith(".py") and "/scripts/" in rel)


# ── frontend ────────────────────────────────────────────────────────────────

def frontend_entries(corpus) -> list[str]:
    """The files the frontend starts from: the scripts frontend/index.html
    loads, else the usual main file."""
    found: list[str] = []
    index = corpus.root / "frontend" / "index.html"
    try:
        text = index.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""
    for m in _FRONTEND_ENTRY.finditer(text):
        rel = "frontend/" + m.group(1)
        if rel in corpus.facts:
            found.append(rel)
    if not found:
        for name in ("main.jsx", "main.tsx", "main.js", "index.jsx", "index.tsx", "index.js"):
            rel = f"frontend/src/{name}"
            if rel in corpus.facts:
                found.append(rel)
                break
    return found


def frontend_loaded(corpus) -> set[str] | None:
    """Files under frontend/ the app entry imports, directly or through other
    files (static, dynamic and glob imports). None when no entry is found."""
    cached = getattr(corpus, "_frontend_loaded", False)
    if cached is not False:
        return cached
    entries = frontend_entries(corpus)
    if not entries:
        corpus._frontend_loaded = None
        return None
    out_edges: dict[str, list[str]] = defaultdict(list)
    for e in corpus.edges():
        if e.kind != "type" and not e.src.endswith(".py"):
            out_edges[e.src].append(e.dst)
    seen = set(entries)
    stack = list(entries)
    while stack:
        for dst in out_edges.get(stack.pop(), ()):
            if dst not in seen and not is_test_path(dst):
                seen.add(dst)
                stack.append(dst)
    corpus._frontend_loaded = seen
    return seen


def _frontend_report(corpus) -> dict[str, Any]:
    """Unloaded source files and unused exports under frontend/src."""
    loaded = frontend_loaded(corpus)
    if loaded is None:
        return {"applicable": False}
    source = [r for r in corpus.js_files()
              if r.startswith("frontend/src/") and not is_test_path(r) and "/locales/" not in r]
    unloaded = sorted(r for r in source if r not in loaded)

    # Which exports of each loaded file another loaded file imports.
    used: dict[str, set[str]] = defaultdict(set)
    whole: set[str] = set()                      # imported as a namespace, or re-exported whole
    for rel in loaded:
        f = corpus.facts.get(rel) or {}
        for imp in f.get("imports", []):
            target = corpus.resolve_js(rel, imp["spec"]) if imp["kind"] != "glob" else None
            if not target:
                continue
            names = imp.get("names") or {}
            if imp["kind"] in ("lazy", "require"):
                whole.add(target)          # what the caller takes from it is not known
            for exported in names.values():
                if exported == "*":
                    whole.add(target)
                else:
                    used[target].add(exported)
    unused: dict[str, list[str]] = {}
    for rel in sorted(loaded):
        if rel in whole or not rel.startswith("frontend/src/"):
            continue
        f = corpus.facts.get(rel) or {}
        default = f.get("default_export") or ""
        tokens = f.get("calls") or []
        called_here = {c[2].split(".")[0] for c in tokens}
        names = []
        for name in sorted(f.get("exports") or ()):
            if name in used[rel] or name == "default":
                continue
            if name == default and "default" in used[rel]:
                continue
            if name in called_here:
                continue          # also used inside its own file
            names.append(name)
        if names:
            unused[rel] = names
    lines = {r: (corpus.facts[r].get("lines") or 0) for r in unloaded}
    return {"applicable": True, "entries": frontend_entries(corpus), "loaded": len(loaded),
            "source_files": len(source), "unloaded": unloaded, "unloaded_lines": sum(lines.values()),
            "unused_exports": unused}


# ── python ──────────────────────────────────────────────────────────────────

class _Graph:
    def __init__(self, corpus, routes, tool_graph, celery_tasks, dynamic_by_source, fired):
        self.corpus = corpus
        self.routes = routes or []
        self.tools = (tool_graph or {}).get("registered_tools") or []
        self.tasks = celery_tasks or []
        self.dynamic = dynamic_by_source or {}
        self.fired = fired or {}
        self.nodes: dict[tuple[str, str], _Node] = {}
        self.by_file: dict[str, dict[str, _Node]] = defaultdict(dict)
        self.methods: dict[tuple[str, str], list[_Node]] = defaultdict(list)
        self.tier: dict[tuple[str, str], str] = {}
        self.live_names: set[str] = set()
        self.waiting: dict[str, list[_Node]] = defaultdict(list)
        self.root_reasons: dict[str, int] = defaultdict(int)
        self._build_nodes()
        self._build_imports()

    # -- nodes ---------------------------------------------------------------
    def _build_nodes(self) -> None:
        for rel in self.corpus.python_files():
            f = self.corpus.facts[rel]
            if f.get("error"):
                continue
            total = f.get("lines") or 0
            module = _Node(rel, "", "module", 1, total)
            self._add(module)
            top_span = 0
            method_span: dict[str, int] = defaultdict(int)
            for d in f.get("defs", []):
                node = _Node(rel, d["qualname"], d["kind"], d["line"], d["end"],
                             tuple(d.get("decorators") or ()))
                span = d["end"] - d["line"] + 1
                if d["kind"] == "method":
                    owner = d["qualname"].rsplit(".", 1)[0]
                    if "." in owner:
                        continue                      # a class inside a class: counted with its owner
                    node.lines = span
                    method_span[owner] += span
                    self.methods[(rel, owner)].append(node)
                elif "." in d["qualname"]:
                    continue                          # a nested class
                else:
                    node.lines = span
                    top_span += span
                self._add(node)
            for owner, span in method_span.items():
                cls = self.by_file[rel].get(owner)
                if cls is not None:
                    cls.lines = max(cls.lines - span, 0)
            main = f.get("main")
            if main:
                node = _Node(rel, "<main>", "main", main[0], main[1])
                node.lines = main[1] - main[0] + 1
                top_span += node.lines
                self._add(node)
            module.lines = max(total - top_span, 0)

    def _add(self, node: _Node) -> None:
        self.nodes[(node.rel, node.qual)] = node
        self.by_file[node.rel][node.qual] = node

    def _enclosing(self, rel: str, line: int) -> str:
        best = None
        for node in self.by_file[rel].values():
            if node.kind in ("function", "method", "main") and node.line <= line <= node.end:
                if best is None or node.line >= best.line:
                    best = node
        if best is None:
            for node in self.by_file[rel].values():
                if node.kind == "class" and node.line <= line <= node.end:
                    return node.qual
        return best.qual if best else ""

    # -- imports -------------------------------------------------------------
    def _build_imports(self) -> None:
        self.top_imports: dict[str, set[str]] = defaultdict(set)
        self.any_imports: dict[str, set[str]] = defaultdict(set)
        self.lazy_of: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.by_name_loaded: set[str] = set()       # loaded by a name in a string, binds nothing
        for e in self.corpus.edges():
            if not e.src.endswith(".py") or e.dst not in self.by_file or e.kind == "type":
                continue
            self.any_imports[e.src].add(e.dst)
            if e.kind == "top":
                self.top_imports[e.src].add(e.dst)
            elif e.src in self.by_file:
                self.lazy_of[(e.src, self._enclosing(e.src, e.line))].add(e.dst)
            bound = {target for target, _sym in self.corpus.bindings(e.src).values()}
            if e.dst not in bound:
                self.by_name_loaded.add(e.dst)
        self.by_basename: dict[str, list[str]] = defaultdict(list)
        self.by_suffix: dict[str, list[str]] = defaultdict(list)
        for rel in self.by_file:
            if is_test_path(rel):
                continue
            self.by_basename[PurePosixPath(rel).name].append(rel)
            parts = list(PurePosixPath(rel).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for i in range(len(parts) - 1):
                self.by_suffix[".".join(parts[i:])].append(rel)
        self.task_node: dict[str, tuple[str, str]] = {}
        for t in self.tasks:
            key = self._task_key(t)
            if key:
                self.task_node[t["name"]] = key

    def _task_key(self, t: dict) -> tuple[str, str] | None:
        rel = t.get("file")
        if rel not in self.by_file:
            return None
        if t.get("function") in self.by_file[rel]:
            return (rel, t["function"])
        return (rel, self._enclosing(rel, t.get("line") or 0))

    def resolve(self, rel: str, name: str, depth: int = 0) -> list[_Node]:
        """What a bare name used in ``rel`` may denote."""
        if depth > 6:
            return []
        node = self.by_file.get(rel, {}).get(name)
        if node is not None and node.kind in ("function", "class"):
            return [node]
        bound = self.corpus.bindings(rel).get(name)
        if not bound:
            return []
        target, symbol = bound
        if target not in self.by_file:
            return []
        if symbol:
            hit = self.resolve(target, symbol, depth + 1)
            if hit:
                return hit
        return [self.by_file[target][""]]

    # -- propagation ---------------------------------------------------------
    def run(self, tier: str, roots: list[tuple[str, str]]) -> None:
        work: list[tuple[str, str]] = []

        def mark(key: tuple[str, str]) -> None:
            if key in self.nodes and key not in self.tier:
                self.tier[key] = tier
                work.append(key)

        def need(name: str) -> None:
            if name not in self.live_names:
                self.live_names.add(name)
                for node in self.waiting.pop(name, ()):
                    mark((node.rel, node.qual))

        for key in roots:
            mark(key)
        while work:
            rel, qual = work.pop()
            node = self.nodes[(rel, qual)]
            mark((rel, ""))
            if node.kind == "module":
                for target in self.top_imports.get(rel, ()):
                    mark((target, ""))
                if rel in self.by_name_loaded:
                    # A module loaded by name is used as ``module.function``.
                    for other in self.by_file[rel].values():
                        if other.kind in ("function", "class"):
                            if other.qual in self.live_names:
                                mark((rel, other.qual))
                            else:
                                self.waiting[other.qual].append(other)
            for target in self.lazy_of.get((rel, qual), ()):
                mark((target, ""))
            if node.kind == "method":
                mark((rel, qual.rsplit(".", 1)[0]))
            if node.kind == "class":
                for method in self.methods.get((rel, qual), ()):
                    name = method.qual.rsplit(".", 1)[1]
                    if (name.startswith("__") and name.endswith("__")) or name in self.live_names \
                            or _CALLBACK_METHOD.match(name):
                        mark((rel, method.qual))
                    else:
                        self.waiting[name].append(method)
            facts = self.corpus.facts[rel]
            scope = (facts.get("scopes") or {}).get(qual)
            if not scope:
                continue
            # Listing a name in __all__ offers it; it does not use it.
            exported = facts.get("exports") or () if node.kind == "module" else ()
            for name in scope["names"]:
                for hit in self.resolve(rel, name):
                    mark((hit.rel, hit.qual))
            for ref in scope["attrs"]:
                base, attr = ref.split(".", 1)
                found = False
                if base:
                    for hit in self.resolve(rel, base):
                        if hit.kind == "module" and attr in self.by_file[hit.rel]:
                            mark((hit.rel, attr))
                            found = True
                        elif hit.kind == "class" and f"{hit.qual}.{attr}" in self.by_file[hit.rel]:
                            mark((hit.rel, f"{hit.qual}.{attr}"))
                            found = True
                need(attr)
                if not found:
                    for target in self.any_imports.get(rel, ()):
                        other = self.by_file[target].get(attr)
                        if other is not None and other.kind in ("function", "class"):
                            mark((target, attr))
            for text in scope["strings"]:
                if text in exported:
                    continue
                if text.endswith(".py"):
                    files = self.by_basename.get(text, ())
                    if len(files) <= 3:
                        for target in files:
                            mark((target, ""))
                            mark((target, "<main>"))
                    continue
                if ":" in text:
                    module, function = text.split(":", 1)
                    for target in self.by_suffix.get(module, ()):
                        mark((target, function))
                    continue
                if "." in text:
                    for target in self.by_suffix.get(text, ()):
                        mark((target, ""))
                        mark((target, "<main>"))
                        if target.endswith("/__init__.py"):
                            runner = target[:-len("__init__.py")] + "__main__.py"
                            mark((runner, ""))
                            mark((runner, "<main>"))
                    if text in self.task_node:
                        mark(self.task_node[text])
                    continue
                need(text)
                if text in self.task_node:
                    mark(self.task_node[text])
                own = self.by_file[rel].get(text)
                if own is not None and own.kind in ("function", "class"):
                    mark((rel, text))
                for target in self.any_imports.get(rel, ()):
                    other = self.by_file[target].get(text)
                    if other is not None and other.kind in ("function", "class"):
                        mark((target, text))

    # -- roots ---------------------------------------------------------------
    def roots(self) -> dict[str, list[tuple[str, str]]]:
        out: dict[str, list[tuple[str, str]]] = {t: [] for t in TIERS[:-1]}

        def add(tier: str, key: tuple[str, str], why: str) -> None:
            if key in self.nodes:
                out[tier].append(key)
                self.root_reasons[why] += 1

        entries = self.corpus.entry_points()
        console = self._console_scripts()
        dynamic = set()
        for source in ("blueprint", "celery_task", "plugin_json"):
            dynamic |= set(self.dynamic.get(source) or ())
        from .corpus import module_name

        route_tier: dict[tuple[str, str], str] = {}
        for r in self.routes:
            key = (r["file"], r["function"])
            called = bool(r.get("clients")) or "clients" not in r
            if called:
                route_tier[key] = "surface"
            else:
                route_tier.setdefault(key, "ghost")

        for rel, nodes in self.by_file.items():
            if is_test_path(rel):
                for node in nodes.values():
                    add("tests", (rel, node.qual), "test file")
                continue
            hand = _hand_run(rel)
            starters = [s for s in entries.get(rel, ()) if not is_test_path(s)]
            if any(not _hand_run(s) for s in starters) or module_name(rel) in dynamic or rel in console:
                add("surface", (rel, ""), "started by the product or loaded at startup")
                if any(not _hand_run(s) for s in starters) or rel in console:
                    add("surface", (rel, "<main>"), "started by the product or loaded at startup")
            elif hand or starters:
                add("script", (rel, ""), "hand-run script")
            if (rel, "<main>") in self.nodes:
                add("script", (rel, "<main>"), "__main__ block")
            for function in console.get(rel, ()):
                add("surface", (rel, function), "console script")
            for node in nodes.values():
                if node.kind not in ("function", "method", "class"):
                    continue
                name = node.qual.rsplit(".", 1)[-1]
                for dec in node.decorators:
                    last = dec.rsplit(".", 1)[-1]
                    if last in _PASSIVE_DECORATORS or last in _TASK_DECORATORS:
                        continue
                    if last in _HTTP_DECORATORS and (rel, name) in route_tier:
                        tier = route_tier[(rel, name)]
                        add(tier, (rel, node.qual), "route with a caller" if tier == "surface"
                            else "route no client calls")
                        continue
                    add("script" if hand else "surface", (rel, node.qual), "handler registered by a decorator")

        for t in self.tools:
            add("surface", (t.get("file"), t.get("class")), "registered tool")
        fired_tasks = set(self.fired.get("tasks") or ())
        for t in self.tasks:
            key = self._task_key(t)
            if key and ("schedule" in (t.get("started_by") or ()) or t["name"] in fired_tasks):
                add("surface", key, "scheduled or run task")
        return out

    def _console_scripts(self) -> dict[str, list[str]]:
        """{file: [functions]} named as console scripts in a packaging file."""
        out: dict[str, list[str]] = defaultdict(list)
        for src in self.corpus.all_files:
            if PurePosixPath(src).name not in ("pyproject.toml", "setup.py", "setup.cfg"):
                continue
            try:
                text = (self.corpus.root / src).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            base = str(PurePosixPath(src).parent)
            for module, function in _CONSOLE_SCRIPT.findall(text):
                for prefix in ((base.replace("/", ".") + ".") if base != "." else "", ""):
                    hit = self.corpus.module_lookup.get(prefix + module)
                    if hit:
                        out[hit].append(function)
                        break
        return out


def analyze(corpus, *, routes: list[dict] | None = None, tool_graph: dict | None = None,
            celery_tasks: list[dict] | None = None, dynamic_by_source: dict | None = None,
            fired: dict | None = None) -> dict[str, Any]:
    """Tier every Python definition and every frontend file. Never raises.

    ``routes`` are reachability's routes, each with ``clients`` (who calls
    it, a recorded run included); ``fired`` holds the task names known to
    have run.
    """
    findings: list[Finding] = []
    stats: dict[str, Any] = {"applicable": True}
    graph: dict[str, Any] = {"files": {}, "frontend": {"applicable": False}}
    try:
        g = _Graph(corpus, routes, tool_graph, celery_tasks, dynamic_by_source, fired)
        roots = g.roots()
        for tier in TIERS[:-1]:
            g.run(tier, roots[tier])

        totals: dict[str, int] = defaultdict(int)
        def_counts: dict[str, int] = defaultdict(int)
        for rel, nodes in g.by_file.items():
            if is_test_path(rel):
                continue
            tally: dict[str, int] = defaultdict(int)
            unreached = []
            for node in nodes.values():
                tier = g.tier.get((rel, node.qual), "none")
                tally[tier] += node.lines
                if node.kind != "module":
                    def_counts[tier] += 1
                    if tier != "surface":
                        unreached.append([node.qual, node.kind, tier, node.line, node.lines])
            for tier, n in tally.items():
                totals[tier] += n
            module_tier = g.tier.get((rel, ""), "none")
            unreached.sort(key=lambda u: -u[4])
            graph["files"][rel] = {"lines": dict(tally), "module": module_tier, "unreached": unreached}

            hand = _hand_run(rel)
            wasted = sum(n for tier, n in tally.items()
                         if tier in ("ghost", "tests", "none") or (tier == "script" and not hand))
            if hand or wasted < MIN_REPORT_LINES:
                continue
            listed = [u for u in unreached if u[2] != "script" or not hand]
            whole = module_tier != "surface"
            by_tier = {t: tally[t] for t in ("ghost", "script", "tests", "none") if tally.get(t)}
            parts = ", ".join(f"{n} {_TIER_WORDS[t]}" for t, n in by_tier.items())
            if whole:
                summary = (f"No surface loads {rel} ({sum(tally.values())} lines: {parts})")
            else:
                summary = (f"{wasted} lines in {len(listed)} definitions of {rel} are not reached "
                           f"from any surface ({parts})")
            findings.append(Finding(
                kind=FindingKind.STRANDED_CODE,
                severity=Severity.LOW if (whole or wasted >= 100) else Severity.INFO,
                summary=summary,
                paths=[rel],
                evidence={"key": rel, "module_tier": module_tier, "lines_by_tier": by_tier,
                          "symbols": [{"name": u[0], "kind": u[1], "tier": u[2], "line": u[3], "lines": u[4]}
                                      for u in listed[:_SYMBOLS_IN_EVIDENCE]],
                          "symbols_total": len(listed)},
            ))

        front = _frontend_report(corpus)
        graph["frontend"] = front
        if front.get("applicable"):
            for rel in front["unloaded"]:
                lines = corpus.facts[rel].get("lines") or 0
                findings.append(Finding(
                    kind=FindingKind.STRANDED_CODE,
                    severity=Severity.LOW,
                    summary=f"The app never loads {rel} ({lines} lines): nothing imported from the entry reaches it",
                    paths=[rel],
                    evidence={"key": rel, "module_tier": "none", "lines_by_tier": {"none": lines}},
                ))
            for rel, names in front["unused_exports"].items():
                findings.append(Finding(
                    kind=FindingKind.STRANDED_CODE,
                    severity=Severity.INFO,
                    summary=(f"{len(names)} export(s) of {rel} are imported by no loaded file: "
                             f"{', '.join(names[:8])}{'…' if len(names) > 8 else ''}"),
                    paths=[rel],
                    evidence={"key": rel + "#exports", "exports": names},
                ))

        graph["roots"] = dict(g.root_reasons)
        stats.update({
            "python_lines_by_tier": {t: totals.get(t, 0) for t in TIERS},
            "definitions_by_tier": {t: def_counts.get(t, 0) for t in TIERS},
            "files_reported": sum(1 for f in findings if f.kind == FindingKind.STRANDED_CODE),
            "frontend_unloaded_files": len(front.get("unloaded") or ()),
            "frontend_unloaded_lines": front.get("unloaded_lines", 0),
            "frontend_files_with_unused_exports": len(front.get("unused_exports") or ()),
            "frontend_unused_exports": sum(len(v) for v in (front.get("unused_exports") or {}).values()),
        })
    except Exception as exc:  # never breaks the map
        stats["error"] = repr(exc)
    return {"graph": graph, "findings": findings, "stats": stats}


_TIER_WORDS = {
    "ghost": "behind routes nothing calls",
    "script": "run by hand only",
    "tests": "used by tests only",
    "none": "referenced nowhere",
}
