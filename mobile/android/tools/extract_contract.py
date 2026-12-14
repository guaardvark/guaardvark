#!/usr/bin/env python3
"""Write mobile/android/API_CONTRACT.md from the repository's own code.

The contract lists every REST route the Flask backend registers (method, full
path, file:function, and how backend/utils/auth_guard.py treats it), every
Socket.IO event the backend handles or emits (file:line, payload keys), and,
for each frontend page and component, the routes and events it reaches.

Run from anywhere with Python 3.12 or newer (the backend's own minimum; some
backend modules use 3.12 syntax):

    python3 mobile/android/tools/extract_contract.py            # write the file
    python3 mobile/android/tools/extract_contract.py --check    # exit 1 if stale

Standard library only. Frontend parsing reuses the System Mapper
(backend/services/system_mapper: facts.py, corpus.py, reachability.py), which
is itself standard library only; it is loaded without running backend/__init__
(that imports Flask). The output carries no timestamp, so two runs on the same
tree give the same file and a diff after a backend change shows only what
changed.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
import types
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "mobile" / "android" / "API_CONTRACT.md"
SELF = "mobile/android/tools/extract_contract.py"

if sys.version_info < (3, 12):
    sys.exit("extract_contract.py needs Python 3.12 or newer (backend modules use 3.12 syntax).")


def _load_mapper():
    """Import the System Mapper without executing backend/__init__.py."""
    for name, sub in (("backend", "backend"), ("backend.utils", "backend/utils")):
        if name not in sys.modules:
            pkg = types.ModuleType(name)
            pkg.__path__ = [str(ROOT / sub)]
            sys.modules[name] = pkg
    sys.path.insert(0, str(ROOT))
    from backend.services.system_mapper import corpus as corpus_mod  # noqa: E402
    from backend.services.system_mapper import facts as facts_mod  # noqa: E402
    from backend.services.system_mapper import reachability as reach_mod  # noqa: E402
    return corpus_mod, facts_mod, reach_mod


corpus_mod, facts_mod, reach_mod = _load_mapper()
# The shapes this script reads (api_calls, defs, calls, consts, bindings).
KNOWN_FACTS_VERSION = 9


# ── auth_guard: the lists, read from the source ─────────────────────────────

AUTH_GUARD = ROOT / "backend" / "utils" / "auth_guard.py"
# Every tuple constant the classification below reads. A new list in
# auth_guard.py that is not here is reported, because the rules below would
# not apply it.
AUTH_LISTS = (
    "PROTECTED_PREFIXES", "FLEET_PREFIXES", "FLEET_PATHS", "FLEET_MUTATION_PREFIXES",
    "FLEET_MUTATION_SUFFIXES", "FLEET_DELETE_ITEM_PREFIXES", "MASTER_SIGNED_PATHS",
    "TOOL_ENDPOINT_PREFIXES", "TOOL_ENDPOINT_PATHS", "RUNS_CODE_PATHS",
    "RUNS_CODE_MUTATION_PREFIXES", "PROTECTED_FILE_PREFIXES", "PROTECTED_DELETE_PREFIXES",
    "PROTECTED_DELETE_ITEM_PREFIXES", "SAFE_EXEMPT_PREFIXES", "MUTATION_PROTECTED_PREFIXES",
    "MUTATION_PROTECTED_SUFFIXES",
)


def read_auth_lists() -> tuple[dict, list[str], str]:
    tree = ast.parse(AUTH_GUARD.read_text(encoding="utf-8"))
    lists: dict[str, tuple] = {}
    consts: dict[str, str] = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        if isinstance(node.value, ast.Tuple):
            try:
                lists[name] = ast.literal_eval(node.value)
            except ValueError:
                pass
        elif isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            consts[name] = node.value.value
    unknown = sorted(n for n in lists if n not in AUTH_LISTS)
    missing = [n for n in AUTH_LISTS if n not in lists]
    if missing:
        sys.exit(f"auth_guard.py no longer defines {missing}; update {SELF}.")
    return lists, unknown, consts.get("SCREENSHOT_PREFIX", "/api/tools/screenshots/")


AUTH, AUTH_UNKNOWN, SCREENSHOT_PREFIX = read_auth_lists()
READS = ("GET", "HEAD", "OPTIONS")


def _sample(path: str) -> str:
    """A concrete path for a route template: each <converter:name> becomes one segment."""
    return re.sub(r"<[^>]+>", "x", path)


def classify(method: str, template: str) -> str:
    """How auth_guard.check_endpoint_auth treats one method on one route.

    Mirrors _is_protected, request_runs_code and request_controls_fleet in
    backend/utils/auth_guard.py, applied to the route template.
    """
    path = _sample(template)
    a = AUTH
    if path.startswith(SCREENSHOT_PREFIX):
        return "screenshot-link"
    if path.startswith(a["SAFE_EXEMPT_PREFIXES"]):
        return "open"
    if path in a["RUNS_CODE_PATHS"] or (
            method not in READS and path.startswith(a["RUNS_CODE_MUTATION_PREFIXES"])):
        return "runs-code"
    fleet = path.startswith(a["FLEET_PREFIXES"]) or (path.rstrip("/") or "/") in a["FLEET_PATHS"]
    if not fleet and method not in READS:
        fleet = path.startswith(a["FLEET_MUTATION_PREFIXES"]) or any(
            path.startswith(p) and path.rstrip("/").endswith(s) for p, s in a["FLEET_MUTATION_SUFFIXES"])
        if not fleet and method == "DELETE":
            fleet = any(path.startswith(p) and "/" not in path[len(p):].strip("/")
                        for p in a["FLEET_DELETE_ITEM_PREFIXES"])
    if fleet:
        return "fleet" + (" (master-signed)" if path.rstrip("/") in a["MASTER_SIGNED_PATHS"] else "")
    if path.startswith(a["PROTECTED_PREFIXES"]):
        return "protected"
    if path in a["TOOL_ENDPOINT_PATHS"] or path.startswith(a["TOOL_ENDPOINT_PREFIXES"]):
        return "tool-endpoint"
    if path.startswith(a["PROTECTED_FILE_PREFIXES"]):
        return "protected"
    if path.startswith("/api/files/") and method not in READS:
        return "mutation-protected"
    if method not in READS:
        if path.startswith(a["MUTATION_PROTECTED_PREFIXES"]) or any(
                path.startswith(p) and path.rstrip("/").endswith(s)
                for p, s in a["MUTATION_PROTECTED_SUFFIXES"]):
            return "mutation-protected"
    if method == "DELETE":
        if path.startswith(a["PROTECTED_DELETE_PREFIXES"]) or any(
                path.startswith(p) and "/" not in path[len(p):].strip("/")
                for p in a["PROTECTED_DELETE_ITEM_PREFIXES"]):
            return "delete-protected"
    return "open"


# ── Backend: blueprints and routes ──────────────────────────────────────────

# backend/utils/blueprint_discovery.py: core directories skip any module whose
# name contains one of these (substring rule), and names starting with _ or .
DISCOVERY_DIRS = ("backend/api", "backend/routes")
DISCOVERY_EXCLUDED = ("__init__", "__pycache__", "tests", "conftest", "setup", "config")
ROUTE_DECORATORS = {"route", "get", "post", "put", "delete", "patch"}


def _str(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _discovered(rel: str) -> bool:
    if not rel.startswith(tuple(d + "/" for d in DISCOVERY_DIRS)):
        return False
    parts = rel.split("/")
    stem = parts[-1][:-3]
    if stem.startswith(("_", ".")) or any(x in stem.lower() for x in DISCOVERY_EXCLUDED):
        return False
    return not any(p.startswith("_") or p in DISCOVERY_EXCLUDED for p in parts[2:-1])


def _explicitly_registered() -> set[str]:
    """Module names app.py and backend/api/__init__.py import a blueprint from."""
    names = set()
    for rel in ("backend/app.py", "backend/api/__init__.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        names |= set(re.findall(r"from\s+(?:backend\.api|\.)\.?(\w+)\s+import\s+\w+_bp", text))
        names |= set(re.findall(r'"backend\.api\.(\w+)\.\w+_bp"', text))
    return names


def _flask_join(prefix: str, rule: str) -> str:
    """The rule Flask registers for ``rule`` under ``url_prefix`` (flask.sansio.blueprints)."""
    if prefix and rule:
        return "/".join((prefix.rstrip("/"), rule.lstrip("/")))
    return prefix or rule


def backend_routes() -> tuple[list[dict], list[str]]:
    routes: list[dict] = []
    notes: list[str] = []
    explicit = _explicitly_registered()
    for path in sorted((ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if corpus_mod.is_test_path(rel) or "/_archive/" in rel:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if ".route(" not in text and ".get(" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            notes.append(f"`{rel}` does not parse ({exc.msg}, line {exc.lineno}); its routes are missing.")
            continue
        prefixes: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                f = node.value.func
                fname = f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)
                if fname == "Blueprint":
                    pre = ""
                    for kw in node.value.keywords:
                        if kw.arg == "url_prefix":
                            pre = _str(kw.value)
                            if pre is None:
                                pre = "{run-time prefix}"
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            prefixes[t.id] = pre
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in ROUTE_DECORATORS and isinstance(dec.func.value, ast.Name)):
                    continue
                var = dec.func.value.id
                if var != "app" and var not in prefixes:
                    continue
                arg = _str(dec.args[0]) if dec.args else None
                if arg is None:
                    arg = "{run-time path}"
                methods: list[str] = []
                if dec.func.attr != "route":
                    methods = [dec.func.attr.upper()]
                else:
                    for kw in dec.keywords:
                        if kw.arg == "methods":
                            if isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                                methods = [e.value for e in kw.value.elts if isinstance(e, ast.Constant)]
                            else:
                                methods = ["{run-time methods}"]
                prefix = "" if var == "app" else prefixes[var]
                full = _flask_join(prefix, arg)
                if rel == "backend/app.py":
                    registered = "app"
                elif _discovered(rel):
                    registered = "discovered"
                elif rel.startswith("backend/api/") and Path(rel).stem in explicit:
                    registered = "explicit"
                else:
                    registered = "NOT REGISTERED"
                routes.append({
                    "methods": sorted(set(m.upper() for m in methods)) or ["GET"],
                    "path": full, "file": rel, "function": node.name, "line": node.lineno,
                    "registered": registered,
                })
    return routes, notes


# ── Backend: Socket.IO ──────────────────────────────────────────────────────

def _dotted(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001
        return "?"


def _event_name(node, params: list[str], consts: dict[str, str]):
    """(name, param) for an event argument: name is a literal, a template
    with {param} for an f-string, or None; param names the parameter it came from."""
    s = _str(node)
    if s is not None:
        return s, None
    if isinstance(node, ast.Name):
        if node.id in consts:
            return consts[node.id], None
        if node.id in params:
            return None, node.id
        return None, None
    if isinstance(node, ast.JoinedStr):
        out, param = [], None
        for v in node.values:
            if isinstance(v, ast.Constant):
                out.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                inner = _dotted(v.value)
                if isinstance(v.value, ast.Name) and v.value.id in params:
                    param = v.value.id
                out.append("{" + inner + "}")
        return "".join(out), param
    return None, None


def _dict_keys(node, fn_node) -> list[str] | None:
    """Keys of a payload expression, or None when built at run time."""
    if isinstance(node, ast.Dict):
        keys = []
        for k, v in zip(node.keys, node.values):
            if k is None:
                keys.append("**" + _dotted(v))
            else:
                keys.append(_str(k) or "{" + _dotted(k) + "}")
        return keys
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
        return [kw.arg or "**" + _dotted(kw.value) for kw in node.keywords]
    if isinstance(node, ast.Name) and fn_node is not None:
        keys: list[str] = []
        found = False
        for sub in ast.walk(fn_node):
            if isinstance(sub, ast.Assign):
                for t in sub.targets:
                    if isinstance(t, ast.Name) and t.id == node.id:
                        got = _dict_keys(sub.value, None)
                        if got is not None:
                            found = True
                            keys += [k for k in got if k not in keys]
                    elif (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                          and t.value.id == node.id and _str(t.slice) is not None):
                        found = True
                        if _str(t.slice) not in keys:
                            keys.append(_str(t.slice))
        return keys if found else None
    return None


def _read_keys(fn: ast.FunctionDef, module: ast.Module | None = None, pos: int = 0,
               depth: int = 0) -> list[str]:
    """Keys a handler reads from its parameter at ``pos`` (data.get("k"),
    data["k"]), following the parameter into functions of the same module it
    is passed to."""
    args = fn.args.args
    if len(args) <= pos:
        return []
    names = {args[pos].arg}
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Assign) and any(isinstance(n, ast.Name) and n.id in names
                                               for n in ast.walk(sub.value)):
            for t in sub.targets:
                if isinstance(t, ast.Name) and isinstance(sub.value, (ast.BoolOp, ast.Name, ast.Call)):
                    if isinstance(sub.value, ast.Call) and not (
                            isinstance(sub.value.func, ast.Name) and sub.value.func.id == "dict"):
                        continue
                    names.add(t.id)
    keys: list[str] = []

    def root_ok(expr) -> bool:
        if isinstance(expr, ast.Name):
            return expr.id in names
        if isinstance(expr, ast.BoolOp):
            return any(root_ok(v) for v in expr.values)
        return False

    for sub in ast.walk(fn):
        k = None
        if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "get"
                and root_ok(sub.func.value) and sub.args):
            k = _str(sub.args[0])
        elif isinstance(sub, ast.Subscript) and root_ok(sub.value) and isinstance(sub.ctx, ast.Load):
            k = _str(sub.slice)
        if k and k not in keys:
            keys.append(k)
    if module is not None and depth < 3:
        local = {n.name: n for n in module.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in local:
                for i, a in enumerate(sub.args):
                    if isinstance(a, ast.Name) and a.id in names:
                        for k in _read_keys(local[sub.func.id], module, i, depth + 1):
                            if k not in keys:
                                keys.append(k)
    return keys


def _module_consts(tree) -> dict[str, str]:
    """Module-level NAME = "string" assignments."""
    return {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
            for t in n.targets if isinstance(t, ast.Name)
            and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}


def _socket_receiver(func) -> bool:
    if not isinstance(func, ast.Attribute) or func.attr != "emit":
        return False
    recv = _dotted(func.value).split(".")[-1].lower()
    return "socketio" in recv or recv.endswith("sio")


def backend_socket():
    """(handled, emitted, unresolved emits, {wrapper name: [definitions]})."""
    handled: list[dict] = []
    emits: list[dict] = []
    unresolved: list[dict] = []
    wrappers: dict[str, tuple[int, str, int | None, str]] = {}
    wrapper_rooms: dict[str, str] = {}
    wrapper_defs: dict[str, list[str]] = defaultdict(list)
    trees: dict[str, ast.AST] = {}
    for path in sorted((ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if corpus_mod.is_test_path(rel):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "emit" not in text and "socketio" not in text:
            continue
        try:
            trees[rel] = ast.parse(text)
        except SyntaxError:
            continue

    def parents(tree):
        par = {}
        for node in ast.walk(tree):
            for ch in ast.iter_child_nodes(node):
                par[ch] = node
        return par

    def enclosing(par, node):
        while node in par:
            node = par[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node
        return None

    infos = {}
    for rel, tree in trees.items():
        imports_emit = any(
            isinstance(n, ast.ImportFrom) and n.module == "flask_socketio"
            and any(a.name == "emit" and (a.asname in (None, "emit")) for a in n.names)
            for n in ast.walk(tree))
        consts = _module_consts(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("backend.") and not n.level:
                other = ROOT / (n.module.replace(".", "/") + ".py")
                if other.is_file():
                    oc = _module_consts(ast.parse(other.read_text(encoding="utf-8")))
                    for a in n.names:
                        if a.name in oc:
                            consts.setdefault(a.asname or a.name, oc[a.name])
        infos[rel] = (tree, parents(tree), imports_emit, consts)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                            and dec.func.attr == "on" and _dotted(dec.func.value).endswith("socketio")):
                        ev = _str(dec.args[0]) if dec.args else None
                        handled.append({"event": ev or "{run-time}", "file": rel, "line": dec.lineno,
                                        "function": node.name, "keys": _read_keys(node, tree)})

    def direct_emits(rel):
        tree, par, imports_emit, consts = infos[rel]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            f = node.func
            if _socket_receiver(f) or (imports_emit and isinstance(f, ast.Name) and f.id == "emit"):
                yield node, enclosing(par, node), "socketio.emit" if isinstance(f, ast.Attribute) else "flask_socketio.emit"

    # Wrappers: functions that emit an event named by one of their parameters.
    def find_wrappers():
        changed = False
        for rel in infos:
            tree, par, _imp, consts = infos[rel]
            candidates = list(direct_emits(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and node.args:
                    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
                    if name in wrappers:
                        candidates.append((node, enclosing(par, node), name))
            for call, fn, _via in candidates:
                if fn is None:
                    continue
                params = [a.arg for a in fn.args.args]
                if _via in wrappers:
                    ev_i, _t, pay_i, _r = wrappers[_via]
                    if ev_i >= len(call.args):
                        continue
                    ev_node = call.args[ev_i]
                else:
                    ev_node = call.args[0]
                ev, param = _event_name(ev_node, params, consts)
                if param is None or f"{rel}:{fn.lineno}" in wrapper_defs.get(fn.name, []):
                    continue
                idx = params.index(param)
                if params and params[0] in ("self", "cls"):
                    idx -= 1
                pay_node = call.args[1] if len(call.args) > 1 else None
                pay_idx = None
                if isinstance(pay_node, ast.Name) and pay_node.id in params:
                    pay_idx = params.index(pay_node.id) - (1 if params[0] in ("self", "cls") else 0)
                template = ev if ev is not None else "{" + param + "}"
                room = next((_dotted(k.value) for k in call.keywords if k.arg in ("room", "to")), "")
                if _via in wrappers:
                    room = room or wrapper_rooms.get(_via, "")
                wrappers[fn.name] = (idx, template, pay_idx, f"{rel}:{fn.lineno}")
                wrapper_rooms[fn.name] = room
                wrapper_defs[fn.name].append(f"{rel}:{fn.lineno}")
                changed = True
        return changed

    for _ in range(5):
        if not find_wrappers():
            break

    for rel in infos:
        tree, par, _imp, consts = infos[rel]
        for call, fn, via in direct_emits(rel):
            params = [a.arg for a in fn.args.args] if fn else []
            ev, param = _event_name(call.args[0], params, consts)
            room = next((_dotted(k.value) for k in call.keywords if k.arg in ("room", "to")), "")
            keys = _dict_keys(call.args[1], fn) if len(call.args) > 1 else []
            if fn is not None and fn.name in wrappers and param is not None:
                continue  # listed at each call of the wrapper
            rec = {"event": ev, "file": rel, "line": call.lineno, "via": via, "room": room, "keys": keys}
            if ev is None:
                rec["raw"] = _dotted(call.args[0])
                unresolved.append(rec)
            else:
                emits.append(rec)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if name not in wrappers:
                continue
            ev_i, template, pay_i, where = wrappers[name]
            fn = enclosing(par, node)
            if ev_i >= len(node.args):
                continue
            params = [a.arg for a in fn.args.args] if fn else []
            ev, _param = _event_name(node.args[ev_i], params, consts)
            if ev is None and fn is not None and fn.name in wrappers:
                continue  # a wrapper passing its own parameter on; listed at its callers
            keys = None
            if pay_i is not None and pay_i < len(node.args):
                keys = _dict_keys(node.args[pay_i], fn)
            via = f"{name}()"
            if ev is None:
                unresolved.append({"event": None, "raw": _dotted(node.args[ev_i]), "file": rel,
                                   "line": node.lineno, "via": via, "room": "", "keys": keys})
                continue
            full = template.replace("{" + _wrapper_param(template) + "}", ev) if "{" in template else ev
            emits.append({"event": full, "file": rel, "line": node.lineno, "via": via,
                          "room": wrapper_rooms.get(name, ""), "keys": keys})
    called = {e["via"][:-2] for e in emits if e["via"].endswith("()")}
    for name, (_i, template, _p, where) in wrappers.items():
        if name not in called and template.strip("{}") != _wrapper_param(template):
            f, line = where.rsplit(":", 1)
            emits.append({"event": template, "file": f, "line": int(line), "via": f"{name}() (no caller found)",
                          "room": wrapper_rooms.get(name, ""), "keys": None})
    return handled, emits, unresolved, dict(wrapper_defs)


def _wrapper_param(template: str) -> str:
    m = re.search(r"\{([^}]*)\}", template)
    return m.group(1) if m else ""


# ── Frontend ────────────────────────────────────────────────────────────────

FE = "frontend/src/"
_VERB = re.compile(r"""['"`](GET|POST|PUT|PATCH|DELETE|HEAD)['"`]""")
_VIA_VERB = re.compile(r"(?:^|\.)(get|post|put|patch|delete|del|head)$", re.I)


