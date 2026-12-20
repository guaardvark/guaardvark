"""Dynamic-dispatch registry edges (B3).

The dependency_graph analyzer is *import-only*: it builds module → set(imported
modules) from AST. That misses every module reached by a string-keyed dispatch
table — Celery task-name strings, Flask blueprint auto-registration, plugin.json
route declarations, MCP/LLM tool tables. Such modules have zero static importers
and would be (wrongly) flagged DORMANT_MODULE.

This analyzer surveys those dynamic-dispatch surfaces and produces a *set of
module names that are reached via dispatch*. `codebase_map()` passes that set
into `dependency_graph.analyze()` (and post-filters as a belt-and-suspenders),
so dynamically-reached modules are suppressed from the dormant finding.

A second pass, ``runtime`` (run by ``codebase_map`` once the query index
exists), says where each task runs and how it shares the GPU: the queue
``celery_app.task_routes`` sends it to, the worker process that consumes that
queue (``start_celery.sh`` and the on-demand workers in research_worker.py),
and what its code reaches through resolved calls: a GPU claim
(``gpu_session``), a GPU check (``gpu_reserved_reason`` and the like, or the
task base's lists in gpu_check.py) and an Ollama model call. That pass does
emit findings: a task routed to a queue no worker consumes, and a task that
can call a model with no GPU check.

Design contract (mirrors the sibling analyzers):
  * `analyze(root, extra_excludes=...) -> {"graph", "findings", "stats"}`.
  * Never raises. Any internal failure degrades to an empty result + a note in
    stats; the dormant-suppression simply does nothing.
  * Purely static (the per-file facts + json). No imports of the live app, no
    subprocess.

It emits NO new findings of its own — its whole job is to REDUCE false-positive
dormant findings. (`graph["dynamic_modules"]` is the payload other analyzers read.)
"""
from __future__ import annotations

import ast
import fnmatch
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import facts as facts_mod
from .core import source_files


def _module_name(rel: Path) -> str:
    """Convert backend/services/foo.py -> backend.services.foo (mirror dep graph)."""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_facts(root: Path, extra_excludes: frozenset[str], corpus=None, under: Path | None = None):
    """(relative path, facts) for each surveyed Python file, from the corpus
    when one is given, else from the per-file facts cache."""
    if corpus is not None:
        prefix = "" if under is None else under.relative_to(corpus.root).as_posix() + "/"
        for rel in corpus.python_files():
            if rel.startswith(prefix):
                yield Path(rel), corpus.facts[rel]
        return
    for py in source_files(root, extra_excludes, pattern="*.py", under=under):
        try:
            rel = py.relative_to(root)
        except ValueError:
            continue
        f = facts_mod.file_facts(py, rel.as_posix())
        if f is not None and f.get("error") is None:
            yield rel, f


# ── Celery task-name strings ─────────────────────────────────────────────────

def celery_tasks(root: Path, extra_excludes: frozenset[str] = frozenset(), corpus=None) -> list[dict]:
    """Every Celery task the source defines:
    {name, module, file, function, line, started_by, start_routes}.

    ``name`` is the explicit ``name=`` when given, else Celery's default,
    ``<module>.<function>``. ``started_by`` and ``start_routes`` say what
    starts the task (see ``_mark_starts``)."""
    out: list[dict] = []
    all_facts = list(_python_facts(root, extra_excludes, corpus))
    for rel, f in all_facts:
        mod = _module_name(rel)
        for t in f.get("tasks", []):
            name = t.get("name") or (f"{mod}.{t['function']}" if t.get("function") else None)
            if not name:
                continue
            out.append({"name": name, "module": mod, "file": rel.as_posix(),
                        "function": t.get("function"), "line": t.get("line")})
    _mark_starts(out, all_facts)
    return out


