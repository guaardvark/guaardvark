"""What each source file says about itself, read once per change.

Every analyzer of the mapper used to parse every file on its own; the
analyzers now read the facts here instead. A Python file is parsed once with
``ast`` and walked once; a JavaScript file is scanned once with regular
expressions. The result is kept in memory per file, keyed by the file's
modification time and size, so a rebuild after a one-file edit re-reads one
file.

Python facts (all line numbers 1-based):
    doc          first line of the module docstring
    lines        number of lines
    imports      [{level, module, names, line, scope}]; names is [[name, asname]]
                 for ``from`` imports and None for ``import x``; asname for the
                 latter is in "alias"; scope is "top" (runs at import time),
                 "lazy" (inside a function) or "type" (under TYPE_CHECKING).
                 importlib.import_module / __import__ calls with a resolvable
                 name are imports too ("dynamic"); an f-string ending in a dot
                 ("pkg.providers.{name}") names every module under it ("prefix")
    defs         [{name, qualname, kind, line, end, decorated, decorators, doc}]
                 for module-level functions and classes and the methods of
                 those classes; closures and classes inside functions are left
                 out. decorators holds each decorator's dotted name
                 ("bp.route", "staticmethod"). A function of CLONE_MIN_LINES
                 lines or more also carries "shape": a hash of its body with
                 local names and literal values taken out, equal for two
                 functions that differ only in those
    scopes       {qualname: {names, attrs, strings}} for what each definition
                 refers to: "" is module-level code, "<main>" the body of
                 ``if __name__ == "__main__":`` (its line range is in "main").
                 names are identifiers loaded, attrs are "base.attr" ("" as
                 base when the receiver is not a plain name), strings are
                 constants that could name something: an identifier, a dotted
                 module, "module:function", or "file.py" out of a longer string
    urls         [[line, caller, text]] for string constants, f-strings and
                 "a" + b concatenations holding "/api/", docstrings left out.
                 A module-level string constant used in one is substituted;
                 any other substituted value reads "{x}"
    calls        [[line, caller, callee]]: caller is the qualname of the
                 enclosing definition ("" at module level), callee the dotted
                 text of what is called ("os.path.join", "self.save",
                 "?.items" when the receiver is an expression)
    refs         identifiers the file loads, attribute names it reads,
                 decorator names and getattr() names
    strings      string constants that look like identifiers
    dotted       {"commands.chat": line} for string constants shaped like a
                 dotted module name (a module some loader imports by name)
    exports      names listed in __all__
    routes       Flask routes [{path, methods, function, line, bp_var}]
    blueprint    whether the file constructs a Blueprint
    tasks        Celery tasks [{function, name, line}] (name None when implicit)
    task_sends   places a Celery task is started, [[line, caller, target, how]]:
                 how is "call" (target is the function in fn.delay(),
                 fn.apply_async(), fn.s(), fn.si() or fn.signature()), "name"
                 (send_task("x")), "prefix" (send_task(f"x.{y}"), target "x.")
                 "schedule" (a {"task": "x"} entry, as in a beat schedule) or
                 "arg" (a dotted string passed to any call, as a helper that
                 forwards it to send_task is given it: start_stage(pid,
                 "segments", "long_shot.segments"); dispatch_graph keeps only
                 those that name a known task). A send_task whose name is only
                 known at run time and reaches no call as a literal is not seen
    tool_classes classes with a string ``name`` attribute
                 [{class, name, line, end, bases, attrs, description}]

JavaScript facts:
    imports      [{spec, line, kind, names}]: kind is "static", "reexport",
                 "require", "lazy" (import()) or "glob" (import.meta.glob);
                 names maps local binding -> exported name ("default", "*")
    defs         [{name, qualname, kind, line, end}] from code_symbol_extractor,
                 with the end line found by matching braces (best effort)
    consts       {NAME: value} for module-level string or template constants
    local_consts [[name, value, line]] for the same declared inside a block
    api_calls    [{raw, line, via}] HTTP calls (fetch, axios, apiClient), and
                 any call whose first argument is a URL starting at /api or
                 with a substituted constant (a wrapper such as post(url))
    calls        [[line, caller, callee]] for calls of imported or local names
                 and JSX elements of imported components
    params       {function name: [parameter names]} ("" for a destructured one)
    literal_args [[callee, [argument, ...]]] for calls of imported or local
                 names that pass a string or template literal; an argument that
                 is anything else is None
    i18n         [[key, line]] translation keys the file uses
    exports      exported names
    default_export  the name exported as default, or ""

Kotlin facts (strings and comments are blanked before anything is read):
    package      the file's package ("com.guaardvark.mobile.net"), or ""
    imports      [{name, alias, line, star}]: name is the imported dotted name
                 ("a.b.C", "a.b.fn"), star for ``import a.b.*``
    defs         [{name, qualname, kind, line, end, doc}] for classes,
                 interfaces, objects, functions (top level and members of a
                 class or object; local functions are left out) and top-level
                 properties; qualname is "Outer.name"; doc is the first line of
                 the KDoc above it; end comes from matching braces, or the end
                 of the statement for an expression body
    top          names declared at the top level, which the file's package
                 exports to every other file of that package without an import
    calls        [[line, caller, callee]]: callee as written ("c.on",
                 "remake.open", "?.copy" when the receiver is an expression,
                 "SoundCreateScreen" for a constructor or a composable)
    idents       {identifier: first line} for what the code uses, for
                 references within a package
    qualified    [[dotted, line]] fully qualified names written in the code
                 ("com.guaardvark.mobile.ui.gallery.LocalRemake")

All three carry ``tokens``: the lower-case words (three letters or more) of the
file's identifiers, strings and comments, for the query layer's ``where``.
"""
from __future__ import annotations

import ast
import bisect
import os
import re
import threading
from pathlib import Path
from typing import Any

# Bumped when the shape of the facts changes, so a stored cache is not reused.
FACTS_VERSION = 15

PY_SUFFIXES = (".py",)
JS_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
KT_SUFFIXES = (".kt", ".kts")

_IDENT_STRING = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
_MODULE_FUNCTION_STRING = re.compile(r"^([A-Za-z_][\w.]*):([A-Za-z_]\w*)$")
_PY_FILE_IN_STRING = re.compile(r"([A-Za-z_]\w*\.py)\b")