def call_method(text: str, offsets: list[int], line: int, via: str) -> str:
    """HTTP method of the call on ``line``: an axios/apiClient verb, a method
    literal inside the call's parentheses, GET for a bare fetch, else '?'."""
    m = _VIA_VERB.search(via)
    if m:
        v = m.group(1).upper()
        return "DELETE" if v == "DEL" else v
    start = offsets[line - 1] if line - 1 < len(offsets) else 0
    pos = text.find(via, start) if via else -1
    if pos >= 0:
        paren = text.find("(", pos + len(via))
        end = facts_mod._matching(text, paren, "(", ")") if paren >= 0 else None
        if end is not None:
            span = text[paren:end]
            vm = _VERB.search(span)
            if vm:
                return vm.group(1)
            if re.search(r"\bmethod\s*:", span):
                return "?"
    return "GET" if via in ("fetch", "axios") else "?"


_FE_EVENT = re.compile(
    r"""(?P<recv>[\w$.?]*?)\??\.(?P<verb>on|once|emit|_on)\(\s*(?P<q>['"`])(?P<event>[^'"`\n]+)(?P=q)""")


def _object_keys(text: str, i: int) -> list[str] | None:
    """Top-level keys of the object literal at text[i] == '{'."""
    end = facts_mod._matching(text, i, "{", "}")
    if end is None:
        return None
    body = text[i + 1:end]
    keys, depth, cur = [], 0, ""
    j = 0
    while j < len(body):
        c = body[j]
        if c in "'\"`":
            k = facts_mod._skip_js_string(body, j)
            cur += body[j:k]
            j = k
            continue
        if c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        if c == "," and depth == 0:
            keys.append(cur)
            cur = ""
        else:
            cur += c
        j += 1
    keys.append(cur)
    out = []
    for part in keys:
        part = part.strip()
        if not part:
            continue
        if part.startswith("..."):
            out.append(part)
            continue
        m = re.match(r"""['"]?([\w$-]+)['"]?\s*(?::|$)""", part)
        if m:
            out.append(m.group(1))
    return out


