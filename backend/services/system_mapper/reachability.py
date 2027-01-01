"""Frontend ↔ backend reachability map.

Pairs every backend `@bp.route('/api/...')` (and `@app.route(...)`) with the
frontend file(s) that hit that path via fetch / axios / apiClient. Surfaces:

  * GHOST_ENDPOINT       — backend routes no client calls: not the web UI,
                           the mobile app, the CLI, a plugin, a script,
                           other backend code, or an agent skill
  * GHOST_API_CALLER     — a frontend call to a path the backend doesn't serve
  * URL_PATH_COLLISION   — two backend files registering the same exact path
  * URL_PREFIX_COLLISION — two backend files sharing /api/foo/* where a
                           variable route in one also matches a fixed path the
                           other serves. Files that share a prefix without such
                           a pair are counted (`shared_prefixes`), not reported.

Path matching is template-aware: `/api/users/<int:id>` matches a frontend call
to `/api/users/${userId}` after both are normalized to `/api/users/<param>`.

Frontend URLs are resolved per file: a service that declares
``const BASE_URL = `${API_BASE_URL}/plugins` `` (API_BASE_URL imported from
apiClient) has its calls resolved against /api/plugins, and other module-level
constants (`const CODE_EXEC_BASE = "/code-execution"`) are substituted the
same way, including ones imported from another file. A template that ends in an
expression glued to a word (`/api/social-outreach${path}`, a query string
`${plan ? "?plan=1" : ""}`) is matched as a prefix. Test files and comments
are not callers.

A URL built from the enclosing function's parameter (`fetch(`/api/meta/${name}`)`
inside `run(name)`) is judged by the literals its call sites pass
(`run("selftest")`): each becomes a caller of its own, and the ones no route
serves are reported by their full path. With no literal call site the URL is
matched as written.

Each page under frontend/src/pages is linked to the endpoints its own code and
the modules it imports call (`page_endpoints`).

Every route carries ``clients``: who calls it, by kind ("frontend", "mobile",
"cli", "plugins", "scripts", "desktop", "extensions", "backend", "agent") with
up to five places each ("runtime" when the hit record saw it run and no caller
is found in the tree), and ``named_in`` for mentions that are not calls
(tests, documentation, a table of paths such as an access list). A frontend
call from a file the app never loads is not a client. Non-frontend clients
are found from the "/api/..." strings they hold: Python string expressions
(facts ``urls``) and the text of Kotlin, shell, JavaScript and agent-skill
files. A file that builds its URLs in one helper from a prefix and passes the
rest of the path as an argument (``post("/review", …)``) is matched on the two
parts. Uncalled routes are reported once per file, with every route listed.

A tree without frontend/src (the backend container of a Docker install, which
carries no frontend sources, or a backend-only repository) has no callers to
match, so the two ghost checks are skipped and one FRONTEND_NOT_MAPPED note
says so, instead of every route being reported as uncalled.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from itertools import chain
from pathlib import Path
from typing import Any

from .core import Finding, FindingKind, Severity, source_files


# ── Backend route extraction ────────────────────────────────────────────────

ROUTE_DECORATORS = {"route", "get", "post", "put", "delete", "patch"}


# extensions/<id>/api/; an id starting with "_" (the template) is not mounted.
_EXTENSION_API = re.compile(r"extensions/[^_./][^/]*/api/")


def _backend_routes(root: Path, extra_excludes: frozenset[str], corpus=None) -> list[dict]:
    """Flask route registrations under backend/ and in the api/ folder of each
    extension, which blueprint discovery mounts on the same app.

    Returns a list of dicts: {path, methods, file, line, blueprint_var, function},
    the path carrying its Blueprint(url_prefix=...) prefix.
    """
    from .corpus import is_test_path

    backend_dir = root / "backend"
    if corpus is None and not backend_dir.is_dir():
        return []

    out: list[dict] = []
    surveyed = chain(
        _file_facts(root, extra_excludes, corpus, under="backend/", suffixes=(".py",)),
        ((rel, f) for rel, f in _file_facts(root, extra_excludes, corpus, under="extensions/", suffixes=(".py",))
         if _EXTENSION_API.match(rel)))
    for rel, f in surveyed:
        # Relative to root, so a checkout under a folder named tests keeps its routes.
        rel_str = "/" + rel
        name = rel.rsplit("/", 1)[-1]
        if any(x in rel_str for x in ("/_archive/", "/backs/")) or is_test_path(rel) or \
           "_BACK" in name or "BACKUP" in name:
            continue  # don't conflate dead code, tests, or mocks with live routes
        for r in f.get("routes", []):
            out.append({
                "path": r["path"],
                "methods": r["methods"],
                "file": rel,
                "line": r["line"],
                "blueprint_var": r["bp_var"],
                "function": r["function"],
            })
    return out


def _file_facts(root: Path, extra_excludes: frozenset[str], corpus, under: str, suffixes):
    """(relative path, facts) for surveyed files below ``under`` with one of
    ``suffixes``, from the corpus or the per-file facts cache."""
    from . import facts as facts_mod

    if corpus is not None:
        for rel in corpus.files:
            if rel.startswith(under) and rel.endswith(suffixes):
                yield rel, corpus.facts[rel]
        return
    folder = root / under.rstrip("/")
    if not folder.is_dir():
        return
    for path in source_files(root, extra_excludes, under=folder):
        if not path.name.endswith(suffixes):
            continue
        rel = path.relative_to(root).as_posix()
        f = facts_mod.file_facts(path, rel)
        if f is not None:
            yield rel, f


# ── Frontend caller extraction ──────────────────────────────────────────────

JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


def _read_base_url_default(root: Path) -> str:
    """Read the BASE_URL default from frontend/src/api/apiClient.js.

    Matches `export const BASE_URL = (import.meta.env.X || "/api")...` and pulls
    the literal default. Returns "/api" if the file/constant isn't found."""
    api_client = root / "frontend" / "src" / "api" / "apiClient.js"
    if not api_client.is_file():
        return "/api"
    try:
        text = api_client.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return "/api"
    # `BASE_URL = (import.meta.env.VITE_API_BASE_URL || "/api")` — take the
    # fallback string literal. Also tolerate `BASE_URL = "/api"`.
    m = re.search(r"""BASE_URL\s*=\s*\([^)]*\|\|\s*[`'"]([^`'"]+)[`'"]""", text)
    if m:
        return m.group(1).rstrip("/") or "/api"
    m = re.search(r"""BASE_URL\s*=\s*[`'"]([^`'"]+)[`'"]""", text)
    if m:
        return m.group(1).rstrip("/") or "/api"
    return "/api"