# A function shorter than this carries no clone hash: short bodies repeat by chance.
CLONE_MIN_LINES = 10
_DOTTED_STRING = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")
_WORD = re.compile(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|[a-z]+")
_TOKEN_SOURCE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# "3D" in "3D model", image_to_3d and ImageTo3dScreen; "4K" the same way.
_DIGIT_WORD = re.compile(r"(?<![0-9])[0-9][dDkK](?![a-z0-9])")
_MAX_TOKENS = 4000


def tokens_of(text: str) -> set[str]:
    """Lower-case words in ``text``: identifiers split at underscores and case
    changes ("parseImageSeed" gives parse, image, seed), three letters or more,
    and the short words that start with a digit (3d, 4k)."""
    out: set[str] = {w.lower() for w in _DIGIT_WORD.findall(text)}
    for ident in _TOKEN_SOURCE.findall(text):
        for word in _WORD.findall(ident):
            if len(word) >= 3:
                out.add(word.lower())
        if len(out) >= _MAX_TOKENS:
            break
    return out


def _doc_line(node) -> str:
    try:
        doc = ast.get_docstring(node, clean=True)
    except Exception:
        return ""
    if not doc:
        return ""
    return doc.strip().splitlines()[0][:160]


def _dotted(node) -> str | None:
    """'a.b.c' for a Name/Attribute chain; '?.c' when the base is an expression."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    else:
        parts.append("?")
    return ".".join(reversed(parts))


_TASK_SEND_ATTRS = ("delay", "apply_async", "s", "si", "signature")
# What a Celery task name looks like when it is passed around as a string.
_TASK_NAME_SHAPE = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+")
_ROUTE_DECORATORS = {"route", "get", "post", "put", "delete", "patch"}
_TOOL_ATTRS = ("read_only", "plan_research", "requires_approval", "is_dangerous",
               "observation_chars", "destructive", "idempotent")


def _is_task_decorator(dec: ast.expr) -> bool:
    """@shared_task, @celery_app.task, @app.task, @task, @x.periodic_task."""
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id in ("shared_task", "task")
    if isinstance(target, ast.Attribute):
        return target.attr in ("task", "shared_task", "periodic_task")
    return False


def _task_name_kw(dec: ast.expr) -> str | None:
    if isinstance(dec, ast.Call):
        for kw in dec.keywords:
            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
    return None


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _str_value(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _shape(body: list) -> str:
    """A hash of statements with local names and literal values taken out, so
    two functions that differ only in variable names and constants share it.
    Attribute names, call keywords and the statement structure are kept."""
    import hashlib

    out: list[str] = []
    stack: list = list(reversed(body))
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            out.append(node)
            continue
        if isinstance(node, ast.Name):
            out.append("N")
            continue
        if isinstance(node, ast.arg):
            out.append("A")
            continue
        if isinstance(node, ast.Constant):
            out.append(type(node.value).__name__)
            continue
        out.append(type(node).__name__)
        if isinstance(node, ast.Attribute):
            out.append(node.attr)
        elif isinstance(node, ast.keyword):
            out.append(node.arg or "**")
        stack.append(")")
        stack.extend(reversed([c for c in ast.iter_child_nodes(node) if not isinstance(c, ast.expr_context)]))
    return hashlib.sha1(" ".join(out).encode()).hexdigest()[:16]


def _body_without_doc(body: list) -> list:
    if body and isinstance(body[0], ast.Expr) and _str_value(body[0].value) is not None:
        return body[1:]
    return body


def _is_main_guard(test: ast.expr) -> bool:
    """``__name__ == "__main__"`` in either order."""
    if not (isinstance(test, ast.Compare) and len(test.comparators) == 1):
        return False
    sides = [test.left, test.comparators[0]]
    return (any(isinstance(x, ast.Name) and x.id == "__name__" for x in sides)
            and any(_str_value(x) == "__main__" for x in sides))


class _PyCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.scopes: dict[str, dict[str, set]] = {}
        self.urls: list[list] = []
        self.main: list[int] | None = None
        self._docstrings: set[int] = set()
        self._in_concat = 0
        self.imports: list[dict] = []
        self.defs: list[dict] = []
        self.calls: list[list] = []
        self.refs: set[str] = set()
        self.strings: set[str] = set()
        self.dotted: dict[str, int] = {}     # "commands.chat" -> first line
        self.exports: set[str] = set()
        self.raw_routes: list[dict] = []
        self.bp_prefixes: dict[str, str] = {}
        self.blueprint = False
        self.tasks: list[dict] = []
        self.task_sends: list[list] = []
        self.tool_classes: list[dict] = []
        # (kind, qualname) of the enclosing definitions; kind is "function",
        # "class" or "hidden" (a closure or a class inside a function).
        self._stack: list[tuple[str, str]] = []
        self._type_checking = 0
        self._str_consts: dict[str, str] = {}   # module-level NAME = "literal"

    # -- scope helpers -------------------------------------------------------
    def _in_function(self) -> bool:
        return any(kind in ("function", "hidden") for kind, _ in self._stack)

    def _caller(self) -> str:
        for kind, qual in reversed(self._stack):
            if kind != "hidden":
                return qual
        return ""

    def _scope_refs(self) -> dict[str, set]:
        qual = self._caller()
        scope = self.scopes.get(qual)
        if scope is None:
            scope = self.scopes[qual] = {"names": set(), "attrs": set(), "strings": set()}
        return scope

    def _qual(self, name: str) -> str:
        if not self._stack:
            return name
        return f"{self._stack[-1][1]}.{name}"

    # -- definitions ---------------------------------------------------------
    def _visit_function(self, node) -> None:
        for dec in node.decorator_list:
            self._decorator(dec, node)
        hidden = self._in_function()
        in_class = bool(self._stack) and self._stack[-1][0] == "class"
        qual = self._qual(node.name)
        if not hidden:
            self.defs.append({
                "name": node.name,
                "qualname": qual,
                "kind": "method" if in_class else "function",
                "line": node.lineno,
                "end": getattr(node, "end_lineno", node.lineno),
                "decorated": bool(node.decorator_list),
                "decorators": [_dotted(d.func if isinstance(d, ast.Call) else d) or "?"
                               for d in node.decorator_list],
                "doc": _doc_line(node),
            })
            if getattr(node, "end_lineno", node.lineno) - node.lineno + 1 >= CLONE_MIN_LINES:
                body = _body_without_doc(node.body)
                if len(body) >= 3:
                    self.defs[-1]["shape"] = _shape(body)
        # Decorators and default values run where the def statement runs.
        for child in node.decorator_list:
            self.visit(child)
        for child in node.args.defaults + node.args.kw_defaults:
            if child is not None:
                self.visit(child)
        a = node.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if node.returns is not None:
            self.visit(node.returns)
        self._note_docstring(node)
        self._stack.append(("hidden" if hidden else "function", qual))
        for stmt in node.body:
            self.visit(stmt)
        self._stack.pop()

    def _note_docstring(self, node) -> None:
        body = getattr(node, "body", None)
        if body and isinstance(body[0], ast.Expr) and _str_value(body[0].value) is not None:
            self._docstrings.add(id(body[0].value))

    def visit_Module(self, node: ast.Module) -> None:
        self._note_docstring(node)
        self.generic_visit(node)

    def _text(self, node) -> str | None:
        """The text a string expression builds, with "{x}" for what is only
        known at run time; None when ``node`` is not string-shaped."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return self._str_consts.get(node.id)
        if isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    parts.append(v.value)
                elif isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name) \
                        and v.value.id in self._str_consts:
                    parts.append(self._str_consts[v.value.id])
                else:
                    parts.append("{x}")
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self._text(node.left), self._text(node.right)
            if left is None and right is None:
                return None
            return (left if left is not None else "{x}") + (right if right is not None else "{x}")
        return None

    def _note_url(self, line: int, text: str | None) -> None:
        if text and "/api/" in text and len(text) <= 400:
            self.urls.append([line, self._caller(), text])

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, ast.Add) and not self._in_concat:
            self._note_url(node.lineno, self._text(node))
        self._in_concat += 1
        self.generic_visit(node)
        self._in_concat -= 1

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for dec in node.decorator_list:
            self.refs.update(_names_in(dec))
        hidden = self._in_function()
        qual = self._qual(node.name)
        if not hidden:
            self.defs.append({
                "name": node.name,
                "qualname": qual,
                "kind": "class",
                "line": node.lineno,
                "end": getattr(node, "end_lineno", node.lineno),
                "decorated": bool(node.decorator_list),
                "decorators": [_dotted(d.func if isinstance(d, ast.Call) else d) or "?"
                               for d in node.decorator_list],
                "doc": _doc_line(node),
            })
            self._tool_class(node, qual)
        for child in node.decorator_list + node.bases + [kw.value for kw in node.keywords]:
            self.visit(child)
        self._note_docstring(node)
        self._stack.append(("hidden" if hidden else "class", qual))
        for stmt in node.body:
            self.visit(stmt)
        self._stack.pop()

    def _tool_class(self, node: ast.ClassDef, qual: str) -> None:
        name = None
        attrs: dict[str, Any] = {}
        description = ""
        for stmt in node.body:
            targets: list = []
            value = None
            if isinstance(stmt, ast.Assign):
                targets, value = stmt.targets, stmt.value
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                targets, value = [stmt.target], stmt.value
            for tgt in targets:
                if not isinstance(tgt, ast.Name):
                    continue
                if tgt.id == "name" and _str_value(value) is not None:
                    name = _str_value(value)
                elif tgt.id in _TOOL_ATTRS and isinstance(value, ast.Constant):
                    attrs[tgt.id] = value.value
                elif tgt.id in ("chat_summary", "description"):
                    text = _joined_str(value)
                    if text and (tgt.id == "chat_summary" or not description):
                        description = text[:300]
        if name is None:
            return
        self.tool_classes.append({
            "class": qual,
            "name": name,
            "line": node.lineno,
            "end": getattr(node, "end_lineno", node.lineno),
            "bases": [_dotted(b) or "?" for b in node.bases],
            "attrs": attrs,
            "description": description,
        })

    def _decorator(self, dec: ast.expr, fn) -> None:
        self.refs.update(_names_in(dec))
        if _is_task_decorator(dec):
            self.tasks.append({"function": fn.name, "name": _task_name_kw(dec), "line": fn.lineno})
            return
        if not isinstance(dec, ast.Call):
            return
        func = dec.func
        if not (isinstance(func, ast.Attribute) and func.attr in _ROUTE_DECORATORS
                and isinstance(func.value, ast.Name)):
            return
        path_arg = _str_value(dec.args[0]) if dec.args else None
        methods: list[str] = []
        if func.attr != "route":
            methods = [func.attr.upper()]
        else:
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods.extend(e.value for e in kw.value.elts if isinstance(e, ast.Constant))
        self.raw_routes.append({
            "path": path_arg or "",
            "methods": sorted(set(methods)) or ["GET"],
            "function": fn.name,
            "line": fn.lineno,
            "bp_var": func.value.id,
        })

    # -- imports -------------------------------------------------------------
    def _scope(self) -> str:
        if self._type_checking:
            return "type"
        return "lazy" if self._in_function() else "top"

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append({"level": 0, "module": alias.name, "names": None,
                                 "alias": alias.asname, "line": node.lineno, "scope": self._scope()})

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.imports.append({
            "level": node.level or 0,
            "module": node.module or "",
            "names": [[a.name, a.asname] for a in node.names],
            "alias": None,
            "line": node.lineno,
            "scope": self._scope(),
        })

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking(node.test):
            self._type_checking += 1
            for stmt in node.body:
                self.visit(stmt)
            self._type_checking -= 1
            for stmt in node.orelse:
                self.visit(stmt)
            return
        if not self._stack and _is_main_guard(node.test):
            # What a hand-run `python file.py` does, apart from what importing does.
            self.main = [node.lineno, getattr(node, "end_lineno", node.lineno)]
            self._stack.append(("function", "<main>"))
            for stmt in node.body:
                self.visit(stmt)
            self._stack.pop()
            for stmt in node.orelse:
                self.visit(stmt)
            return
        self.generic_visit(node)

    # -- references, calls, assignments --------------------------------------
    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.refs.add(node.id)
            self._scope_refs()["names"].add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.refs.add(node.attr)
        base = node.value.id if isinstance(node.value, ast.Name) else ""
        self._scope_refs()["attrs"].add(f"{base}.{node.attr}")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            value = node.value
            if id(node) in self._docstrings:
                return
            if _IDENT_STRING.match(value):
                self.strings.add(value)
                self._scope_refs()["strings"].add(value)
            elif len(value) <= 120 and _DOTTED_STRING.match(value):
                self.dotted.setdefault(value, getattr(node, "lineno", 0))
                self._scope_refs()["strings"].add(value)
            elif len(value) <= 120 and _MODULE_FUNCTION_STRING.match(value):
                self._scope_refs()["strings"].add(value)
            if ".py" in value and len(value) <= 400:
                self._scope_refs()["strings"].update(_PY_FILE_IN_STRING.findall(value))
            if not self._in_concat:
                self._note_url(getattr(node, "lineno", 0), value)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        text = self._text(node) or ""
        if not self._in_concat:
            self._note_url(node.lineno, text)
        if ".py" in text and len(text) <= 400:
            self._scope_refs()["strings"].update(_PY_FILE_IN_STRING.findall(text))
        for v in node.values:
            if not isinstance(v, ast.Constant):
                self.visit(v)

    def visit_Call(self, node: ast.Call) -> None:
        callee = _dotted(node.func)
        if callee and callee != "?":
            self.calls.append([node.lineno, self._caller(), callee])
        func = node.func
        is_getattr = ((isinstance(func, ast.Name) and func.id == "getattr")
                      or (isinstance(func, ast.Attribute) and func.attr == "getattr"))
        if is_getattr and len(node.args) >= 2:
            name = _str_value(node.args[1])
            if name:
                self.refs.add(name)
        fname = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if fname == "Blueprint":
            self.blueprint = True
        if fname in ("import_module", "__import__") and node.args:
            self._dynamic_import(node.args[0], node.lineno)
        # Factory registration: celery_app.task(name="x")(fn)
        if isinstance(func, ast.Call) and _is_task_decorator(func):
            target = node.args[0] if node.args else None
            fn_name = target.id if isinstance(target, ast.Name) else None
            if _task_name_kw(func) or fn_name:
                self.tasks.append({"function": fn_name, "name": _task_name_kw(func), "line": node.lineno})
        # Direct registration: celery_app.task(fn, name="x")
        elif (_is_task_decorator(node) and _task_name_kw(node) and node.args
              and isinstance(node.args[0], ast.Name)):
            self.tasks.append({"function": node.args[0].id, "name": _task_name_kw(node), "line": node.lineno})
        self._task_send(node)
        self._task_name_args(node)
        self.generic_visit(node)

    def _task_send(self, node: ast.Call) -> None:
        func = node.func
        if not isinstance(func, ast.Attribute):
            return
        if func.attr in _TASK_SEND_ATTRS:
            base = func.value
            target = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
            if target:
                self.task_sends.append([node.lineno, self._caller(), target, "call"])
        elif func.attr == "send_task" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self.task_sends.append([node.lineno, self._caller(), arg.value, "name"])
            elif isinstance(arg, ast.Name) and arg.id in self._str_consts:
                self.task_sends.append([node.lineno, self._caller(), self._str_consts[arg.id], "name"])
            elif isinstance(arg, ast.JoinedStr) and arg.values:
                lead = arg.values[0]
                if isinstance(lead, ast.Constant) and isinstance(lead.value, str) and lead.value:
                    self.task_sends.append([node.lineno, self._caller(), lead.value, "prefix"])

    def _task_name_args(self, node: ast.Call) -> None:
        """A dotted string handed to a call: a task name given to a helper
        that starts it (the helper's own send_task sees only a parameter).
        send_task's own first argument is recorded as "name" already."""
        func = node.func
        if (isinstance(func, ast.Attribute) and func.attr == "send_task") or _is_task_decorator(node):
            return
        # A task's own registration (name="x") names it without starting it.
        for arg in [*node.args, *(kw.value for kw in node.keywords if kw.arg != "name")]:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and _TASK_NAME_SHAPE.fullmatch(arg.value):
                self.task_sends.append([node.lineno, self._caller(), arg.value, "arg"])

    def visit_Dict(self, node: ast.Dict) -> None:
        for key, value in zip(node.keys, node.values):
            if (isinstance(key, ast.Constant) and key.value == "task"
                    and isinstance(value, ast.Constant) and isinstance(value.value, str)):
                self.task_sends.append([value.lineno, self._caller(), value.value, "schedule"])
        self.generic_visit(node)

    def _dynamic_import(self, arg, line: int) -> None:
        """importlib.import_module("a.b"), (f"a.b.{name}") or (CONST): an
        import that runs when the call does. An f-string whose literal part
        ends in a dot names a whole package's modules (``prefix``)."""
        module, prefix = None, False
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            module = arg.value
        elif isinstance(arg, ast.Name) and arg.id in self._str_consts:
            module = self._str_consts[arg.id]
        elif isinstance(arg, ast.JoinedStr):
            lead = []
            for part in arg.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    lead.append(part.value)
                else:
                    break
            text = "".join(lead)
            if text.endswith(".") and len(text) > 1:
                module, prefix = text, True
        if not module or not re.fullmatch(r"[A-Za-z_][\w.]*", module):
            return
        self.imports.append({"level": 0, "module": module, "names": None, "alias": None, "line": line,
                             "scope": "lazy" if self._in_function() else "top",
                             "dynamic": True, "prefix": prefix})

    def visit_Assign(self, node: ast.Assign) -> None:
        if not self._stack and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    self._str_consts[tgt.id] = node.value.value
        value = node.value
        if isinstance(value, ast.Call):
            func = value.func
            fname = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if fname == "Blueprint":
                prefix = ""
                for kw in value.keywords:
                    if kw.arg == "url_prefix":
                        prefix = _str_value(kw.value) or ""
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        self.bp_prefixes[tgt.id] = prefix
        for tgt in node.targets:
            if isinstance(tgt, ast.Name) and tgt.id == "__all__":
                self.exports |= _string_seq(value)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Name) and node.target.id == "__all__":
            self.exports |= _string_seq(node.value)
        self.generic_visit(node)