def _handler_keys(text: str, i: int) -> str:
    """Payload keys a socket.on handler reads, from the text after the event name."""
    m = re.match(r"\s*,\s*(?:async\s*)?(?:function\s*\w*\s*)?\(?\s*(\{[^}]*\}|[\w$]+)?\s*\)?\s*(=>)?\s*\{?", text[i:])
    if not m or not m.group(1):
        return ""
    arg = m.group(1)
    if arg.startswith("{"):
        return ", ".join(k.split(":")[0].strip() for k in arg.strip("{}").split(",") if k.strip())
    if not (m.group(2) or "function" in m.group(0)):
        return f"(handler `{arg}`)"
    body_start = text.find("{", i + m.start(1) + len(arg))
    end = facts_mod._matching(text, body_start, "{", "}") if body_start >= 0 else None
    body = text[body_start:end] if end else text[i:i + 400]
    keys = []
    for k in re.findall(re.escape(arg) + r"\??\.([A-Za-z_$][\w$]*)", body):
        if k not in keys:
            keys.append(k)
    dm = re.search(r"\{([^}]*)\}\s*=\s*" + re.escape(arg) + r"\b", body)
    if dm:
        for k in dm.group(1).split(","):
            k = k.split(":")[0].split("=")[0].strip()
            if k and k not in keys:
                keys.append(k)
    return ", ".join(keys)