def _resolve_js_url(raw: str, base_url: str) -> str:
    """Resolve a raw frontend URL string into an absolute /api/... path.

    - `${BASE_URL}` (and `${ BASE_URL }`) → the resolved base_url.
    - any other `${VAR}` → a `<param>` segment (handled by _normalize later).
    - collapses a doubled `/api/api` that results from base + leading-/api path.
    """
    resolved = re.sub(r"\$\{\s*BASE_URL\s*\}", base_url, raw)
    # Collapse double /api/api that arises when a caller writes
    # `${BASE_URL}/api/foo` (base already ends in /api).
    resolved = re.sub(r"/api/api(?=/|$)", "/api", resolved)
    return resolved


_TEMPLATE_NAME = re.compile(r"\$\{\s*([A-Za-z_$][\w$]*)\s*\}")


def _const_env(rel: str, corpus, cache: dict, depth: int = 0) -> dict[str, str]:
    """{name: template} for the URL constants ``rel`` declares or imports."""
    if rel in cache:
        return cache[rel]
    cache[rel] = {}
    env: dict[str, str] = {}
    f = corpus.facts.get(rel) or {}
    if depth < 4:
        for local, (target, exported) in corpus.bindings(rel).items():
            if not exported or exported == "default":
                continue
            other = _const_env(target, corpus, cache, depth + 1)
            if exported in other:
                env[local] = other[exported]
    env.update(f.get("consts") or {})
    cache[rel] = env
    return env


def _expand(template: str, env: dict[str, str], base_url: str, depth: int = 0) -> str:
    """Substitute known constants into a URL template, recursively."""
    if depth > 6:
        return template

    def sub(m):
        name = m.group(1)
        if name in env and env[name] != template:
            return _expand(env[name], env, base_url, depth + 1)
        if name == "BASE_URL":
            return base_url
        return m.group(0)

    return _TEMPLATE_NAME.sub(sub, template)


def _frontend_callers(root: Path, extra_excludes: frozenset[str], corpus=None) -> list[dict]:
    """HTTP calls in frontend/src outside tests, each with its URL resolved."""
    from .corpus import Corpus, is_test_path

    fe = root / "frontend" / "src"
    if not fe.is_dir():
        return []
    if corpus is None:
        corpus = Corpus.build(root, extra_excludes)

    base_url = _read_base_url_default(root)
    cache: dict[str, dict] = {}
    sites = _literal_call_sites(corpus)
    out: list[dict] = []
    for rel in corpus.js_files():
        if not rel.startswith("frontend/src/") or is_test_path(rel):
            continue
        f = corpus.facts[rel]
        if not f.get("api_calls"):
            continue
        env = _const_env(rel, corpus, cache)
        local = sorted(f.get("local_consts") or [], key=lambda c: c[2])
        for call in f["api_calls"]:
            raw = call["raw"]
            call_env = env
            if local:
                # A block-level constant declared above the call, nearest wins.
                call_env = dict(env)
                for name, value, line in local:
                    if line <= call["line"]:
                        call_env[name] = value
            expanded = _expand(raw, call_env, base_url)
            resolved = _resolve_js_url(expanded, base_url)
            keep = (
                resolved.startswith(("/api/", "/socket.io/"))
                or resolved == "/api"
                or "/api/" in resolved
            )
            if not keep:
                continue
            entry = {
                "raw": raw,
                "resolved": resolved,
                "file": rel,
                "line": call["line"],
            }
            passed = _passed_urls(corpus, rel, call["line"], resolved, sites) or _table_urls(corpus, rel, resolved)
            if passed:
                entry["passed"] = passed
            out.append(entry)
    return out


_MAX_PASSED = 40


def _literal_call_sites(corpus) -> dict[str, list[tuple[str, str, list]]]:
    """{function name: [(file, callee as written, arguments)]} for the calls
    in frontend/src that pass a string or template literal."""
    from .corpus import is_test_path

    sites: dict[str, list[tuple[str, str, list]]] = defaultdict(list)
    for rel in corpus.js_files():
        if not rel.startswith("frontend/src/") or is_test_path(rel):
            continue
        for callee, args in (corpus.facts[rel].get("literal_args") or []):
            sites[callee.rsplit(".", 1)[-1]].append((rel, callee, args))
    return sites