def _names_in(expr: ast.expr) -> set[str]:
    out: set[str] = set()
    for sub in ast.walk(expr):
        if isinstance(sub, ast.Name):
            out.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            out.add(sub.attr)
    return out


def _string_seq(value) -> set[str]:
    out: set[str] = set()
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        for elt in value.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.add(elt.value)
    return out


def _joined_str(node) -> str:
    """A string constant, or the literal parts of implicit concatenation."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return " ".join(node.value.split())
    if isinstance(node, ast.JoinedStr):
        return " ".join("".join(v.value for v in node.values
                                if isinstance(v, ast.Constant) and isinstance(v.value, str)).split())
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (_joined_str(node.left) + " " + _joined_str(node.right)).strip()
    return ""


def _route_path(prefix: str, path_arg: str) -> str:
    full = (prefix.rstrip("/") + "/" + path_arg.lstrip("/")) if prefix else path_arg
    full = "/" + full.lstrip("/")
    return re.sub(r"/+", "/", full)


def python_facts_from_text(text: str) -> dict:
    """Facts for Python source ``text`` (see the module docstring)."""
    lines = text.count("\n") + 1
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        return {"lang": "py", "error": f"{type(exc).__name__}: {exc}", "lines": lines,
                "doc": "", "imports": [], "defs": [], "calls": [], "refs": set(),
                "strings": set(), "dotted": {}, "exports": set(), "routes": [], "blueprint": False,
                "tasks": [], "task_sends": [], "tool_classes": [], "scopes": {}, "urls": [],
                "main": None, "tokens": tokens_of(text)}
    collector = _PyCollector()
    collector.visit(tree)
    routes = []
    for r in collector.raw_routes:
        prefix = collector.bp_prefixes.get(r["bp_var"], "")
        routes.append({**r, "path": _route_path(prefix, r["path"])})
    return {
        "lang": "py",
        "error": None,
        "lines": lines,
        "doc": _doc_line(tree),
        "imports": collector.imports,
        "defs": collector.defs,
        "calls": collector.calls,
        "refs": collector.refs,
        "strings": collector.strings,
        "dotted": collector.dotted,
        "exports": collector.exports,
        "routes": routes,
        "blueprint": collector.blueprint,
        "tasks": collector.tasks,
        "task_sends": collector.task_sends,
        "tool_classes": collector.tool_classes,
        "scopes": collector.scopes,
        "urls": collector.urls,
        "main": collector.main,
        "tokens": tokens_of(text),
    }


# ── JavaScript ──────────────────────────────────────────────────────────────

_JS_IMPORT = re.compile(
    r"""(?:^|[;\n])\s*import\s+(?P<clause>[^'"`;]*?)\s+from\s+['"](?P<spec>[^'"\n]+)['"]""", re.S)
_JS_SIDE_IMPORT = re.compile(r"""(?:^|[;\n])\s*import\s+['"](?P<spec>[^'"\n]+)['"]""")
_JS_REEXPORT = re.compile(
    r"""(?:^|[;\n])\s*export\s+(?P<clause>\*(?:\s+as\s+\w+)?|\{[^}]*\})\s+from\s+['"](?P<spec>[^'"\n]+)['"]""", re.S)
_JS_DYNAMIC = re.compile(r"""\bimport\(\s*['"](?P<spec>[^'"\n]+)['"]\s*\)""")
_JS_REQUIRE = re.compile(r"""\brequire\(\s*['"](?P<spec>[^'"\n]+)['"]\s*\)""")
_JS_GLOB = re.compile(r"""import\.meta\.glob(?:Eager)?\(\s*(?P<arg>\[[^\]]*\]|['"][^'"\n]+['"])""")
_JS_EXPORT_NAME = re.compile(
    r"""\bexport\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)""")
_JS_DEFAULT_EXPORT = re.compile(
    r"""\bexport\s+default\s+(?:async\s+)?(?:function\*?\s+|class\s+)?([A-Za-z_$][\w$]*)""")
_JS_CONST = re.compile(r"""^(?P<indent>[ \t]*)(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*""", re.M)
_JS_HTTP_CALL = re.compile(
    r"""\b(?P<via>fetch|axios\.(?:get|post|put|delete|patch|head)|axios|apiClient\.(?:get|post|put|delete|patch))\s*\(\s*""")
# Any other call whose first argument is a URL that begins at /api or with a
# substituted constant: wrappers such as post(`${BASE_URL}/agent-control/kill`)
# or request("/api/x"). Reachability keeps only the ones that resolve to /api.
_JS_URL_ARG_CALL = re.compile(r"""(?<![\w$.])(?P<via>[A-Za-z_$][\w$.]*)\s*\(\s*(?=`\$\{|['"`]/api/|['"`]/socket\.io/)""")
_JS_I18N = re.compile(r"""(?:\bt|\btranslate|\bi18n\.t)\(\s*['"`]([A-Za-z0-9_.-]+)['"`]|i18nKey=\s*['"{]\s*['"]?([A-Za-z0-9_.-]+)['"]""")
_JS_CALL = re.compile(r"""(?<![\w$.])([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*\(""")
_JSX_ELEMENT = re.compile(r"""<([A-Z][\w$]*(?:\.[A-Z][\w$]*)*)[\s/>]""")
_JS_KEYWORDS = frozenset({
    "if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "await",
    "import", "super", "this", "do", "else", "try", "with", "yield", "void", "delete", "in", "of",
})


class _LineIndex:
    def __init__(self, text: str) -> None:
        self._starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self._starts, offset)