def _mark_starts(tasks: list[dict], all_facts) -> None:
    """Set ``started_by`` and ``start_routes`` on each task from the places
    the source starts it (the ``task_sends`` facts).

    ``started_by`` is a sorted subset of:
      "schedule"  named in a {"task": ...} schedule entry (Celery beat)
      "route"     started inside a Flask route handler: a person or a client
                  asked for it
      "code"      started anywhere else (another task, a service, a signal)
    Empty means no start was found. ``start_routes`` lists the routes, as
    "POST /api/x". A function name two tasks share counts as "code", since
    the call cannot be pinned to one of them, and a task re-queuing itself
    is not a start."""
    by_function: dict[str, set[str]] = {}
    own: dict[str, set[tuple[str, str]]] = {}       # task name -> {(file, function)}
    for t in tasks:
        if t.get("function"):
            by_function.setdefault(t["function"], set()).add(t["name"])
            own.setdefault(t["name"], set()).add((t["file"], t["function"]))
    started: dict[str, set[str]] = {t["name"]: set() for t in tasks}
    routes: dict[str, set[str]] = {t["name"]: set() for t in tasks}

    for rel, f in all_facts:
        file = rel.as_posix()
        handlers: dict[str, list[str]] = {}
        for r in f.get("routes", []):
            handlers.setdefault(r["function"], []).append(
                f"{'/'.join(r.get('methods') or ['GET'])} {r.get('path', '')}")
        for _line, caller, target, how in f.get("task_sends", []):
            if how == "schedule":
                if target in started:
                    started[target].add("schedule")
                continue
            if how == "call":
                names = by_function.get(target, set())
                pinned = len(names) == 1
            elif how == "prefix":
                names, pinned = {n for n in started if n.startswith(target)}, True
            elif how == "arg":
                # Only a string that is a task's own name, handed to a helper that starts it.
                names, pinned = ({target} if target in started else set()), True
            else:
                names, pinned = ({target} if target in started else set()), True
            for name in names:
                if (file, caller) in own.get(name, ()):
                    continue
                if pinned and caller in handlers:
                    started[name].add("route")
                    routes[name].update(handlers[caller])
                else:
                    started[name].add("code")

    for t in tasks:
        t["started_by"] = sorted(started[t["name"]])
        t["start_routes"] = sorted(routes[t["name"]])


def _celery_task_modules(root: Path, extra_excludes: frozenset[str], corpus=None) -> set[str]:
    """Modules that define a Celery task (decorated def OR a `name="..."` registration).

    A module that registers a task is reachable: Celery beat / the broker invoke
    it by task-name string, never via Python import from another of our modules.
    """
    return {t["module"] for t in celery_tasks(root, extra_excludes, corpus)}


# ── Flask blueprint auto-registration ────────────────────────────────────────

def _blueprint_modules(root: Path, extra_excludes: frozenset[str], corpus=None) -> set[str]:
    """Modules defining a Flask Blueprint, plus auto-discovered backend/api/*_api.py.

    Blueprints are wired by the app factory at boot (auto_register_blueprints
    walks backend/api and imports each *_api.py); nothing in the static import
    graph points at them, so they look dormant. They are not.
    """
    reached: set[str] = set()
    for rel, f in _python_facts(root, extra_excludes, corpus):
        rel_str = rel.as_posix()
        if "backend/api/" in rel_str and rel.name.endswith("_api.py"):
            reached.add(_module_name(rel))
        elif f.get("blueprint"):
            reached.add(_module_name(rel))
    return reached


# ── plugin.json route / endpoint declarations ────────────────────────────────