def frontend_events(corpus, backend_names: set[str]) -> list[dict]:
    out = []
    for rel in corpus.js_files():
        if not rel.startswith(FE) or corpus_mod.is_test_path(rel):
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        if ".on(" not in text and ".emit(" not in text and "_on(" not in text:
            continue
        idx = facts_mod._LineIndex(text)
        for m in _FE_EVENT.finditer(text):
            recv, verb, ev = m.group("recv"), m.group("verb"), m.group("event")
            socketish = re.search(r"socket|sio\b|\bio\b", recv, re.I) or verb == "_on"
            if not socketish and ev not in backend_names:
                continue
            if m.group("q") == "`" and "${" in ev:
                ev = "{run-time: " + ev + "}"
            keys = ""
            if verb == "emit":
                rest = text[m.end():]
                cm = re.match(r"\s*,\s*", rest)
                if cm and rest[cm.end():cm.end() + 1] == "{":
                    got = _object_keys(text, m.end() + cm.end())
                    keys = ", ".join(got) if got is not None else ""
                elif cm:
                    am = re.match(r"[\w$.]+", rest[cm.end():])
                    keys = f"(`{am.group(0)}`, built at run time)" if am else "(built at run time)"
            else:
                keys = _handler_keys(text, m.end())
            out.append({"file": rel, "line": idx.line(m.start("verb")),
                        "dir": "emit" if verb == "emit" else "on", "event": ev, "keys": keys})
    return out