def _scan_js_string(text: str, i: int) -> tuple[str, int] | None:
    """The string literal starting at text[i] ('...', "..." or `...`), as a
    template with each ${...} kept verbatim, and the offset after it."""
    quote = text[i]
    if quote not in "'\"`":
        return None
    out = []
    j = i + 1
    n = len(text)
    while j < n:
        c = text[j]
        if c == "\\":
            out.append(text[j:j + 2])
            j += 2
            continue
        if c == quote:
            return "".join(out), j + 1
        if quote != "`" and c == "\n":
            return None
        if quote == "`" and c == "$" and j + 1 < n and text[j + 1] == "{":
            depth = 0
            k = j + 1
            while k < n:
                ch = text[k]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                elif ch in "'\"`":
                    inner = _scan_js_string(text, k)
                    if inner is None:
                        return None
                    k = inner[1]
                    continue
                k += 1
            out.append(text[j:k + 1])
            j = k + 1
            continue
        out.append(c)
        j += 1
    return None


_URLISH_NAME = re.compile(r"(?:URL|Url|BASE|Base|API|Api|PATH|Path|PREFIX|Prefix|ROOT|Root)")


def _js_url_expr(text: str, i: int, want_end: bool = False):
    """A URL-ish expression starting at text[i] as a template: a string or
    template literal, an identifier (``${NAME}``), ``(env || "lit")``, or a
    chain of those joined with ``+``. None for anything else."""
    parts: list[str] = []
    n = len(text)
    while i < n:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        c = text[i]
        if c in "'\"`":
            scanned = _scan_js_string(text, i)
            if scanned is None:
                return None
            parts.append(scanned[0])
            i = scanned[1]
        elif c == "(":
            # (import.meta.env.VITE_X || "/api") — the fallback literal.
            m = re.match(r"""\(\s*import\.meta\.env\.\w+\s*\|\|\s*(['"`])([^'"`\n]*)\1\s*\)""", text[i:])
            if not m:
                return None
            parts.append(m.group(2))
            i += m.end()
        elif text.startswith("import.meta.env.", i):
            m = re.match(r"""import\.meta\.env\.\w+\s*\|\|\s*(['"`])([^'"`\n]*)\1""", text[i:])
            if not m:
                return None
            parts.append(m.group(2))
            i += m.end()
        else:
            m = re.match(r"[A-Za-z_$][\w$]*", text[i:])
            if not m:
                return None
            parts.append("${" + m.group(0) + "}")
            i += m.end()
        # Skip a trailing .replace(...)/.trim() on a base constant.
        m = re.match(r"\s*\.(?:replace|trim)\([^)]*\)(?:\))?", text[i:])
        if m:
            i += m.end()
        m = re.match(r"\s*\+\s*", text[i:])
        if not m:
            break
        i += m.end()
    if not parts:
        return None
    return ("".join(parts), i) if want_end else "".join(parts)