def _plugin_declared_modules(root: Path) -> set[str]:
    """Backend modules a plugin.json points at via a `*module*` / `*backend*` key.

    plugin.json files mostly declare HTTP `endpoints` (sidecar paths, not our
    Python modules). But some carry a backend module/handler reference; when they
    do, follow it so a plugin-only-reached handler isn't called dormant.
    """
    reached: set[str] = set()
    # No folder is skipped by name here: a plugin.json counts wherever it sits.
    for pj in source_files(root, pattern="plugin.json", exclude_dirs=frozenset()):
        try:
            data = json.loads(pj.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for key, val in data.items():
            kl = str(key).lower()
            if not any(tok in kl for tok in ("module", "backend", "handler", "entry")):
                continue
            if isinstance(val, str) and "." in val and "/" not in val:
                reached.add(val.rsplit(":", 1)[0])
    return reached


# ── MCP / LLM tool tables ─────────────────────────────────────────────────────

def _tool_modules(root: Path, extra_excludes: frozenset[str], corpus=None) -> set[str]:
    """Modules under backend/tools/ that define a tool class (a class with a
    class-level `name = "..."`). Tools are dispatched by string name through the
    registry (chat engine + MCP tools_adapter), not imported by callers.
    """
    tools_root = root / "backend" / "tools"
    if not tools_root.is_dir():
        return set()
    return {_module_name(rel) for rel, f in _python_facts(root, extra_excludes, corpus, under=tools_root)
            if f.get("tool_classes")}


def analyze(root: Path, extra_excludes: frozenset[str] = frozenset(), corpus=None) -> dict[str, Any]:
    """Compute the set of modules reached only via dynamic dispatch. Never raises.

    Returns {"graph": {"dynamic_modules": [...], "by_source": {...},
                       "celery_tasks": [...]},
             "findings": [], "stats": {...}}.
    """
    root = Path(root).resolve()
    stats: dict[str, Any] = {"applicable": True}
    by_source: dict[str, list[str]] = {}
    dynamic: set[str] = set()
    tasks: list[dict] = []
    try:
        tasks = celery_tasks(root, extra_excludes, corpus)
    except Exception as exc:  # never raises out of analyze()
        stats["celery_task_error"] = repr(exc)

    for label, fn in (
        ("celery_task", lambda: {t["module"] for t in tasks}),
        ("blueprint", lambda: _blueprint_modules(root, extra_excludes, corpus)),
        ("plugin_json", lambda: _plugin_declared_modules(root)),
        ("tool", lambda: _tool_modules(root, extra_excludes, corpus)),
    ):
        try:
            found = fn()
        except Exception as exc:  # never raises out of analyze()
            found = set()
            stats[f"{label}_error"] = repr(exc)
        by_source[label] = sorted(found)
        dynamic |= found

    stats["dynamic_module_count"] = len(dynamic)
    stats["by_source_counts"] = {k: len(v) for k, v in by_source.items()}

    stats["celery_tasks"] = len(tasks)

    return {
        "graph": {
            "dynamic_modules": sorted(dynamic),
            "by_source": by_source,
            "celery_tasks": tasks,
        },
        # This analyzer never emits findings — its purpose is to SUPPRESS
        # false-positive dormant findings, not add new ones.
        "findings": [],
        "stats": stats,
    }


# ── Runtime: where each task runs, and how it shares the GPU ─────────────────
#
# Read from the files that decide it, never from a running system: the routes
# in celery_app.py, the workers start_celery.sh starts, the on-demand workers
# research_worker.py declares, and the task lists in gpu_check.py. A tree
# without them (any repository but Guaardvark) gets an empty runtime.

CELERY_APP = "backend/celery_app.py"
WORKER_SCRIPT = "start_celery.sh"
ON_DEMAND_WORKERS = "backend/services/research_worker.py"
GPU_CHECK = "backend/utils/gpu_check.py"
_GPU_POLICY = "backend/services/gpu_resource_policy.py"
# Reaching one of these takes the card through the shared front door (its
# callers pass cross_process=True, so other processes wait for the lease).
GPU_CLAIMS = frozenset({(_GPU_POLICY, "gpu_session"), (_GPU_POLICY, "gpu_session_when_free")})
# Reaching one of these asks whether a render or training job holds the card.
GPU_CHECKS = frozenset({
    (GPU_CHECK, "gpu_reserved_reason"), (GPU_CHECK, "wait_for_gpu_turn"), (GPU_CHECK, "gpu_busy"),
    ("backend/services/render_time_chat.py", "for_turn"),
})
_MODEL_URL = re.compile(r"/api/(chat|generate)$")
_MODEL_METHODS = frozenset({"chat", "generate", "Client", "AsyncClient", "Ollama"})
_MODEL_CLASSES = frozenset({"chat", "generate", "Client", "AsyncClient", "Ollama"})
_MAX_NODES = 4000
_MAX_DEPTH = 14


class _Consts:
    """Module-level values of the few files the runtime is read from,
    following imports between them."""

    def __init__(self, root: Path, corpus):
        self.root, self.corpus = root, corpus
        self._assigned: dict[str, dict[str, ast.expr]] = {}
        self._trees: dict[str, Any] = {}

    def tree(self, rel: str):
        if rel not in self._trees:
            try:
                self._trees[rel] = ast.parse((self.root / rel).read_text(encoding="utf-8"))
            except (OSError, SyntaxError, ValueError):
                self._trees[rel] = None
        return self._trees[rel]

    def assigned(self, rel: str) -> dict[str, ast.expr]:
        if rel not in self._assigned:
            out: dict[str, ast.expr] = {}
            tree = self.tree(rel)
            for node in (tree.body if tree else []):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    out[node.targets[0].id] = node.value
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
                    out[node.target.id] = node.value
            self._assigned[rel] = out
        return self._assigned[rel]

    def _named(self, rel: str, name: str, depth: int):
        """(file, expression) a module-level name stands for, through imports."""
        if depth > 6:
            return None
        if name in self.assigned(rel):
            return rel, self.assigned(rel)[name]
        bound = self.corpus.bindings(rel).get(name)
        if bound and bound[1]:
            return self._named(bound[0], bound[1], depth + 1)
        return None

    def value(self, rel: str, node, depth: int = 0):
        """The constant ``node`` evaluates to (str, bool, int, list, set), or None."""
        if depth > 8 or node is None:
            return None
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            hit = self._named(rel, node.id, depth)
            return self.value(hit[0], hit[1], depth + 1) if hit else None
        if isinstance(node, ast.Attribute):
            call = self.call(rel, node.value, depth)
            if call:
                kw = {k.arg: k.value for k in call[1].keywords if k.arg}
                return self.value(call[0], kw.get(node.attr), depth + 1)
            return None
        if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
            return [self.value(rel, e, depth + 1) for e in node.elts]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("frozenset", "set", "tuple", "list") and len(node.args) == 1:
            return self.value(rel, node.args[0], depth + 1)
        return None

    def call(self, rel: str, node, depth: int = 0):
        """(file, ast.Call) a name assigned from a call stands for."""
        if isinstance(node, ast.Call):
            return rel, node
        if isinstance(node, ast.Name):
            hit = self._named(rel, node.id, depth)
            if hit and isinstance(hit[1], (ast.Call, ast.Name)):
                return self.call(hit[0], hit[1], depth + 1)
        return None


def _celery_routes(consts: _Consts) -> tuple[list[tuple[str, str]], str]:
    """([(task name or glob, queue)], default queue) from celery_app.py."""
    tree = consts.tree(CELERY_APP)
    routes: list[tuple[str, str]] = []
    default = "celery"
    for node in ast.walk(tree) if tree else ():
        if not isinstance(node, ast.keyword):
            continue
        if node.arg == "task_default_queue":
            v = consts.value(CELERY_APP, node.value)
            if isinstance(v, str):
                default = v
        elif node.arg == "task_routes" and isinstance(node.value, ast.Dict):
            for k, v in zip(node.value.keys, node.value.values):
                name = consts.value(CELERY_APP, k)
                if not isinstance(name, str) or not isinstance(v, ast.Dict):
                    continue
                opts = {consts.value(CELERY_APP, kk): vv for kk, vv in zip(v.keys, v.values)}
                queue = consts.value(CELERY_APP, opts.get("queue"))
                if isinstance(queue, str):
                    routes.append((name, queue))
    return routes, default


def queue_of(name: str, routes: list[tuple[str, str]], default: str) -> str:
    """The queue Celery sends ``name`` to: an exact route first, then the
    first glob that matches, then the default queue."""
    for pattern, queue in routes:
        if pattern == name:
            return queue
    for pattern, queue in routes:
        if "*" in pattern and fnmatch.fnmatchcase(name, pattern):
            return queue
    return default


def _processes(consts: _Consts) -> list[dict]:
    """The processes that run Guaardvark's code, with the queues each consumes."""
    out: list[dict] = []
    if (consts.root / "backend" / "app.py").is_file():
        out.append({"name": "backend", "kind": "web", "queues": [], "on_demand": False,
                    "started_by": "start.sh", "note": "Flask app: every HTTP route and Socket.IO handler"})
    try:
        script = (consts.root / WORKER_SCRIPT).read_text(encoding="utf-8")
    except OSError:
        script = ""
    for m in re.finditer(r'^start_worker\s+"([^"]+)"\s+"([^"]+)"', script, re.M):
        out.append({"name": m.group(1), "kind": "celery worker", "queues": m.group(2).split(","),
                    "on_demand": False, "started_by": WORKER_SCRIPT})
    if re.search(r"^start_beat\b", script, re.M):
        out.append({"name": "beat", "kind": "celery beat", "queues": [], "on_demand": False,
                    "started_by": WORKER_SCRIPT, "note": "sends the scheduled tasks"})
    for _name, expr in consts.assigned(ON_DEMAND_WORKERS).items():
        if not (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "WorkerSpec"):
            continue
        kw = {k.arg: k.value for k in expr.keywords if k.arg}
        queue = consts.value(ON_DEMAND_WORKERS, kw.get("queue"))
        if not isinstance(queue, str):
            continue
        out.append({"name": queue, "kind": "celery worker", "queues": [queue], "on_demand": True,
                    "started_by": ON_DEMAND_WORKERS,
                    "hides_gpu": bool(consts.value(ON_DEMAND_WORKERS, kw.get("hide_gpu"))),
                    "nice": consts.value(ON_DEMAND_WORKERS, kw.get("nice_increment")),
                    "falls_back_to": consts.value(ON_DEMAND_WORKERS, kw.get("fallback_queue"))})
    return out


def _gpu_turn_lists(consts: _Consts) -> dict[str, str]:
    """{task name: "skip" | "wait"} from the task base's lists in gpu_check.py."""
    out: dict[str, str] = {}
    for var, mode in (("TASKS_THAT_SKIP_A_TURN", "skip"), ("TASKS_THAT_WAIT_THEIR_TURN", "wait")):
        expr = consts.assigned(GPU_CHECK).get(var)
        for name in consts.value(GPU_CHECK, expr) or []:
            if isinstance(name, str):
                out[name] = mode
    return out


class _Reach:
    """What a task's code reaches through calls the index can resolve (import-
    bound names, ``self.x``, ``module.f``, ``Class.method``) and functions it
    names as values (``llm=_default_llm``). Calls on values of unknown type are
    not followed, so a miss is possible and a hit is real. Constructing a class
    reaches its ``__init__``; helper functions nested in a task factory are
    followed by their own lines."""

    _UNLOAD = re.compile(r"unload|evict|free|release|stop|warm|ping|probe", re.I)

    def __init__(self, corpus, view, consts: "_Consts"):
        self.corpus, self.view, self.consts = corpus, view, consts
        self.calls: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        for rel, calls in view.idx.get("calls", {}).items():
            for line, caller, callee in calls:
                self.calls[(rel, caller)].append((line, callee))
        self._model_names: dict[str, set[str]] = {}
        self._model_urls: dict[tuple[str, str], int] = {}
        for rel in corpus.python_files():
            for line, caller, text in corpus.facts[rel].get("urls", []):
                m = _MODEL_URL.search(text.split("?")[0])
                if not m:
                    continue
                if m.group(1) == "generate" and self._UNLOAD.search(caller.rsplit(".", 1)[-1]):
                    continue        # {"keep_alive": 0} unloads a model, it does not use one
                self._model_urls.setdefault((rel, caller), line)
        self._nested: dict[str, list[tuple[str, int, int]]] = {}
        # Functions that are Celery tasks: naming one (task.delay, apply_async)
        # queues it as its own task, which is mapped on its own.
        self.task_functions: set[tuple[str, str]] = set()
        self.task_names: set[str] = set()
        self.task_by_function: dict[str, set[str]] = defaultdict(set)
        self.sends: dict[tuple[str, str], list[tuple[int, str, str]]] = defaultdict(list)
        for rel in corpus.python_files():
            for line, caller, target, how in corpus.facts[rel].get("task_sends", []):
                if how != "schedule":
                    self.sends[(rel, caller)].append((line, target, how))

    def set_tasks(self, tasks: list[dict], bodies: dict) -> None:
        self.task_names = {t["name"] for t in tasks}
        for t in tasks:
            if t.get("function"):
                self.task_by_function[t["function"]].add(t["name"])
        self.task_functions = {(b[0], b[1]) for spans in bodies.values() for b in spans if b[3] >= 10 ** 9}

    def _started(self, rel: str, qual: str, lo: int, hi: int, full: bool) -> set[str]:
        """Task names this definition starts: send_task("x"), fn.delay(),
        and, in a whole definition, a task name it passes on as a string."""
        out: set[str] = set()
        for line, target, how in self.sends.get((rel, qual), ()):
            if not lo <= line <= hi:
                continue
            if how in ("name", "arg") and target in self.task_names:
                out.add(target)
            elif how == "prefix":
                out.update(n for n in self.task_names if n.startswith(target))
            elif how == "call" and len(self.task_by_function.get(target, ())) == 1:
                out.update(self.task_by_function[target])
        if full:
            scope = (self.corpus.facts.get(rel, {}).get("scopes") or {}).get(qual) or {}
            out.update(n for n in scope.get("strings") or () if n in self.task_names)
        return out

    def nested(self, rel: str) -> list[tuple[str, int, int]]:
        """(name, first line, last line) of functions defined inside functions."""
        if rel not in self._nested:
            out: list[tuple[str, int, int]] = []
            tree = self.consts.tree(rel)

            def visit(node, inside: bool) -> None:
                for child in ast.iter_child_nodes(node):
                    is_fn = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    if is_fn and inside:
                        out.append((child.name, child.lineno, child.end_lineno or child.lineno))
                    visit(child, inside or is_fn)

            if tree is not None:
                visit(tree, False)
            self._nested[rel] = out
        return self._nested[rel]

    def _ollama_names(self, rel: str) -> set[str]:
        """Names ``rel`` binds to the ollama client or a llama_index Ollama class."""
        if rel not in self._model_names:
            names: set[str] = set()
            for imp in self.corpus.facts.get(rel, {}).get("imports", []):
                module = imp.get("module") or ""
                if module != "ollama" and not module.startswith("ollama.") and "llms.ollama" not in module:
                    continue
                if imp.get("names") is None:
                    names.add(imp.get("alias") or module.split(".", 1)[0])
                else:
                    names.update(asname or name for name, asname in imp["names"])
            self._model_names[rel] = names
        return self._model_names[rel]

    def model_call(self, rel: str, qual: str, calls, whole: bool) -> int | None:
        """Line of an Ollama model call made directly in this definition."""
        names = self._ollama_names(rel)
        for line, callee in calls:
            parts = callee.split(".")
            if parts[0] not in names:
                continue
            # ollama.chat / client.generate run a model; ollama.list / ps / show do not.
            if parts[-1] in _MODEL_METHODS or (len(parts) == 1 and parts[0] in _MODEL_CLASSES):
                return line
        return self._model_urls.get((rel, qual)) if whole else None

    def _class_of(self, rel: str, qual: str, name: str) -> tuple[str, str] | None:
        """(file, class) when ``name`` called in ``rel`` constructs a class."""
        t_rel, t_q = self.view.resolve_call(rel, qual, name)
        if t_rel and t_q:
            d = self.view.defs_in(t_rel).get(t_q)
            if d is not None and d[1] == "class":
                return t_rel, t_q
        return None

    def _targets(self, rel: str, qual: str, name: str) -> list[tuple[str, str]]:
        t_rel, t_q = self.view.resolve_call(rel, qual, name)
        if not t_rel or not t_q:
            return []
        d = self.view.defs_in(t_rel).get(t_q)
        if d is None:
            return []
        if d[1] == "class":
            init = f"{t_q}.__init__"
            return [(t_rel, init)] if init in self.view.defs_in(t_rel) else []
        return [(t_rel, t_q)]

    def _methods_called_on_built(self, rel: str, qual: str, calls) -> list[tuple[str, str]]:
        """``x.m()`` in a definition that also constructs a class having ``m``:
        the object it built (``loop = Loop(); loop.run()``)."""
        built = [c for c in (self._class_of(rel, qual, callee) for _l, callee in calls) if c]
        if not built:
            return []
        out = []
        for _line, callee in calls:
            parts = callee.split(".")
            if len(parts) != 2 or parts[0] in ("self", "cls", "?"):
                continue
            for c_rel, c_q in built:
                q = f"{c_q}.{parts[1]}"
                if q in self.view.defs_in(c_rel):
                    out.append((c_rel, q))
        return out

    def walk(self, starts: list[tuple[str, str, int, int]]) -> dict[str, Any]:
        """starts: (file, qualname, first line, last line) of the code to follow.
        Returns {"claims": chain, "checks": chain, "model": chain, "starts":
        [task names]}: each chain the path of definitions to the first hit, or
        None, and every Celery task the code starts."""
        whole = 10 ** 9
        found: dict[str, Any] = {"claims": None, "checks": None, "model": None}
        started: set[str] = set()
        parent: dict[tuple, tuple | None] = {}
        queue: list[tuple[tuple, int]] = []
        for rel, qual, lo, hi in starts:
            node = (rel, qual, lo, hi)
            parent.setdefault(node, None)
            queue.append((node, 0))

        def chain(node, extra=None):
            out = [extra] if extra else []
            while node is not None:
                out.append(f"{node[0]}:{node[1]}")
                node = parent.get(node)
            return list(reversed(out))

        i = 0
        while i < len(queue) and len(parent) < _MAX_NODES:
            node, depth = queue[i]
            i += 1
            rel, qual, lo, hi = node
            full = hi >= whole
            if (rel, qual) in GPU_CLAIMS and found["claims"] is None:
                found["claims"] = chain(node)
            if (rel, qual) in GPU_CHECKS and found["checks"] is None:
                found["checks"] = chain(node)
            calls = [(line, callee) for line, callee in self.calls.get((rel, qual), ()) if lo <= line <= hi]
            if found["model"] is None:
                line = self.model_call(rel, qual, calls, full)
                if line is not None:
                    found["model"] = chain(node, f"{rel}:{line}")
            started |= self._started(rel, qual, lo, hi, full)
            if depth >= _MAX_DEPTH:
                continue
            nxt: list[tuple] = []
            names = [callee for _line, callee in calls]
            if full:
                scope = (self.corpus.facts.get(rel, {}).get("scopes") or {}).get(qual) or {}
                names += sorted(scope.get("names") or ())
            for name in names:
                hits = [h for h in self._targets(rel, qual, name) if h not in self.task_functions]
                if hits:
                    nxt.extend((t_rel, t_q, 0, whole) for t_rel, t_q in hits)
                elif not full and "." not in name:
                    # A helper defined inside the same factory function.
                    nxt.extend((rel, qual, a, b) for n, a, b in self.nested(rel)
                               if n == name and not (a <= lo <= b))
            nxt.extend((t_rel, t_q, 0, whole) for t_rel, t_q in self._methods_called_on_built(rel, qual, calls))
            for t in nxt:
                if t not in parent:
                    parent[t] = node
                    queue.append((t, depth + 1))
        found["starts"] = sorted(started)
        return found


def _task_bodies(view, reach: "_Reach", tasks: list[dict]) -> dict[str, list[tuple[str, str, int, int]]]:
    """Where each task's own code is: its function, or, for a task defined
    inside a factory function (``create_x_tasks``), that inner function's
    lines within the factory."""
    out: dict[str, list[tuple[str, str, int, int]]] = {}
    for t in tasks:
        rel, fn, line = t["file"], t.get("function"), t.get("line") or 0
        defs = view.defs_in(rel)
        if fn in defs and defs[fn][1] in ("function", "method"):
            out[t["name"]] = [(rel, fn, 0, 10 ** 9)]
            continue
        # Registered by name: celery_app.task(imported_function, name="x").
        hits = reach._targets(rel, "", fn) if fn else []
        if hits:
            out[t["name"]] = [(h[0], h[1], 0, 10 ** 9) for h in hits]
            continue
        owner = None
        for q, d in defs.items():
            if d[1] in ("function", "method") and d[2] <= line <= (d[3] or d[2]):
                if owner is None or d[2] >= defs[owner][2]:
                    owner = q
        if owner is None:
            out[t["name"]] = []
            continue
        spans = [(a, b) for n, a, b in reach.nested(rel) if n == fn and a >= line - 3]
        lo, hi = min(spans) if spans else (line, line)
        out[t["name"]] = [(rel, owner, lo, hi)]
    return out


def runtime(root: Path, corpus, smap, index: dict) -> dict[str, Any]:
    """Add queue, process and GPU facts to each of ``smap.celery_tasks`` and
    return {"graph": {processes, default_queue, routes}, "findings", "stats"}.
    Never raises."""
    from .core import Finding, FindingKind, Severity
    from .query import View

    stats: dict[str, Any] = {}
    findings: list = []
    consts = _Consts(Path(root), corpus)
    try:
        routes, default = _celery_routes(consts)
        processes = _processes(consts)
        turns = _gpu_turn_lists(consts)
    except Exception as exc:  # never raises out of runtime()
        return {"graph": {}, "findings": [], "stats": {"error": repr(exc)}}
    if not routes and not processes:
        return {"graph": {}, "findings": [], "stats": {"applicable": False}}
    consumer: dict[str, str] = {}
    for p in processes:
        for q in p["queues"]:
            consumer.setdefault(q, p["name"])
    view = View(Path(root), {"node_meta": smap.node_meta}, index)
    reach = _Reach(corpus, view, consts)
    bodies = _task_bodies(view, reach, smap.celery_tasks)
    reach.set_tasks(smap.celery_tasks, bodies)
    per_process: dict[str, int] = defaultdict(int)
    for t in smap.celery_tasks:
        q = queue_of(t["name"], routes, default)
        t["queue"] = q
        t["process"] = consumer.get(q)
        t["gpu_turn"] = turns.get(t["name"])
        try:
            hit = reach.walk(bodies.get(t["name"], []))
        except Exception as exc:  # one task's walk failing leaves the others
            hit = {"claims": None, "checks": None, "model": None, "starts": []}
            stats.setdefault("walk_errors", []).append(f"{t['name']}: {exc!r}")
        t["gpu_claim"], t["gpu_check"], t["model_call"] = hit["claims"], hit["checks"], hit["model"]
        t["starts"] = [n for n in hit["starts"] if n != t["name"]]
        per_process[t["process"] or "none"] += 1
        if t["process"] is None:
            findings.append(Finding(
                kind=FindingKind.UNCONSUMED_QUEUE, severity=Severity.HIGH,
                summary=f"Celery task {t['name']} is routed to the '{q}' queue, which no worker consumes: "
                        "it would wait there forever",
                paths=[t["file"]], evidence={"key": t["name"], "queue": q}))
        elif t["model_call"] and not (t["gpu_turn"] or t["gpu_check"] or t["gpu_claim"]):
            findings.append(Finding(
                kind=FindingKind.UNGUARDED_MODEL_CALL, severity=Severity.LOW,
                summary=f"Celery task {t['name']} ({t['process']} worker) can call an Ollama model without "
                        "checking for a render or training job on the GPU",
                paths=[t["file"]],
                evidence={"key": t["name"], "process": t["process"], "via": t["model_call"]}))
    # What each route reaches: the tasks it starts and its own GPU work, run
    # in the backend process. Kept only for routes that start or touch something.
    flows: dict[str, dict] = {}
    for r in (smap.reachability or {}).get("routes", []):
        if not r.get("file", "").endswith(".py") or r.get("function") not in view.defs_in(r["file"]):
            continue
        try:
            hit = reach.walk([(r["file"], r["function"], 0, 10 ** 9)])
        except Exception as exc:  # one route failing leaves the others
            stats.setdefault("walk_errors", []).append(f"{r.get('path')}: {exc!r}")
            continue
        if hit["starts"] or hit["claims"] or hit["model"]:
            for method in r.get("methods") or ["GET"]:
                flows[f"{method} {r['path']}"] = {
                    "file": r["file"], "line": r.get("line"), "function": r["function"],
                    "starts": hit["starts"], "gpu_claim": hit["claims"], "gpu_check": hit["checks"],
                    "model_call": hit["model"]}
    stats["route_flows"] = len(flows)
    stats.update({"tasks": len(smap.celery_tasks), "per_process": dict(per_process),
                  "model_calling": sum(1 for t in smap.celery_tasks if t.get("model_call")),
                  "unguarded": sum(1 for f in findings if f.kind == FindingKind.UNGUARDED_MODEL_CALL)})
    return {"graph": {"processes": processes, "default_queue": default,
                      "routes": [list(r) for r in routes], "route_flows": flows},
            "findings": findings, "stats": stats}