def reach_ranges(corpus, start: str, is_page) -> set[tuple[str, int, int]]:
    """(file, first line, last line) spans reachable from ``start``, following
    imports by name as reachability._js_reach does (pages are not followed)."""
    spans: set[tuple[str, int, int]] = set()
    seen: set[tuple[str, str]] = set()
    queue = [(start, "")]
    while queue:
        rel, sym = queue.pop()
        if (rel, sym) in seen or len(seen) > 600:
            continue
        seen.add((rel, sym))
        f = corpus.facts.get(rel) or {}
        lo, hi = 0, 10 ** 9
        if sym:
            d = next((d for d in f.get("defs", []) if d["name"] == sym), None)
            if d is not None:
                lo, hi = d["line"], d["end"]
        spans.add((rel, lo, hi))
        binds = corpus.bindings(rel)
        local = {d["name"] for d in f.get("defs", [])}
        for line, _caller, callee in f.get("calls", []):
            if not lo <= line <= hi:
                continue
            head, _, rest = callee.partition(".")
            if head in binds:
                target, exported = binds[head]
                if (target == rel or is_page(target) or not target.startswith(FE)
                        or corpus_mod.is_test_path(target)):
                    continue
                if exported == "":
                    nxt = rest.split(".", 1)[0]
                elif exported == "default":
                    nxt = (corpus.facts.get(target) or {}).get("default_export", "")
                else:
                    nxt = exported
                target, nxt = _through_reexports(corpus, target, nxt)
                tdefs = {d["name"] for d in (corpus.facts.get(target) or {}).get("defs", [])}
                queue.append((target, nxt if nxt in tdefs else ""))
            elif sym and head in local and head != sym:
                queue.append((rel, head))
    return spans


def _through_reexports(corpus, target: str, name: str, depth: int = 0) -> tuple[str, str]:
    """(file, name) defining ``name`` when ``target`` only re-exports it
    (``export * from "./x"``, ``export {name} from "./x"``, as frontend/src/api/index.js does)."""
    f = corpus.facts.get(target) or {}
    if not name or depth > 4 or any(d["name"] == name for d in f.get("defs", [])):
        return target, name
    for imp in f.get("imports", []):
        if imp["kind"] != "reexport":
            continue
        src = corpus.resolve_js(target, imp["spec"])
        if not src:
            continue
        found, nm = _through_reexports(corpus, src, name, depth + 1)
        if any(d["name"] == nm for d in (corpus.facts.get(found) or {}).get("defs", [])):
            return found, nm
    return target, name


def app_routes() -> dict[str, list[str]]:
    """{page component name: [web UI paths]} from App.jsx's <Route> elements."""
    text = (ROOT / FE / "App.jsx").read_text(encoding="utf-8")
    out: dict[str, list[str]] = defaultdict(list)
    for m in re.finditer(r"<Route\b", text):
        seg = text[m.start():m.start() + 600]
        pm = re.search(r'path="([^"]+)"', seg)
        if not pm:
            continue
        end = seg.find("/>\n", pm.end())
        comps = re.findall(r"<([A-Z]\w+)", seg[pm.end():])
        comp = next((c for c in comps if c not in ("AppLayout", "ErrorBoundary", "Suspense", "Route")), None)
        if comp:
            out[comp].append(pm.group(1))
        del end
    return out


# ── Matching frontend paths to routes ───────────────────────────────────────