def _passed_urls(corpus, rel: str, line: int, resolved: str, sites: dict) -> list[str]:
    """``resolved`` with the enclosing function's parameters replaced by the
    literals its call sites pass, one URL per literal. Empty when the URL uses
    no parameter or no call site passes a literal."""
    names = set(_TEMPLATE_NAME.findall(resolved))
    if not names:
        return []
    f = corpus.facts.get(rel) or {}
    inner = None
    for d in f.get("defs", []):
        if d["line"] <= line <= d["end"] and d["name"] in (f.get("params") or {}):
            if inner is None or d["line"] >= inner["line"]:
                inner = d
    if inner is None:
        return []
    params = f["params"][inner["name"]]
    urls = [resolved]
    for name in sorted(names):
        if name not in params:
            continue
        position = params.index(name)
        values: list[str] = []
        for site_rel, callee, args in sites.get(inner["name"], []):
            if position >= len(args) or args[position] is None:
                continue
            if site_rel != rel and "." not in callee:
                # The same name in another file counts only when imported under it.
                target = corpus.bindings(site_rel).get(callee)
                if not target or target[1] != inner["name"]:
                    continue
            if args[position] not in values:
                values.append(args[position])
        if not values:
            continue
        pattern = re.compile(r"\$\{\s*" + re.escape(name) + r"\s*\}")
        urls = [pattern.sub(lambda _m, v=v: v, u) for u in urls for v in values][:_MAX_PASSED]
    return [u for u in urls if u != resolved]


_TABLE_PICK = re.compile(r"\$\{\s*(\w+)\s*(\[[^\]]*\])?\s*\}")