def _import_names(clause: str) -> dict[str, str]:
    """{local: exported} for an import clause: X, { a as b }, * as ns."""
    names: dict[str, str] = {}
    clause = clause.strip()
    if clause.startswith("type "):
        clause = clause[5:]
    brace = re.search(r"\{([^}]*)\}", clause, re.S)
    if brace:
        for item in brace.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            item = re.sub(r"^type\s+", "", item)
            bits = re.split(r"\s+as\s+", item)
            exported, local = bits[0].strip(), bits[-1].strip()
            if re.match(r"^[A-Za-z_$][\w$]*$", local):
                names[local] = exported
        clause = clause[:brace.start()] + clause[brace.end():]
    ns = re.search(r"\*\s+as\s+([A-Za-z_$][\w$]*)", clause)
    if ns:
        names[ns.group(1)] = "*"
        clause = clause[:ns.start()] + clause[ns.end():]
    default = re.match(r"\s*([A-Za-z_$][\w$]*)", clause)
    if default:
        names[default.group(1)] = "default"
    return names


def _skip_js_string(text: str, i: int) -> int:
    scanned = _scan_js_string(text, i)
    return scanned[1] if scanned else i + 1


def _matching(text: str, i: int, open_ch: str, close_ch: str) -> int | None:
    """Offset of the bracket closing the one at text[i], skipping strings and
    comments; None when it never closes."""
    n = len(text)
    depth = 0
    while i < n:
        c = text[i]
        if c in "'\"`":
            i = _skip_js_string(text, i)
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            close = text.find("*/", i + 2)
            i = n if close < 0 else close + 2
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _js_def_end(text: str, start: int, kind: str) -> int | None:
    """Offset where the definition starting on the line at ``start`` ends:
    the class body, or the function body after its parameter list (a block,
    a parenthesised expression, or the rest of the statement). Best effort."""
    n = len(text)
    line_end = text.find("\n", start)
    line_end = n if line_end < 0 else line_end
    if kind == "class":
        brace = text.find("{", start)
        return _matching(text, brace, "{", "}") if brace >= 0 else None
    paren = text.find("(", start, line_end)
    arrow = text.find("=>", start, line_end)
    if paren >= 0 and (arrow < 0 or paren < arrow):
        close = _matching(text, paren, "(", ")")
        if close is None:
            return None
        i = close + 1
    elif arrow >= 0:
        i = arrow
    else:
        return None
    while i < n and text[i] in " \t\r\n":
        i += 1
    if text.startswith("=>", i):
        i += 2
        while i < n and text[i] in " \t\r\n":
            i += 1
    elif i < n and text[i] == ":":
        # A TypeScript return type: the body is the next block.
        brace = text.find("{", i)
        return _matching(text, brace, "{", "}") if brace >= 0 else None
    if i >= n:
        return None
    if text[i] == "{":
        return _matching(text, i, "{", "}")
    if text[i] == "(":
        return _matching(text, i, "(", ")")
    if text[i] == "[":
        return _matching(text, i, "[", "]")
    semi = text.find(";", i)
    nl = text.find("\n", i)
    ends = [e for e in (semi, nl) if e >= 0]
    return min(ends) if ends else n