def norm_routes(routes: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        out[reach_mod._normalize(r["path"])].append(r)
    return out


def match(call_path: str, method: str, nroutes: dict[str, list[dict]]):
    norm, prefix = reach_mod._caller_key({"resolved": call_path, "raw": call_path})
    # A segment that mixes a value with literal text (`${type}s`) is still one value.
    norm = re.sub(r"[^/]*<param>[^/]*", "<param>", norm)
    hits = nroutes.get(norm) or []
    if not hits and prefix:
        hits = [r for p, rs in nroutes.items() if p.startswith(norm + "/") for r in rs]
    if not hits:
        # A route with a <path:...> converter serves everything below it.
        for p, rs in nroutes.items():
            for r in rs:
                if "<path:" in r["path"]:
                    head = reach_mod._normalize(r["path"].split("<path:")[0])
                    if norm.startswith(head + "/"):
                        hits.append(r)
    if method not in ("?",):
        same = [r for r in hits if method in r["methods"] or (method == "HEAD" and "GET" in r["methods"])]
        if same:
            hits = same
        elif hits:
            return norm, hits, "method not served"
    return norm, hits, ""


# ── Markdown ────────────────────────────────────────────────────────────────

def esc(s) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def git_head() -> str:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=10", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "backend", "frontend/src"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return sha + (" (backend/ or frontend/src/ modified)" if dirty else "")
    except Exception:  # noqa: BLE001
        return "unknown"


AUTH_LEGEND = """\
| Value | Meaning (backend/utils/auth_guard.py) |
|---|---|
| open | No check. Any device that reaches the port and passes the host check. |
| protected | Every method. With a key set: X-API-Key or the sign-in cookie, from every caller. No key: this machine only. Network access on: also private/loopback/link-local addresses. |
| mutation-protected | As protected, for methods other than GET/HEAD/OPTIONS; reads are open. |
| delete-protected | As protected, for DELETE only. |
| tool-endpoint | As protected unless GUAARDVARK_PROTECT_TOOL_ENDPOINTS is false/0/no/off, which opens it to every host. |
| runs-code | Runs a program. This machine, or the key from any address; network access does not open it and the tool opt-out does not apply. Refusal code runs_code_key_required (network access on) or local_only/api_key_required. |
| fleet | Interconnector operator route. As runs-code; refusal code fleet_key_required with network access on. "(master-signed)": the fleet master's signed request also passes. |
| screenshot-link | /api/tools/screenshots/: a link signed for that file passes, else the protected rule; refusal code screenshot_link_invalid. |
"""


def build() -> str:
    corpus = corpus_mod.Corpus.build(ROOT)
    fv = getattr(facts_mod, "FACTS_VERSION", None)
    routes, route_notes = backend_routes()
    handled, emits, unresolved_emits, wrapper_defs = backend_socket()
    nroutes = norm_routes(routes)
    callers = reach_mod._frontend_callers(ROOT, frozenset(), corpus)
    texts: dict[str, tuple[str, list[int]]] = {}

    def text_of(rel):
        if rel not in texts:
            t = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
            texts[rel] = (t, [0] + [m.end() for m in re.finditer("\n", t)])
        return texts[rel]

    via_by_site = {}
    for rel in corpus.js_files():
        for c in (corpus.facts.get(rel) or {}).get("api_calls", []):
            via_by_site[(rel, c["line"], c["raw"])] = c["via"]
    kept = set()
    fe_calls = []
    for c in callers:
        via = via_by_site.get((c["file"], c["line"], c["raw"]), "")
        t, offs = text_of(c["file"])
        method = call_method(t, offs, c["line"], via)
        norm, hits, why = match(c["resolved"], method, nroutes)
        fe_calls.append({**c, "via": via, "method": method, "norm": norm, "hits": hits, "why": why})
        kept.add((c["file"], c["line"], c["raw"]))
    unresolved_calls = []
    for rel in corpus.js_files():
        if not rel.startswith(FE) or corpus_mod.is_test_path(rel):
            continue
        for c in (corpus.facts.get(rel) or {}).get("api_calls", []):
            if (rel, c["line"], c["raw"]) in kept:
                continue
            if c["raw"].startswith("${") or c["via"] in ("fetch", "axios") or c["via"].startswith(("axios.", "apiClient.")):
                if re.match(r"https?://|blob:|data:", c["raw"]):
                    continue
                unresolved_calls.append({"file": rel, "line": c["line"], "raw": c["raw"], "via": c["via"]})

    backend_event_names = {h["event"] for h in handled} | {e["event"] for e in emits}
    fe_events = frontend_events(corpus, backend_event_names)

    L: list[str] = []
    w = L.append
    w("# Guaardvark API contract")
    w("")
    w(f"Generated by `{SELF}` from the repository at {git_head()}. Do not edit by hand: "
      f"run `python3 {SELF}` and commit the result; `--check` fails when this file is stale.")
    w("")
    w("Everything here is read from the code: route decorators and Blueprint url_prefix values, "
      "the lists in backend/utils/auth_guard.py, `@socketio.on` handlers and `emit(` calls in backend/, "
      "and fetch/axios/apiClient calls and socket `on`/`emit` calls in frontend/src/ (through the System "
      "Mapper in backend/services/system_mapper/). Anything the script cannot resolve is listed as such, "
      "never guessed.")
    w("")
    w(f"Counts: {len(routes)} REST route registrations, {len(handled)} Socket.IO handlers, "
      f"{len(emits)} resolved server emits ({len(unresolved_emits)} unresolved), "
      f"{len(fe_calls)} frontend HTTP call sites ({len(unresolved_calls)} unresolved), "
      f"{len(fe_events)} frontend socket call sites.")
    w("")
    if fv != KNOWN_FACTS_VERSION:
        w(f"> Warning: system_mapper/facts.py FACTS_VERSION is {fv}, this script was written against "
          f"{KNOWN_FACTS_VERSION}. Check the output.")
        w("")
    w("## Contents")
    w("")
    w("1. [Access rules](#1-access-rules)")
    w("2. [REST routes](#2-rest-routes)")
    w("3. [Socket.IO events](#3-socketio-events)")
    w("4. [Frontend pages and components](#4-frontend-pages-and-components)")
    w("5. [Unresolved and unmatched](#5-unresolved-and-unmatched)")
    w("")

    # 1
    w("## 1. Access rules")
    w("")
    w(AUTH_LEGEND)
    w("Lists as read from auth_guard.py:")
    w("")
    for name in AUTH_LISTS:
        vals = AUTH[name]
        shown = ", ".join("`" + ("".join(v) if isinstance(v, str) else " … ".join(v)) + "`" for v in vals) or "(empty)"
        w(f"- **{name}**: {shown}")
    if AUTH_UNKNOWN:
        w("")
        w(f"> auth_guard.py defines tuples this script does not apply: {', '.join(AUTH_UNKNOWN)}. "
          "The classification may be incomplete.")
    w("")
    w("Refusals are JSON `{error, code, credential_rejected, machine}` with 401/403; "
      "`error` is written for people. The host check answers 421 `{error, code: host_not_allowed}` "
      "(backend/utils/host_check.py) and the cross-site guard 403 `{code: cross_site_request}` "
      "(backend/utils/cross_site_guard.py) before any of the above.")
    w("")

    # 2
    w("## 2. REST routes")
    w("")
    w("Registration: `discovered` (backend/utils/blueprint_discovery.py scans backend/api and backend/routes), "
      "`explicit` (imported by backend/app.py or backend/api/__init__.py), `app` (`@app.route` in backend/app.py), "
      "`NOT REGISTERED` (a Blueprint route in a module discovery skips and nothing imports by name).")
    w("")
    for n in route_notes:
        w(f"> {n}")
    if route_notes:
        w("")
    by_file: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        by_file[r["file"]].append(r)
    dup = defaultdict(list)
    for r in routes:
        for m in r["methods"]:
            dup[(m, reach_mod._normalize(r["path"]))].append(r)
    for f in sorted(by_file):
        w(f"### {f}")
        w("")
        w("| Method | Path | Function | Auth | Registered |")
        w("|---|---|---|---|---|")
        for r in sorted(by_file[f], key=lambda r: (r["path"], r["methods"])):
            for m in r["methods"]:
                auth = classify(m, r["path"]) if not m.startswith("{") else "?"
                w(f"| {m} | `{esc(r['path'])}` | {r['file']}:{r['function']} (line {r['line']}) | {auth} | {r['registered']} |")
        w("")
    collisions = {k: v for k, v in dup.items() if len({(x['file'], x['function']) for x in v}) > 1}
    if collisions:
        w("### Same method and path registered more than once")
        w("")
        w("Flask serves the first registration; which one wins depends on registration order.")
        w("")
        for (m, p), rs in sorted(collisions.items()):
            w(f"- {m} `{p}`: " + ", ".join(f"{x['file']}:{x['function']} (line {x['line']})" for x in rs))
        w("")

    # 3
    w("## 3. Socket.IO events")
    w("")
    w("### 3.1 Events the server handles (`@socketio.on`)")
    w("")
    w("Payload keys are those the handler reads from its argument (`data.get(\"k\")`, `data[\"k\"]`).")
    w("")
    w("| Event | Handler | Keys read |")
    w("|---|---|---|")
    for h in sorted(handled, key=lambda h: (h["event"], h["file"], h["line"])):
        w(f"| `{h['event']}` | {h['file']}:{h['line']} {h['function']} | {esc(', '.join(h['keys'])) or '—'} |")
    w("")
    w("### 3.2 Events the server emits")
    w("")
    w("`via` is `socketio.emit`, flask_socketio's `emit` (answers the calling client), or a wrapper "
      "function that emits an event named by its argument. `room/to` is the target expression; empty "
      "means every connected client (or the caller, for flask_socketio `emit`). Keys `**x` spread a "
      "dictionary built at run time; \"built at run time\" means the payload is not a literal.")
    w("")
    w("| Event | Emitted at | via | room/to | Payload keys |")
    w("|---|---|---|---|---|")
    for e in sorted(emits, key=lambda e: (e["event"], e["file"], e["line"])):
        keys = "built at run time" if e["keys"] is None else (", ".join(e["keys"]) or "—")
        w(f"| `{esc(e['event'])}` | {e['file']}:{e['line']} | {esc(e['via'])} | {esc(e['room'])} | {esc(keys)} |")
    w("")
    w("Wrapper functions (each emits the event named by its argument):")
    w("")
    for name in sorted(wrapper_defs):
        w(f"- `{name}()`: " + ", ".join(sorted(set(wrapper_defs[name]))))
    w("")
    w("### 3.3 Frontend socket calls")
    w("")
    w("`on`: the web UI listens (keys: what its handler reads). `emit`: the web UI sends (keys of the "
      "object literal). A name missing from 3.1/3.2 is marked.")
    w("")
    handled_names = {h["event"] for h in handled}
    emitted_names = {e["event"] for e in emits}
    emitted_patterns = [re.compile("^" + re.sub(r"\\\{[^}]*\\\}", ".+", re.escape(e)) + "$")
                        for e in emitted_names if "{" in e]
    builtin = {"connect", "disconnect", "connect_error", "reconnect", "reconnect_attempt", "error"}
    w("| Event | Dir | File:line | Keys | Note |")
    w("|---|---|---|---|---|")
    for e in sorted(fe_events, key=lambda e: (e["event"], e["dir"], e["file"], e["line"])):
        note = ""
        if e["event"] in builtin:
            note = "Socket.IO built-in"
        elif e["dir"] == "emit" and e["event"] not in handled_names:
            note = "no server handler"
        elif e["dir"] == "on" and e["event"] not in emitted_names and not any(p.match(e["event"]) for p in emitted_patterns):
            note = "no server emit found"
        w(f"| `{esc(e['event'])}` | {e['dir']} | {e['file']}:{e['line']} | {esc(e['keys']) or '—'} | {note} |")
    w("")

    # 4
    w("## 4. Frontend pages and components")
    w("")
    w("For each file under frontend/src/pages/, components/, contexts/, hooks/ and stores/: **direct** calls in the "
      "file, then **reached** calls made by the functions, hooks, stores and components it uses, "
      "followed through imports by name and through re-exports (other pages are not followed). Two limits: "
      "a name bound to a whole module or a default-exported service object brings in every call of that "
      "module, so the list can be wider than what the page uses; and calls made inside a context provider "
      "(contexts/) are listed under the provider, not under the components that read the context. Paths use `${…}` for values "
      "filled in at run time. `→` names the backend route(s) the path matches.")
    w("")
    pages_routes = app_routes()

    def is_page(rel):
        return rel.startswith(FE + "pages/") and not corpus_mod.is_test_path(rel)

    calls_by_file = defaultdict(list)
    for c in fe_calls:
        calls_by_file[c["file"]].append(c)
    events_by_file = defaultdict(list)
    for e in fe_events:
        events_by_file[e["file"]].append(e)

    def fmt_call(c):
        if c["hits"]:
            tgt = "; ".join(sorted({f"{r['file']}:{r['function']}" for r in c["hits"]})[:3])
            extra = f" ({c['why']})" if c["why"] else ""
            return f"{c['method']} `{esc(c['resolved'])}` → {tgt}{extra}"
        return f"{c['method']} `{esc(c['resolved'])}` → **no backend route found**"

    groups = (("4.1 Pages", (FE + "pages/",)), ("4.2 Components", (FE + "components/",)),
              ("4.3 Contexts, hooks and stores", (FE + "contexts/", FE + "hooks/", FE + "stores/")))
    reach_prefixes = tuple(p for _s, ps in groups for p in ps)
    targets = [f for f in corpus.js_files()
               if f.startswith(reach_prefixes) and not corpus_mod.is_test_path(f)]
    for section, pref in groups:
        w(f"### {section}")
        w("")
        for f in sorted(t for t in targets if t.startswith(pref)):
            spans = reach_ranges(corpus, f, is_page)
            reached_calls, reached_events = [], []
            seen_c, seen_e = set(), set()
            for (rel, lo, hi) in sorted(spans):
                if rel == f:
                    continue
                for c in calls_by_file.get(rel, []):
                    if lo <= c["line"] <= hi and (c["method"], c["norm"]) not in seen_c:
                        seen_c.add((c["method"], c["norm"]))
                        reached_calls.append(c)
                for e in events_by_file.get(rel, []):
                    if lo <= e["line"] <= hi and (e["dir"], e["event"]) not in seen_e:
                        seen_e.add((e["dir"], e["event"]))
                        reached_events.append(e)
            direct_c = calls_by_file.get(f, [])
            direct_e = events_by_file.get(f, [])
            if not (direct_c or direct_e or reached_calls or reached_events):
                continue
            title = f[len(FE):]
            stem = Path(f).stem
            ui = pages_routes.get(stem)
            w(f"#### {title}" + (f" (web UI: {', '.join('`' + p + '`' for p in ui)})" if ui else ""))
            w("")
            for c in sorted(direct_c, key=lambda c: c["line"]):
                w(f"- direct {f[len(FE):]}:{c['line']}: {fmt_call(c)}")
            for e in sorted(direct_e, key=lambda e: e["line"]):
                w(f"- direct {f[len(FE):]}:{e['line']}: socket {e['dir']} `{esc(e['event'])}`")
            for c in sorted(reached_calls, key=lambda c: (c["norm"], c["method"])):
                w(f"- reached {c['file'][len(FE):]}:{c['line']}: {fmt_call(c)}")
            for e in sorted(reached_events, key=lambda e: (e["event"], e["dir"])):
                w(f"- reached {e['file'][len(FE):]}:{e['line']}: socket {e['dir']} `{esc(e['event'])}`")
            w("")
    others = sorted({c["file"] for c in fe_calls} | {e["file"] for e in fe_events})
    others = [o for o in others if not o.startswith(reach_prefixes)]
    w("### 4.4 Other modules with direct calls (api/, utils/, services/ …)")
    w("")
    for f in others:
        w(f"#### {f[len(FE):]}")
        w("")
        for c in sorted(calls_by_file.get(f, []), key=lambda c: c["line"]):
            w(f"- {f[len(FE):]}:{c['line']}: {fmt_call(c)}")
        for e in sorted(events_by_file.get(f, []), key=lambda e: e["line"]):
            w(f"- {f[len(FE):]}:{e['line']}: socket {e['dir']} `{esc(e['event'])}`")
        w("")

    # 5
    w("## 5. Unresolved and unmatched")
    w("")
    w("### 5.1 Frontend HTTP calls whose path is built at run time")
    w("")
    w("The URL is a variable or an expression the script cannot reduce to a path.")
    w("")
    for u in sorted(unresolved_calls, key=lambda u: (u["file"], u["line"])):
        w(f"- {u['file']}:{u['line']} {u['via']}(`{esc(u['raw'])}`)")
    w("")
    w("### 5.2 Frontend calls with no matching backend route")
    w("")
    w("Possibly a route served elsewhere (a plugin's own server, the Vite dev server), a route removed "
      "from the backend, or a path the script expanded wrongly. Check before relying on it.")
    w("")
    for c in sorted((c for c in fe_calls if not c["hits"] or c["why"]), key=lambda c: (c["file"], c["line"])):
        w(f"- {c['file']}:{c['line']} {c['method']} `{esc(c['resolved'])}`" + (f" ({c['why']})" if c["why"] else ""))
    w("")
    w("### 5.3 Server emits whose event name is built at run time")
    w("")
    for u in sorted(unresolved_emits, key=lambda u: (u["file"], u["line"])):
        w(f"- {u['file']}:{u['line']} {esc(u['via'])}(`{esc(u['raw'])}`, …)")
    w("")
    return "\n".join(L).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if API_CONTRACT.md is not current")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    text = build()
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        strip = lambda s: re.sub(r"^Generated by .*$", "", s, count=1, flags=re.M)  # noqa: E731
        if strip(current) != strip(text):
            print(f"{args.out} is stale; run python3 {SELF}", file=sys.stderr)
            return 1
        return 0
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