def _table_urls(corpus, rel: str, resolved: str) -> list[str]:
    """``resolved`` once per value of a lookup table it takes a segment from:
    ``${ROUTES[kind]}``, or ``${route}`` after ``const route = ROUTES[kind]``
    (or ``const [route] = ...``), with ROUTES an object of string literals, or
    of lists led by one, in the same file. Empty when there is no such table."""
    picks = _TABLE_PICK.findall(resolved)
    if not picks:
        return []
    try:
        text = (corpus.root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for name, index in picks:
        token = re.compile(r"\$\{\s*" + name + r"\s*" + (re.escape(index) if index else "") + r"\s*\}")
        table = name if index else None
        if table is None:
            taken = re.search(r"\bconst\s+(?:\[\s*)?" + name + r"\b[^=;\n]*=\s*(\w+)\[", text)
            table = taken.group(1) if taken else None
        body = re.search(r"\bconst\s+" + table + r"\s*=\s*\{(.*?)\};", text, re.S) if table else None
        values = re.findall(r":\s*(?:\[\s*)?[\"']([\w./-]+)[\"']", body.group(1)) if body else []
        if values:
            return [token.sub(lambda _m, v=v: v, resolved) for v in dict.fromkeys(values)][:_MAX_PASSED]
    return []


# ── Path normalization: turn `/api/u/123` and `/api/u/<int:id>` into a common shape ──

_PARAM_PATTERNS = [
    (re.compile(r"<[^>]+>"), "<param>"),                 # Flask: <int:id> -> <param>
    (re.compile(r"\$\{[^}]+\}"), "<param>"),             # JS template: ${userId}
    (re.compile(r":[A-Za-z_][A-Za-z0-9_]*"), "<param>"), # Express-style: :id
    (re.compile(r"/\d+(?=/|$)"), "/<param>"),            # Hardcoded numeric IDs
]

# An expression glued to the end of a word: `/x/list${query}` or
# `/api/social-outreach${path}`. What follows is a query string or more path.
_GLUED_TAIL = re.compile(r"(?<=[^/])\$\{.*$")


# Everything before the query string or fragment. A "?" or "#" inside a
# template expression is JavaScript, not the URL: cutting
# `/batch/${id}/${paused ? "pause" : "resume"}` there left `/batch/<param>/${paused `
# and reported a caller with no route.
_PATH_PART = re.compile(r"(?:\$\{[^}]*\}|[^?#])*")


def _path_part(path: str) -> str:
    return _PATH_PART.match(path).group(0)


def _strip_template_tail(path: str) -> tuple[str, bool]:
    """(path without a glued trailing expression, whether one was cut)."""
    p = _path_part(path)
    cut = _GLUED_TAIL.sub("", p)
    return cut, cut != p


def _normalize(path: str) -> str:
    p = _path_part(path)
    # find /api/... if present
    if "/api/" in p and not p.startswith("/api/"):
        p = "/api/" + p.split("/api/", 1)[1]
    for rx, sub in _PARAM_PATTERNS:
        p = rx.sub(sub, p)
    p = re.sub(r"/+", "/", p).rstrip("/")
    return p or "/"


def rule_key(path: str) -> str:
    """``path`` as Flask tells rules apart: the names of variables do not
    matter, but ``<x>`` (one segment) and ``<path:x>`` (the rest of the
    address) are different rules, and the first is matched first."""
    return _normalize(re.sub(r"<path:[^>]+>", "__path_tail__", path.split("?")[0]))


# A path segment chosen between two string literals:
# `/batch/${id}/${paused ? "pause" : "resume"}` calls two routes, both known.
_LITERAL_CHOICE = re.compile(
    r"""(?<=/)\$\{[^}?]*\?\s*(["'])([\w.-]+)\1\s*:\s*(["'])([\w.-]+)\3\s*\}""")


def _literal_choices(call: dict) -> list[dict]:
    """``call`` once per URL it can make when a segment is a choice between
    two literals; ``[call]`` otherwise. Each is then judged like any caller."""
    url = call.get("resolved", call["raw"])
    m = _LITERAL_CHOICE.search(url)
    if not m:
        return [call]
    out = []
    for choice in (m.group(2), m.group(4)):
        out += _literal_choices({**call, "resolved": url[:m.start()] + choice + url[m.end():]})
    return out


def _caller_key(call: dict) -> tuple[str, bool]:
    """(normalized path, is_prefix) for one frontend call."""
    stripped, cut = _strip_template_tail(call.get("resolved", call["raw"]))
    return _normalize(stripped), cut


def _served_by(norm_path: str, prefix: bool, served: set[str], served_list: list[str],
               catch_alls: list[str] = ()) -> bool:
    """Whether a route answers ``norm_path``. ``catch_alls`` are the fixed
    heads of routes ending in ``<path:...>``, which take any deeper path."""
    if norm_path in served:
        return True
    if prefix and any(s.startswith(norm_path + "/") or s == norm_path for s in served_list):
        return True
    if _served_literal(norm_path, served_list):
        return True
    parts = norm_path.split("/")
    for head in catch_alls:
        head_parts = head.split("/")
        if len(parts) > len(head_parts) and _route_takes(head_parts, parts[:len(head_parts)]):
            return True
    return False


def _catch_alls(routes: list[dict]) -> list[str]:
    out = set()
    for r in routes:
        tail = r["path"].find("<path:")
        if tail >= 0:
            out.add(_normalize(r["path"][:tail]))
    return sorted(out)


def _segments_match(a: list[str], b: list[str]) -> bool:
    return len(a) == len(b) and all(x == y or "<param>" in (x, y) for x, y in zip(a, b))


def _route_takes(route: list[str], path: list[str]) -> bool:
    """Whether a route's segments accept a caller's: a variable segment of the
    route stands for any segment of the path, never the reverse."""
    return len(route) == len(path) and all(r == p or r == "<param>" for r, p in zip(route, path))


def _served_literal(norm_path: str, served_list: list[str]) -> bool:
    parts = norm_path.split("/")
    return any(_route_takes(s.split("/"), parts) for s in served_list)


def _overlapping_rules(routes: list[dict]) -> list[tuple[dict, dict]]:
    """Pairs of routes from different files that answer the same method and
    can match the same URL without being the same rule: a variable segment in
    one where the other has a fixed one, or a ``<path:...>`` tail."""
    shaped = []
    for r in routes:
        raw = r["path"].split("?")[0].rstrip("/")
        tail = raw.find("<path:")
        head = _normalize(raw if tail < 0 else raw[:tail]).split("/")
        shaped.append((r, _normalize(raw).split("/"), head if tail >= 0 else None))
    out: list[tuple[dict, dict]] = []
    for i, (ra, na, ta) in enumerate(shaped):
        for rb, nb, tb in shaped[i + 1:]:
            if ra["file"] == rb["file"] or rule_key(ra["path"]) == rule_key(rb["path"]) or not set(ra["methods"]) & set(rb["methods"]):
                continue
            hit = _segments_match(na, nb)
            for tail, other in ((ta, nb), (tb, na)):
                if tail is not None and len(other) > len(tail) and _segments_match(tail, other[:len(tail)]):
                    hit = True
            if hit:
                out.append((ra, rb) if _matched_first(ra["path"]) <= _matched_first(rb["path"]) else (rb, ra))
    # The rule with the fewest fixed words first: it catches the most addresses meant for the other.
    out.sort(key=lambda pair: sum(1 for seg in _normalize(pair[0]["path"]).split("/") if seg != "<param>"))
    return out


def _settled_overlap(root: Path, first: dict, second: dict) -> bool:
    """An overlap that loses no address: ``first`` has a fixed word of its own
    under the ``<path:...>`` tail of ``second`` (a folder with its own handler
    beside a catch-all), or it hands what it does not serve to ``second``."""
    tail = second["path"].find("<path:")
    if tail >= 0:
        head = _normalize(second["path"][:tail]).split("/")
        if any(seg != "<param>" for seg in _normalize(first["path"]).split("/")[len(head):]):
            return True
    handler = _handler_node(root, first)
    return handler is not None and _hands_over(handler, second["function"]) and not _turned_away(handler)


def _handler_node(root: Path, route: dict):
    """The syntax tree of the function that serves ``route``, or None."""
    try:
        tree = ast.parse((root / route["file"]).read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            if start <= route["line"] <= (node.end_lineno or node.lineno):
                return node
    return None


def _called_name(node) -> str:
    func = node.func if isinstance(node, ast.Call) else None
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _hands_over(handler, function: str) -> bool:
    return any(isinstance(n, ast.Return) and _called_name(n.value) == function for n in ast.walk(handler))


def _refusal_status(node) -> int | None:
    """The 4xx status a statement answers with: ``abort(404)``, ``return x, 404``,
    ``return error(..., 404)`` or ``raise NotFound()``."""
    if isinstance(node, ast.Raise):
        raised = _called_name(node.exc) or getattr(node.exc, "id", "")
        return {"NotFound": 404, "BadRequest": 400, "Forbidden": 403, "Unauthorized": 401}.get(raised)
    call = None
    if isinstance(node, ast.Expr) and _called_name(node.value) == "abort":
        call = node.value
    elif isinstance(node, ast.Return):
        call = node.value
    values = (call.elts if isinstance(call, ast.Tuple)
              else [*call.args, *(k.value for k in call.keywords)] if isinstance(call, ast.Call) else [])
    return next((v.value for v in values if isinstance(v, ast.Constant) and type(v.value) is int
                 and 400 <= v.value < 500), None)


def _is_path_safety(test) -> bool:
    """A condition no address of a real file meets: ``'..' in name`` or
    ``name == '..'``, ``'/' in name`` in a one-segment rule, or an empty name."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return all(_is_path_safety(v) for v in test.values)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, ast.Name)
    if not isinstance(test, ast.Compare) or not isinstance(test.ops[0], (ast.In, ast.Eq)):
        return False
    part = test.left if isinstance(test.ops[0], ast.In) else test.comparators[0]
    return isinstance(part, ast.Constant) and part.value in ("..", "/", "\\", "\0")


def _turned_away(handler) -> list[int]:
    """Lines where a handler refuses an address another handler might serve.
    Refusals for who is asking (401, 403), for an unsafe path, and in an
    ``except`` are not about what it serves."""
    lines: list[int] = []

    def walk(body, safe: bool) -> None:
        for node in body:
            status = _refusal_status(node)
            if status and status not in (401, 403) and not safe:
                lines.append(node.lineno)
            if isinstance(node, ast.If):
                walk(node.body, safe or _is_path_safety(node.test))
                walk(node.orelse, safe)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            else:
                for block in ("body", "orelse", "finalbody"):
                    walk(getattr(node, block, None) or [], safe)
    walk(handler.body, False)
    return lines


def still_turned_away(root: Path, finding: dict) -> list[str]:
    """For an overlap whose first handler already hands addresses over, the
    places (file:line) where it still refuses one."""
    found: list[str] = []
    for first, _second in (finding.get("evidence") or {}).get("pairs") or []:
        m = re.match(r"(\S+?):(\d+) ", first)
        handler = _handler_node(root, {"file": m.group(1), "line": int(m.group(2))}) if m else None
        found += [f"{m.group(1)}:{n}" for n in (_turned_away(handler) if handler is not None else [])]
    return list(dict.fromkeys(found))


def _matched_first(path: str) -> tuple[int, int]:
    """Sorts two overlapping rules in the order Flask tries them: a rule with
    a ``<path:...>`` tail last, then the one with more variable segments."""
    return ("<path:" in path, path.count("<"))


def _js_reach(corpus, start: str, is_page) -> list[tuple[str, dict]]:
    """(file, api call) pairs reachable from the file ``start``: its own calls,
    and those in the functions and components it uses from other frontend
    modules, followed through imports by name. A name bound to a whole module
    (a default-exported service object) brings in that module's calls."""
    from .corpus import is_test_path

    out: list[tuple[str, dict]] = []
    seen: set[tuple[str, str]] = set()
    queue: list[tuple[str, str]] = [(start, "")]
    while queue:
        rel, sym = queue.pop()
        if (rel, sym) in seen or len(seen) > 400:
            continue
        seen.add((rel, sym))
        f = corpus.facts.get(rel) or {}
        lo, hi = 0, 10 ** 9
        if sym:
            d = next((d for d in f.get("defs", []) if d["name"] == sym), None)
            if d is not None:
                lo, hi = d["line"], d["end"]
        for call in f.get("api_calls", []):
            if lo <= call["line"] <= hi:
                out.append((rel, call))
        binds = corpus.bindings(rel)
        local = {d["name"] for d in f.get("defs", [])}
        for line, _caller, callee in f.get("calls", []):
            if not lo <= line <= hi:
                continue
            head, _, rest = callee.partition(".")
            if head in binds:
                target, exported = binds[head]
                if (target == rel or is_page(target) or not target.startswith("frontend/src/")
                        or is_test_path(target)):
                    continue
                if exported == "":
                    nxt = rest.split(".", 1)[0]
                elif exported == "default":
                    nxt = (corpus.facts.get(target) or {}).get("default_export", "")
                else:
                    nxt = exported
                tdefs = {d["name"] for d in (corpus.facts.get(target) or {}).get("defs", [])}
                queue.append((target, nxt if nxt in tdefs else ""))
            elif sym and head in local and head != sym:
                queue.append((rel, head))
    return out


def _page_endpoints(corpus, callers: list[dict], norm_routes: dict[str, list[dict]],
                    catch_alls: list[str] = ()) -> dict[str, list[dict]]:
    """{page file: [{path, served, routes, via}]}: the endpoints each page under
    frontend/src/pages reaches through its own calls and the functions and
    components it uses from other modules (other pages are not followed; each
    is listed on its own)."""
    from .corpus import is_test_path

    if corpus is None:
        return {}
    served = set(norm_routes)
    served_list = sorted(served)
    kept = {(c["file"], c["line"], c["raw"]): c for c in callers}

    def is_page(rel: str) -> bool:
        return rel.startswith("frontend/src/pages/") and not is_test_path(rel)

    out: dict[str, list[dict]] = {}
    for page in (f for f in corpus.js_files() if is_page(f)):
        endpoints: dict[str, dict] = {}
        for rel, call in _js_reach(corpus, page, is_page):
            c = kept.get((rel, call["line"], call["raw"]))
            if c is None:
                continue  # not an /api call
            norm, prefix = _caller_key(c)
            if norm in endpoints:
                continue
            matches = norm_routes.get(norm) or []
            if not matches and prefix:
                matches = [r for p, rs in norm_routes.items() if p.startswith(norm + "/") for r in rs][:3]
            endpoints[norm] = {
                "path": norm,
                "served": bool(matches) or _served_by(norm, prefix, served, served_list, catch_alls),
                "routes": sorted({f"{r['file']}:{r['line']}" for r in matches})[:3],
                "via": f"{c['file']}:{c['line']}",
            }
        if endpoints:
            out[page] = sorted(endpoints.values(), key=lambda e: e["path"])
    return out


# ── Clients other than the web UI ───────────────────────────────────────────

_API_TEXT = re.compile(r"""/api/[^\s"'`)\],;#\\|<>]*(?:<[^>\s]*>[^\s"'`)\],;#\\|<>]*)*""")
_OTHER_PARAMS = re.compile(r"\{[^{}]*\}|%[sd]|\$[A-Za-z_]\w*")
_TEXT_CLIENT_SUFFIXES = (".kt", ".kts", ".sh", ".bash", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
                         ".md", ".yml", ".yaml", ".service", ".ps1", ".bat", ".html", ".txt", ".json")
_MAX_CLIENT_FILE = 1_500_000
# A Python file that lists this many paths at module level holds a table of
# routes (an access list, a proxy map), not calls.
_TABLE_PATHS = 15
REAL_CLIENT_KINDS = ("frontend", "mobile", "cli", "plugins", "scripts", "desktop", "extensions",
                     "backend", "agent")


def client_kind(rel: str) -> tuple[str, bool]:
    """(kind, whether a mention in this file is a call) for a file that names
    an API path."""
    from .corpus import is_test_path

    parts = rel.split("/")
    top, name = parts[0], parts[-1]
    if is_test_path(rel) or "livecheck" in rel:
        return "tests", False
    if name == "SKILL.md" or name in ("AGENT_GUIDE.md", "AGENTS.md") or top in (".agents", ".claude-plugin"):
        return "agent", True
    if name.endswith((".md", ".txt", ".json", ".html")):
        return "docs", False
    if top == "frontend":
        return "frontend", True
    if top == "mobile" and not name.endswith((".kt", ".kts")):
        return "tests", False           # fixture and contract tools, not the app
    if top in ("mobile", "cli", "plugins", "scripts", "desktop", "extensions", "backend"):
        return top, True
    return "scripts", True


def _candidate(text: str) -> tuple[str, bool] | None:
    """(normalized path, is a prefix) for one "/api/..." occurrence."""
    text = _OTHER_PARAMS.sub("<param>", text)
    path = _path_part(text)
    trailing = path.endswith("/") or path.endswith("<param>") and not path.endswith("/<param>")
    norm = _normalize(path)
    if sum(1 for seg in norm.split("/")[2:] if seg and seg != "<param>") < 1:
        return None
    return norm, trailing


def _other_clients(corpus) -> tuple[dict, dict, dict]:
    """Paths named outside the web UI's own HTTP calls.

    Returns ({kind: {path: {file}}}, the same for prefixes (a path that ends
    where more is appended), {file: text} for the helper match)."""
    from .corpus import is_test_path

    exact: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    prefixes: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    texts: dict[str, str] = {}

    def note(kind: str, rel: str, raw: str) -> None:
        for m in _API_TEXT.findall(raw):
            cand = _candidate(m)
            if cand:
                (prefixes if cand[1] else exact)[kind][cand[0]].add(rel)

    for rel in corpus.python_files():
        f = corpus.facts[rel]
        urls = f.get("urls") or []
        if not urls:
            continue
        kind, calls = client_kind(rel)
        declared = {u[2] for u in urls if u[1] == ""}
        table = len(declared) >= _TABLE_PATHS
        for _line, caller, text in urls:
            if not calls or (caller == "" and table):
                note("table" if calls else kind, rel, text)
            else:
                note(kind, rel, text)
    code = set(corpus.files)
    for rel in corpus.all_files:
        if rel.endswith(".py") or not rel.lower().endswith(_TEXT_CLIENT_SUFFIXES):
            continue
        if rel in code and rel.startswith("frontend/src/") and is_test_path(rel):
            continue
        try:
            path = corpus.root / rel
            if path.stat().st_size > _MAX_CLIENT_FILE:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        kind, calls = client_kind(rel)
        if calls and rel.lower().endswith((".kt", ".kts", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
            texts[rel] = text
        if "/api/" in text:
            note(kind, rel, text)
    for rel in corpus.python_files():
        kind, calls = client_kind(rel)
        if calls and kind != "backend":
            try:
                texts[rel] = (corpus.root / rel).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                pass
    return exact, prefixes, texts


def _helper_pattern(rest: list[str]) -> re.Pattern:
    """The rest of a route's path, quoted on its own: "/materials/pick"."""
    body = "/".join(r"(?:\$\{[^}]*\}|\{[^}]*\}|\$\w+|%s)" if seg == "<param>" else re.escape(seg)
                    for seg in rest)
    return re.compile("[`'\"]/" + body + r"/?(?:[`'\"?]|\$\{)")


def _route_clients(routes: list[dict], norm_calls: dict, called_prefixes: list[str],
                   passed_calls: dict, corpus, loaded: set[str] | None,
                   fired: set[tuple[str, str]] = frozenset()) -> None:
    """Set ``clients`` and ``named_in`` on every route. ``fired`` holds the
    (module, function) pairs the runtime record saw run: such a route has a
    client somewhere even when none is found in the tree ("runtime")."""
    exact, prefixes, texts = _other_clients(corpus) if corpus is not None else ({}, {}, {})
    segment_files: dict[str, set[str]] = defaultdict(set)
    for rel, text in texts.items():
        if loaded is not None and rel.startswith("frontend/src/") and rel not in loaded:
            continue
        for seg in set(re.findall(r"/([a-z][a-z0-9_-]{2,40})(?=[/`'\"$?{ ])", text)):
            segment_files[seg].add(rel)
    passed_parts = [(p.split("/"), calls) for p, calls in passed_calls.items()]

    def is_loaded(rel: str) -> bool:
        return loaded is None or rel in loaded

    whole_rules = [_normalize(r["path"]).split("/") for r in routes if "<path:" not in r["path"]]

    for r in routes:
        norm = _normalize(r["path"])
        parts = norm.split("/")
        clients: dict[str, set[str]] = defaultdict(set)
        named: dict[str, set[str]] = defaultdict(set)

        front = list(norm_calls.get(norm, ()))
        for p_parts, calls in passed_parts:
            if _route_takes(parts, p_parts):
                front += calls
        for prefix in called_prefixes:
            if norm == prefix or norm.startswith(prefix + "/"):
                # A helper whose call sites pass literal paths is judged by
                # those (above), not by its prefix.
                front += [c for c in norm_calls.get(prefix, ()) if not c.get("passed") or norm == prefix]
        if re.search(r"<path:[^>]+>$", r["path"]):
            # The tail takes an address of any depth that no other rule serves.
            for path, calls in norm_calls.items():
                c_parts = path.split("/")
                if len(c_parts) > len(parts) and _route_takes(parts[:-1], c_parts[:len(parts) - 1]) \
                        and not any(_route_takes(rule, c_parts) for rule in whole_rules):
                    front += calls
        for c in front:
            where = f"{c['file']}:{c['line']}"
            (clients["frontend"] if is_loaded(c["file"]) else named["frontend file the app never loads"]).add(where)

        for table, as_prefix in ((exact, False), (prefixes, True)):
            for kind, by_path in table.items():
                for path, files in by_path.items():
                    c_parts = path.split("/")
                    if as_prefix:
                        # "/api/x/" + id: one more segment, and a variable one.
                        hit = (len(parts) == len(c_parts) + 1 and parts[-1] == "<param>"
                               and _route_takes(parts[:-1], c_parts)) or _route_takes(parts, c_parts)
                    else:
                        hit = _route_takes(parts, c_parts)
                    if not hit:
                        continue
                    files = {f for f in files if f != r["file"]}
                    if kind == "frontend":
                        clients["frontend"] |= {f for f in files if is_loaded(f)}
                    elif kind in REAL_CLIENT_KINDS:
                        clients[kind] |= files
                    else:
                        named[kind] |= files

        if not any(clients.values()) and len(parts) >= 4 and parts[1] == "api" and parts[2] != "<param>":
            rest = parts[3:]
            if any(seg != "<param>" for seg in rest):
                pattern = _helper_pattern(rest)
                for rel in segment_files.get(parts[2], ()):
                    if pattern.search(texts[rel]):
                        kind = client_kind(rel)[0]
                        clients[kind].add(rel)

        if not any(clients.values()) and (r["file"][:-3].replace("/", "."), r["function"]) in fired:
            clients["runtime"].add("ran on this install; no caller found in the tree")
        r["clients"] = {k: sorted(v)[:5] for k, v in clients.items() if v}
        r["named_in"] = {k: sorted(v)[:5] for k, v in named.items() if v}


# ── Orchestration ───────────────────────────────────────────────────────────

def analyze(root: Path, extra_excludes: frozenset[str] = frozenset(), corpus=None,
            fired: dict | None = None) -> dict[str, Any]:
    from .corpus import Corpus

    root = Path(root).resolve()
    if corpus is None and (root / "frontend" / "src").is_dir():
        corpus = Corpus.build(root, extra_excludes)
    routes = _backend_routes(root, extra_excludes, corpus)
    frontend_sources = (root / "frontend" / "src").is_dir()
    callers = _frontend_callers(root, extra_excludes, corpus)

    # Index routes by normalized path
    norm_routes: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        norm_routes[_normalize(r["path"])].append(r)

    # Index callers by normalized path (constants substituted, glued tails cut).
    norm_calls: dict[str, list[dict]] = defaultdict(list)
    prefix_calls: set[str] = set()
    # A caller whose URL comes from its function's argument is indexed under
    # each literal URL its call sites pass, and under the URL as written.
    passed_calls: dict[str, list[dict]] = defaultdict(list)
    passed_prefixes: set[str] = set()
    for c in (choice for caller in callers for choice in _literal_choices(caller)):
        norm, prefix = _caller_key(c)
        norm_calls[norm].append(c)
        if prefix:
            prefix_calls.add(norm)
        for url in c.get("passed", []):
            passed_norm, cut = _caller_key({"raw": url, "resolved": url})
            passed_calls[passed_norm].append(c)
            if cut:
                passed_prefixes.add(passed_norm)

    findings: list[Finding] = []

    # 1. URL_PATH_COLLISION: the same rule registered by 2+ different files
    same_rule: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        same_rule[rule_key(r["path"])].append(r)
    for route_list in same_rule.values():
        norm_path = _normalize(route_list[0]["path"])
        files = {r["file"] for r in route_list}
        if len(files) <= 1:
            continue
        # Treat method-overlapping registrations as the actual collision risk.
        # If two files claim the same path AND the same method, that's a true bomb.
        methods_per_file: dict[str, set[str]] = defaultdict(set)
        for r in route_list:
            methods_per_file[r["file"]].update(r["methods"])
        method_intersect = set.intersection(*methods_per_file.values())
        if method_intersect:
            findings.append(Finding(
                kind=FindingKind.URL_PATH_COLLISION,
                severity=Severity.HIGH,
                summary=f"{norm_path} registered with overlapping methods {sorted(method_intersect)} by {len(files)} files",
                paths=sorted(files),
                evidence={"path": norm_path, "methods": sorted(method_intersect),
                          "routes": [f"{r['file']}:{r['line']} {'/'.join(r['methods'])} {r['path']} {r['function']}()"
                                     for r in route_list[:6]],
                          "key": f"{norm_path}|{','.join(sorted(method_intersect))}"},
            ))

    # 2. URL_PREFIX_COLLISION: /api/<segment> claimed by 2+ files
    # Sharing a prefix is how a large area is split over files; Flask matches
    # whole rules, so it only matters when a rule in one file also matches a
    # path another file serves.
    prefix_to_routes: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        norm = _normalize(r["path"])
        parts = norm.strip("/").split("/")
        if len(parts) >= 2:
            prefix_to_routes["/" + "/".join(parts[:2])].append(r)
    shared_prefixes = 0
    for prefix, prefix_routes in prefix_to_routes.items():
        if len({r["file"] for r in prefix_routes}) < 2:
            continue
        shared_prefixes += 1
        pairs = [pair for pair in _overlapping_rules(prefix_routes) if not _settled_overlap(root, *pair)]
        if not pairs:
            continue
        files = sorted({r["file"] for pair in pairs for r in pair})
        first_a, first_b = pairs[0]
        findings.append(Finding(
            kind=FindingKind.URL_PREFIX_COLLISION,
            severity=Severity.MEDIUM,
            summary=(f"{prefix}/*: {len(pairs)} route pair(s) in different files match the same URL "
                     f"(e.g. {first_a['path']} is tried before {first_b['path']})"),
            paths=files,
            evidence={"prefix": prefix, "file_count": len(files), "key": prefix,
                      "pairs": [[f"{a['file']}:{a['line']} {a['path']}",
                                 f"{b['file']}:{b['line']} {b['path']}"] for a, b in pairs[:5]]},
        ))

    # 3. GHOST_ENDPOINT: routes no client calls. Every route gets its clients
    # (the web UI, the mobile app, the CLI, plugins, scripts, other backend
    # code, agent skills); the uncalled ones are reported once per file, all
    # of them listed, so nothing is hidden behind a cap.
    called_prefixes = sorted(prefix_calls)
    if not frontend_sources:
        findings.append(Finding(
            kind=FindingKind.FRONTEND_NOT_MAPPED,
            severity=Severity.INFO,
            summary=("frontend/src is not in this tree, so backend routes were not matched "
                     "against frontend callers (a Docker install's backend container has no "
                     "frontend sources; the web UI is built into its own image)"),
            paths=[],
            evidence={"key": "frontend-not-mapped", "routes": len(routes)},
        ))
    loaded = None
    if corpus is not None and frontend_sources:
        from .surface_reach import frontend_loaded
        loaded = frontend_loaded(corpus)
    fired_routes = {tuple(x) for x in (fired or {}).get("routes") or ()}
    _route_clients(routes, norm_calls, called_prefixes, passed_calls, corpus, loaded, fired_routes)
    ghost_by_file: dict[str, list[dict]] = defaultdict(list)
    routes_by_file: dict[str, int] = defaultdict(int)
    ghost_paths: set[str] = set()
    for r in routes:
        routes_by_file[r["file"]] += 1
        if not frontend_sources or r["clients"] or r["path"].startswith("/socket.io"):
            continue
        ghost_by_file[r["file"]].append(r)
        ghost_paths.add(_normalize(r["path"]))
    for file, ghosts in sorted(ghost_by_file.items()):
        ghosts.sort(key=lambda r: (r["path"], r["methods"]))
        shown = "; ".join(f"{'/'.join(r['methods'])} {r['path']}" for r in ghosts[:4])
        more = f"; and {len(ghosts) - 4} more" if len(ghosts) > 4 else ""
        findings.append(Finding(
            kind=FindingKind.GHOST_ENDPOINT,
            severity=Severity.LOW,
            summary=(f"{len(ghosts)} of {routes_by_file[file]} routes in {file} have no caller "
                     f"in the web UI, mobile app, CLI, plugins, scripts or backend: {shown}{more}"),
            paths=[file],
            evidence={"key": file, "total_routes": routes_by_file[file],
                      "routes": [{"path": r["path"], "methods": r["methods"], "function": r["function"],
                                  "line": r["line"], "named_in": r.get("named_in") or {}} for r in ghosts]},
        ))
    ghost_total = len(ghost_paths)

    # 4. GHOST_API_CALLER: frontend hits a path the backend doesn't serve.
    # A URL with no fixed segment after /api (`${BASE_URL}/${path}`) names no
    # route at all, so it is counted as unresolved rather than reported.
    served = set(norm_routes.keys())
    served_list = sorted(served)
    catch_alls = _catch_alls(routes)
    unresolved = 0
    candidates: list[tuple[str, list[dict]]] = []
    for norm_path, call_list in norm_calls.items():
        if _served_by(norm_path, norm_path in prefix_calls, served, served_list, catch_alls):
            continue
        # Calls judged by the literal URLs passed to them are handled below.
        call_list = [c for c in call_list if not c.get("passed")]
        if call_list:
            candidates.append((norm_path, call_list))
    for norm_path, call_list in passed_calls.items():
        if norm_path in norm_calls and not all(c.get("passed") for c in norm_calls[norm_path]):
            continue  # already judged as written
        if not _served_by(norm_path, norm_path in passed_prefixes, served, served_list, catch_alls):
            candidates.append((norm_path, call_list))
    for norm_path, call_list in candidates:
        if not any(seg and seg != "<param>" for seg in norm_path.split("/")[2:]):
            unresolved += len(call_list)
            continue
        files = sorted({c["file"] for c in call_list})
        findings.append(Finding(
            kind=FindingKind.GHOST_API_CALLER,
            severity=Severity.MEDIUM,
            summary=f"{norm_path} — frontend caller with no matching backend route",
            paths=files,
            evidence={"path": norm_path, "key": norm_path,
                      "callers": [c["file"] + ":" + str(c["line"]) for c in call_list[:5]]},
        ))

    page_endpoints = _page_endpoints(corpus, callers, norm_routes, catch_alls)

    return {
        "graph": {
            "routes": routes,
            "callers": callers,
            "edges": [
                {"path": p, "routes": [r["file"] for r in rs], "callers": [c["file"] for c in norm_calls.get(p, [])]}
                for p, rs in norm_routes.items()
            ],
            "page_endpoints": page_endpoints,
            "frontend_sources": frontend_sources,
        },
        "findings": findings,
        "stats": {
            "backend_routes": len(routes),
            "unique_paths": len(norm_routes),
            "frontend_callers": len(callers),
            "unique_called_paths": len(norm_calls),
            "prefix_callers": len(prefix_calls),
            "unresolved_callers": unresolved,
            "frontend_sources": frontend_sources,
            "pages_linked": len(page_endpoints),
            "ghost_endpoints": sum(1 for f in findings if f.kind == FindingKind.GHOST_ENDPOINT),
            "ghost_endpoints_total": ghost_total,
            "ghost_endpoints_shown": ghost_total,
            "ghost_routes": sum(len(v) for v in ghost_by_file.values()),
            "routes_by_client": {k: sum(1 for r in routes if k in r.get("clients", {}))
                                 for k in REAL_CLIENT_KINDS},
            "ghost_callers": sum(1 for f in findings if f.kind == FindingKind.GHOST_API_CALLER),
            "path_collisions": sum(1 for f in findings if f.kind == FindingKind.URL_PATH_COLLISION),
            "prefix_collisions": sum(1 for f in findings if f.kind == FindingKind.URL_PREFIX_COLLISION),
            "shared_prefixes": shared_prefixes,
        },
    }