def _split_js_args(text: str, start: int, end: int) -> list[str]:
    """The top-level comma-separated pieces of text[start:end], stripped."""
    out: list[str] = []
    depth = 0
    piece = start
    i = start
    while i < end:
        c = text[i]
        if c in "'\"`":
            i = _skip_js_string(text, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            out.append(text[piece:i].strip())
            piece = i + 1
        i += 1
    last = text[piece:end].strip()
    if last or out:
        out.append(last)
    return out


def _js_params(text: str, start: int) -> list[str] | None:
    """Parameter names of the function defined on the line at ``start``, in
    order; "" stands for a destructured parameter. None when the line has no
    parenthesised parameter list."""
    line_end = text.find("\n", start)
    line_end = len(text) if line_end < 0 else line_end
    paren = text.find("(", start, line_end)
    if paren < 0:
        return None
    close = _matching(text, paren, "(", ")")
    if close is None:
        return None
    names = []
    for piece in _split_js_args(text, paren + 1, close):
        m = re.match(r"(?:\.\.\.)?([A-Za-z_$][\w$]*)", piece)
        names.append(m.group(1) if m else "")
    return names


def _js_literal_args(text: str, open_paren: int) -> list | None:
    """The arguments of the call whose "(" is at ``open_paren``: a string or
    template literal as its template, anything else as None. None when no
    argument is a literal."""
    close = _matching(text, open_paren, "(", ")")
    if close is None or close - open_paren > 600:
        return None
    args: list = []
    for piece in _split_js_args(text, open_paren + 1, close):
        scanned = _scan_js_string(piece, 0) if piece[:1] in ("'", '"', "`") else None
        args.append(scanned[0] if scanned and scanned[1] == len(piece) else None)
    return args if any(a is not None for a in args) else None


def _in_js_comment(text: str, offset: int) -> bool:
    """Whether text[offset] sits in a comment, judged from its own line: a
    line comment that opens before it, or a line of a block comment."""
    line_start = text.rfind("\n", 0, offset) + 1
    before = text[line_start:offset]
    if before.lstrip().startswith(("//", "*", "/*")):
        return True
    return re.search(r"(?<![:\w'\"`])//", before) is not None


def js_facts_from_text(text: str, rel_path: str = "") -> dict:
    """Facts for JavaScript/JSX/TypeScript source ``text``."""
    from backend.utils.code_symbol_extractor import extract_symbols

    index = _LineIndex(text)
    imports: list[dict] = []
    for m in _JS_IMPORT.finditer(text):
        imports.append({"spec": m.group("spec"), "line": index.line(m.start("spec")),
                        "kind": "static", "names": _import_names(m.group("clause"))})
    for m in _JS_SIDE_IMPORT.finditer(text):
        imports.append({"spec": m.group("spec"), "line": index.line(m.start("spec")),
                        "kind": "static", "names": {}})
    for m in _JS_REEXPORT.finditer(text):
        imports.append({"spec": m.group("spec"), "line": index.line(m.start("spec")),
                        "kind": "reexport", "names": {}})
    for m in _JS_DYNAMIC.finditer(text):
        imports.append({"spec": m.group("spec"), "line": index.line(m.start("spec")),
                        "kind": "lazy", "names": {}})
    for m in _JS_REQUIRE.finditer(text):
        imports.append({"spec": m.group("spec"), "line": index.line(m.start("spec")),
                        "kind": "require", "names": {}})
    for m in _JS_GLOB.finditer(text):
        for pat in re.findall(r"""['"]([^'"\n]+)['"]""", m.group("arg")):
            imports.append({"spec": pat, "line": index.line(m.start()), "kind": "glob", "names": {}})

    defs: list[dict] = []
    params: dict[str, list[str]] = {}
    seen: set[tuple[str, int]] = set()
    language = "typescript" if rel_path.endswith((".ts", ".tsx")) else "javascript"
    for sym in extract_symbols(text, language):
        if sym.get("type") not in ("function", "class"):
            continue
        key = (sym["name"], sym["line"])
        if key in seen:
            continue
        seen.add(key)
        line_start = index._starts[sym["line"] - 1] if sym["line"] - 1 < len(index._starts) else 0
        end_off = _js_def_end(text, line_start, sym["type"])
        end = index.line(end_off) if end_off is not None else sym["line"]
        defs.append({"name": sym["name"], "qualname": sym["name"], "kind": sym["type"],
                     "line": sym["line"], "end": max(end, sym["line"]), "decorated": False, "doc": ""})
        if sym["type"] == "function":
            names = _js_params(text, line_start)
            if names:
                params.setdefault(sym["name"], names)
    defs.sort(key=lambda d: d["line"])

    consts: dict[str, str] = {}
    local_consts: list[list] = []
    for m in _JS_CONST.finditer(text):
        parsed = _js_url_expr(text, m.end(), want_end=True)
        if parsed is None:
            continue
        value, end = parsed
        rest = text[end:end + 40].lstrip(" \t")
        if rest and rest[0] not in ";\n,)":
            continue  # a call, an arrow function or an object: not a URL constant
        literal = re.sub(r"\$\{[^}]*\}", "", value)
        names = re.findall(r"\$\{([^}]*)\}", value)
        if not literal and not all(_URLISH_NAME.search(n) for n in names):
            continue
        if len(value) > 300:
            continue
        if m.group("indent"):
            # Only a block-level const: a let is reassigned further down.
            if text.startswith("const", m.start() + len(m.group("indent"))) and literal:
                local_consts.append([m.group(2), value, index.line(m.start(2))])
        else:
            consts.setdefault(m.group(2), value)

    api_calls: list[dict] = []
    for m in _JS_HTTP_CALL.finditer(text):
        if _in_js_comment(text, m.start()):
            continue
        start = m.end()
        raw = None
        if m.group("via") == "axios" and text.startswith("{", start):
            um = re.match(r"\{\s*url\s*:\s*", text[start:])
            if um:
                raw = _js_url_expr(text, start + um.end())
        else:
            raw = _js_url_expr(text, start)
        if raw:
            api_calls.append({"raw": raw, "line": index.line(m.start()), "via": m.group("via")})

    seen_calls = {c["line"] for c in api_calls}
    for m in _JS_URL_ARG_CALL.finditer(text):
        via = m.group("via")
        if via in _JS_KEYWORDS or via.split(".")[-1] in ("log", "warn", "error", "info", "debug", "t", "translate"):
            continue
        line = index.line(m.start())
        if line in seen_calls or _in_js_comment(text, m.start()):
            continue
        raw = _js_url_expr(text, m.end())
        if raw:
            api_calls.append({"raw": raw, "line": line, "via": via})

    i18n: list[list] = []
    for m in _JS_I18N.finditer(text):
        key = m.group(1) or m.group(2)
        if key and "." in key:
            i18n.append([key, index.line(m.start())])

    bound: set[str] = {local for imp in imports for local in imp["names"]}
    local_defs = {d["name"] for d in defs}
    known = bound | local_defs
    calls: list[list] = []
    literal_args: list[list] = []

    def _caller_at(line: int) -> str:
        best = ""
        for d in defs:
            if d["line"] <= line <= d["end"]:
                best = d["qualname"]
            elif d["line"] > line:
                break
        return best

    for m in _JS_CALL.finditer(text):
        name = m.group(1)
        head = name.split(".", 1)[0]
        if head in _JS_KEYWORDS or head not in known:
            continue
        line = index.line(m.start())
        if any(d["line"] == line and d["name"] == head for d in defs):
            continue  # the definition's own signature
        calls.append([line, _caller_at(line), name])
        args = _js_literal_args(text, m.end() - 1)
        if args:
            literal_args.append([name, args])
    for m in _JSX_ELEMENT.finditer(text):
        name = m.group(1)
        if name.split(".", 1)[0] in known:
            line = index.line(m.start())
            calls.append([line, _caller_at(line), name])

    return {
        "lang": "js",
        "error": None,
        "lines": text.count("\n") + 1,
        "doc": "",
        "imports": imports,
        "defs": defs,
        "consts": consts,
        "local_consts": local_consts,
        "api_calls": api_calls,
        "calls": calls,
        "params": params,
        "literal_args": literal_args,
        "i18n": i18n,
        "exports": set(_JS_EXPORT_NAME.findall(text)),
        "default_export": _default_export(text),
        "tokens": tokens_of(text),
    }


def _default_export(text: str) -> str:
    """The name a module exports as default ("ChatPage" for ``export default
    ChatPage`` or ``export default function ChatPage``), or ""."""
    m = _JS_DEFAULT_EXPORT.search(text)
    if not m or m.group(1) in ("function", "class", "async", "new"):
        return ""
    return m.group(1)


# ── Kotlin ──────────────────────────────────────────────────────────────────

_KT_KEYWORDS = frozenset("""
    if when for while do try catch finally else return throw fun class object interface init
    constructor super this where by in is as typealias val var import package companion data enum
    sealed override get set out vararg null true false break continue
""".split())
_KT_MODIFIERS = (r"(?:(?:public|private|internal|protected|open|abstract|final|override|suspend|inline|data|"
                 r"sealed|enum|annotation|inner|value|companion|const|lateinit|operator|infix|tailrec|"
                 r"external|actual|expect|noinline|crossinline)\s+)*")
_KT_DECL = re.compile(
    r"(?:^|(?<=[{;]))[ \t]*(?:@[\w.]+(?:\([^)\n]*\))?\s*)*" + _KT_MODIFIERS +
    r"(?P<kw>fun\s+interface|class|interface|object|fun|val|var|typealias)\b(?=(?P<rest>[^\n]*))", re.M)
_KT_IMPORT = re.compile(r"^[ \t]*import\s+([\w.`]+?)(\.\*)?(?:\s+as\s+(\w+))?[ \t]*;?[ \t]*$", re.M)
_KT_PACKAGE = re.compile(r"^[ \t]*package\s+([\w.]+)", re.M)
_KT_CALL = re.compile(r"(?<![\w$@])((?:[A-Za-z_]\w*\??\.)*)([A-Za-z_]\w*)\s*(?:<[^<>()\n{}]*>\s*)?[({]")
_KT_QUALIFIED = re.compile(r"(?<![\w.])([a-z]\w*(?:\.[a-z]\w*)+\.[A-Za-z_]\w*)")
_KT_IDENT = re.compile(r"[A-Za-z_]\w*")
_KT_CONTINUES = (".", "?.", "?:", "&&", "||", "+", "-", "*", "/", ":", ")", "]", "->", "=", "|", "&")
_NON_SPACE = re.compile(r"\S")
_KT_OPEN_ENDS = ("=", "(", "[", ",", ".", "+", "-", "*", "/", "&&", "||", "->", "{", ":", "?:", "<")


def _kt_mask(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    """``text`` with every comment and string body replaced by spaces (newlines
    kept, so offsets and lines stay true), and the KDoc blocks as
    (start, end, body)."""
    out = list(text)
    kdocs: list[tuple[int, int, str]] = []
    i, n = 0, len(text)

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        if c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif c == "/" and text.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth += 1
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            if text.startswith("/**", i):
                kdocs.append((i, j, text[i + 3:max(i + 3, j - 2)]))
            blank(i, j)
            i = j
        elif c == '"' and text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j < 0 else j + 3
            while j < n and text[j] == '"':
                j += 1
            blank(i + 3, max(i + 3, j - 3))
            i = j
        elif c == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 2 if text[j] == "\\" else 1
            blank(i + 1, min(j, n))
            i = j + 1
        elif c == "'":
            j = i + 1
            while j < n and text[j] not in "'\n":
                j += 2 if text[j] == "\\" else 1
            if j - i <= 8:
                blank(i + 1, min(j, n))
                i = j + 1
            else:
                i += 1
        else:
            i += 1
    return "".join(out), kdocs


def _kt_match_brace(code: str, open_at: int) -> int:
    """Offset just past the brace that closes the one at ``open_at``."""
    depth = 0
    for k in range(open_at, len(code)):
        ch = code[k]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return k + 1
    return len(code)


def _kt_statement_end(code: str, start: int) -> int:
    """Where the statement that runs on from ``start`` ends: the first newline
    outside brackets after which nothing continues it."""
    depth = 0
    k, n = start, len(code)
    while k < n:
        ch = code[k]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return k
        elif ch == "\n" and depth <= 0:
            before = code[code.rfind("\n", 0, k) + 1:k].rstrip()
            m = _NON_SPACE.search(code, k)
            after = code[m.start():m.start() + 3] if m else ""
            if not (before.endswith(_KT_OPEN_ENDS) or after.startswith(_KT_CONTINUES)):
                return k
        k += 1
    return n


def _kt_body(code: str, header_from: int) -> tuple[str, int, int]:
    """("block", body start, end), ("expr", eq, end) or ("none", end, end) for a
    declaration whose header starts at ``header_from``."""
    depth = 0
    k, n = header_from, len(code)
    while k < n:
        ch = code[k]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth <= 0 and ch == "{":
            return "block", k, _kt_match_brace(code, k)
        elif depth <= 0 and ch == "}":
            return "none", k, k
        elif depth <= 0 and ch == "=" and code[k + 1:k + 2] != "=" and code[k - 1:k] not in "!<>=":
            return "expr", k, _kt_statement_end(code, k + 1)
        elif depth <= 0 and ch == "\n":
            before = code[code.rfind("\n", 0, k) + 1:k].rstrip()
            m = _NON_SPACE.search(code, k)
            after = code[m.start():m.start() + 5] if m else ""
            if not (before.endswith(_KT_OPEN_ENDS) or after.startswith((":", ",", ")", "(", "{", "=", "where", "->"))):
                return "none", k, k
        k += 1
    return "none", n, n


def _kt_name(kw: str, rest: str) -> str:
    """The declared name from the text after the keyword."""
    r = rest.strip()
    if kw == "fun":
        if r.startswith("<"):
            depth = 0
            for k, ch in enumerate(r):
                depth += ch == "<"
                depth -= ch == ">"
                if depth == 0:
                    r = r[k + 1:].strip()
                    break
        head = re.split(r"[(=:{]", r, maxsplit=1)[0]
        head = re.sub(r"<[^<>]*>", "", head).strip()
        name = head.rsplit(".", 1)[-1].strip("` ")
        return name if re.fullmatch(r"[A-Za-z_]\w*", name) else ""
    m = re.match(r"`?([A-Za-z_]\w*)`?", r)
    return m.group(1) if m else ""


def kotlin_facts_from_text(text: str, rel_path: str = "") -> dict:
    """Facts for Kotlin source ``text``."""
    code, kdocs = _kt_mask(text)
    index = _LineIndex(text)
    pm = _KT_PACKAGE.search(code)
    package = pm.group(1) if pm else ""
    imports = [{"name": m.group(1).replace("`", ""), "alias": m.group(3) or "", "line": index.line(m.start(1)),
                "star": bool(m.group(2))} for m in _KT_IMPORT.finditer(code)]

    kdoc_ends: list[int] = []
    kdoc_first: list[str] = []
    for _start, end, body in kdocs:
        first = ""
        for ln in body.splitlines():
            ln = ln.strip().lstrip("*").strip()
            if ln:
                first = ln
                break
        kdoc_ends.append(end)
        kdoc_first.append(first)

    def doc_before(off: int) -> str:
        """First line of the KDoc that sits right above the declaration at
        ``off``, with only annotation lines or blank lines between them."""
        line_start = code.rfind("\n", 0, off) + 1
        k = bisect.bisect_right(kdoc_ends, line_start) - 1
        if k < 0:
            return ""
        gap = code[kdoc_ends[k]:line_start]
        if all(not ln.strip() or ln.strip().startswith("@") for ln in gap.split("\n")):
            return kdoc_first[k]
        return ""

    raw: list[dict] = []
    for m in _KT_DECL.finditer(code):
        kw = re.sub(r"\s+", " ", m.group("kw"))
        rest = m.group("rest")
        line_prefix = code[m.start():m.start("kw")]
        if kw == "object" and "companion" in line_prefix:
            name = _kt_name("class", rest) or "Companion"
        elif kw == "object" and not rest.strip()[:1].isalpha() and not rest.strip().startswith("`"):
            continue  # an object expression: object : Callback { ... }
        else:
            name = _kt_name("fun" if kw == "fun" else "class", rest)
        if not name:
            continue
        kind = {"fun": "function", "val": "property", "var": "property", "typealias": "type",
                "fun interface": "interface"}.get(kw, kw)
        named = re.search(r"(?<![\w.])`?" + re.escape(name) + r"\b", rest)
        name_at = m.start("rest") + named.start() if named else m.start("rest")
        shape, body_at, end_off = _kt_body(code, name_at + (len(name) if named else 0))
        raw.append({"name": name, "kind": kind, "start": m.start("kw"), "name_at": name_at,
                    "shape": shape, "body_at": body_at, "end_off": end_off,
                    "line": index.line(m.start("kw")), "end": index.line(max(end_off - 1, m.start("kw"))),
                    "doc": doc_before(m.start())})

    containers = [d for d in raw if d["kind"] in ("class", "interface", "object") and d["shape"] == "block"]
    functions = [d for d in raw if d["kind"] == "function" and d["shape"] in ("block", "expr")]
    defs: list[dict] = []
    top: list[str] = []
    # Functions declared inside a function: their calls stay unresolved rather
    # than land on a same-named function elsewhere in the package.
    local_funs: list[tuple[str, int, int]] = []
    for d in raw:
        at = d["start"]
        if any(o is not d and o["start"] < at < o["body_at"] for o in raw):
            continue  # a parameter of a constructor or a function: val x: Int = 1
        host = [f for f in functions if f is not d and f["body_at"] < at < f["end_off"]]
        if host:
            if d["kind"] == "function":
                inner = max(host, key=lambda f: f["body_at"])
                local_funs.append((d["name"], inner["body_at"], inner["end_off"]))
            continue  # local to a function body
        outer = [c for c in containers if c is not d and c["body_at"] < at < c["end_off"]]
        outer.sort(key=lambda c: c["body_at"])
        if d["kind"] == "property" and outer:
            continue  # members' properties are left out; top-level ones are exported names
        qual = ".".join([c["name"] for c in outer] + [d["name"]])
        defs.append({"name": d["name"], "qualname": qual, "kind": d["kind"], "line": d["line"],
                     "end": max(d["end"], d["line"]), "decorated": False, "doc": d["doc"]})
        if not outer:
            top.append(d["name"])
    defs.sort(key=lambda x: x["line"])
    decl_at = {d["name_at"] for d in raw}

    callable_defs = [d for d in defs if d["kind"] in ("function", "class", "object", "interface")]

    def caller_at(line: int) -> str:
        best, best_span = "", None
        for d in callable_defs:
            if d["line"] <= line <= d["end"]:
                span = d["end"] - d["line"]
                if best_span is None or span <= best_span:
                    best, best_span = d["qualname"], span
        return best

    calls: list[list] = []
    for m in _KT_CALL.finditer(code):
        name = m.group(2)
        if name in _KT_KEYWORDS or m.start(2) in decl_at:
            continue
        chain = m.group(1).replace("?.", ".")
        head = chain.split(".", 1)[0] if chain else name
        if head in _KT_KEYWORDS and head not in ("this", "super"):
            continue
        callee = chain + name
        if not chain and m.start() > 0 and code[m.start() - 1] == ".":
            callee = "?." + name
        elif not chain and any(n == name and a < m.start() < b for n, a, b in local_funs):
            callee = "?." + name
        if callee.startswith("this."):
            callee = callee[len("this."):]
        line = index.line(m.start(2))
        calls.append([line, caller_at(line), callee])

    body = code
    for m in _KT_IMPORT.finditer(code):
        body = body[:m.start()] + " " * (m.end() - m.start()) + body[m.end():]
    if pm:
        body = body[:pm.start()] + " " * (pm.end() - pm.start()) + body[pm.end():]
    qualified = [[m.group(1), index.line(m.start(1))] for m in _KT_QUALIFIED.finditer(body)][:400]

    idents: dict[str, int] = {}
    for m in _KT_IDENT.finditer(body):
        if m.group(0) not in idents:
            idents[m.group(0)] = index.line(m.start())
    first_doc = next((d["doc"] for d in defs if d["doc"] and d["qualname"] == d["name"]), "")
    return {
        "lang": "kt",
        "error": None,
        "lines": text.count("\n") + 1,
        "doc": first_doc,
        "package": package,
        "imports": imports,
        "defs": defs,
        "top": top,
        "calls": calls,
        "idents": idents,
        "qualified": qualified,
        "exports": set(top),
        "tokens": tokens_of(text),
    }


# ── Cache ───────────────────────────────────────────────────────────────────

_cache: dict[str, tuple[int, int, dict]] = {}
_cache_lock = threading.Lock()
_stats = {"hits": 0, "misses": 0}


def file_facts(path: Path, rel_path: str = "") -> dict | None:
    """Facts for one file, from the cache when the file has not changed since
    it was last read. None for a file of another language or one that cannot
    be read."""
    suffix = path.suffix.lower()
    if suffix not in PY_SUFFIXES and suffix not in JS_SUFFIXES and suffix not in KT_SUFFIXES:
        return None
    key = str(path)
    try:
        st = os.stat(key)
    except OSError:
        return None
    with _cache_lock:
        cached = _cache.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            _stats["hits"] += 1
            return cached[2]
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    if suffix in PY_SUFFIXES:
        facts = python_facts_from_text(text)
    elif suffix in KT_SUFFIXES:
        facts = kotlin_facts_from_text(text, rel_path or path.name)
    else:
        facts = js_facts_from_text(text, rel_path or path.name)
    with _cache_lock:
        _cache[key] = (st.st_mtime_ns, st.st_size, facts)
        _stats["misses"] += 1
    return facts


def cache_stats() -> dict:
    with _cache_lock:
        return {"files": len(_cache), **_stats}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _stats["hits"] = _stats["misses"] = 0
