"""The files one map is built from, their facts, and how their imports resolve.

A Corpus is built once per map and handed to every analyzer, so the tree is
listed once and each file is read at most once (facts.file_facts caches the
rest across maps). It owns the rules for:

  * which files are surveyed (core.source_files: what git lists, minus the
    always-skipped folders) and which of them are tests;
  * a node id per module: the dotted name for Python
    ("backend.services.chat_turn"), the relative path for JavaScript
    ("frontend/src/pages/ChatPage.jsx") and Kotlin;
  * which files a script or manifest starts (``entry_points``): a plugin's
    start.sh running ``uvicorn service.app:app`` or ``python3 -m
    plugins.x.service.app``, a .py path in a script or plugin.json, a worker
    script a Python module runs by path;
  * where an import lands. Python imports resolve against the repository
    root and, for a file inside one, the folder that is its own import root:
    each plugins/<name>/ (whose code imports ``service.x`` and ``core.x``)
    and any folder holding its own packaging file (cli/ ships ``llx``).
    Relative imports resolve from the file's package. JavaScript resolves
    relative specifiers, index files, the bundler's ``@/`` alias for
    frontend/src, and import.meta.glob patterns. Kotlin imports a name: it
    resolves to the file of that package declaring it, and a file also uses
    the names of its own package without importing them.
"""
from __future__ import annotations

import fnmatch
import posixpath
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from backend.utils import import_resolution

from . import facts as facts_mod
from .core import source_files

CODE_SUFFIXES = facts_mod.PY_SUFFIXES + facts_mod.JS_SUFFIXES + facts_mod.KT_SUFFIXES
PACKAGING_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "MANIFEST.in")


class _Doc(NamedTuple):
    path: str
    filename: str


class Edge(NamedTuple):
    src: str      # relative path of the importing file
    dst: str      # relative path of the imported file
    kind: str     # "top", "lazy", "type"
    line: int


def module_name(rel: str) -> str:
    """backend/services/foo.py -> backend.services.foo (package __init__ -> package)."""
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def is_test_path(rel: str) -> bool:
    """Test code in any language: tests/ and __tests__/ folders, test_*.py,
    *_test.py, conftest.py, *.test.js(x), *.spec.js(x), frontend/src/test/, and
    Kotlin's src/test/ and src/androidTest/ source sets."""
    parts = rel.split("/")
    name = parts[-1]
    if any(p in ("tests", "test", "__tests__", "__mocks__", "e2e", "androidTest", "testFixtures") for p in parts[:-1]):
        return True
    if name.endswith(".py"):
        return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    return ".test." in name or ".spec." in name


def node_id(rel: str) -> str:
    return module_name(rel) if rel.endswith(".py") else rel


@dataclass
class Corpus:
    root: Path
    files: list[str]                               # code files, relative POSIX paths, sorted
    facts: dict[str, dict] = field(default_factory=dict)
    path_lookup: dict[str, str] = field(default_factory=dict)
    module_lookup: dict[str, str] = field(default_factory=dict)
    import_roots: dict[str, dict[str, str]] = field(default_factory=dict)
    js_aliases: dict[str, str] = field(default_factory=dict)
    all_files: list[str] = field(default_factory=list)  # every surveyed file, any type
    _edges: list[Edge] | None = None
    _bindings: dict[str, dict] | None = None
    _entries: dict[str, list[str]] | None = None
    _by_basename: dict[str, list[str]] | None = None
    _kt_packages: dict[str, dict[str, list[str]]] | None = None

    # -- construction --------------------------------------------------------
    @classmethod
    def build(cls, root: Path, extra_excludes: frozenset[str] = frozenset()) -> "Corpus":
        root = Path(root).resolve()
        listed = source_files(root, extra_excludes)
        all_rel = [p.relative_to(root).as_posix() for p in listed]
        code = [r for r in all_rel if r.lower().endswith(CODE_SUFFIXES)]
        corpus = cls(root=root, files=code, all_files=all_rel)
        for rel in code:
            f = facts_mod.file_facts(root / rel, rel)
            if f is not None:
                corpus.facts[rel] = f
        corpus.files = [r for r in code if r in corpus.facts]
        docs = [_Doc(r, PurePosixPath(r).name) for r in corpus.files]
        corpus.path_lookup, corpus.module_lookup = import_resolution.lookups(
            docs, lambda d: d.path, CODE_SUFFIXES)
        corpus._build_import_roots(all_rel)
        if (root / "frontend" / "src").is_dir():
            corpus.js_aliases = {"@/": "frontend/src/"}
        return corpus

    def _build_import_roots(self, all_rel: list[str]) -> None:
        roots: set[str] = set()
        for rel in self.files:
            parts = rel.split("/")
            if len(parts) >= 3 and parts[0] == "plugins" and rel.endswith(".py"):
                roots.add(f"plugins/{parts[1]}")
        for rel in all_rel:
            p = PurePosixPath(rel)
            if p.name in PACKAGING_FILES and len(p.parts) > 1:
                roots.add(str(p.parent))
        for r in sorted(roots):
            prefix = r + "/"
            docs = [_Doc(f, PurePosixPath(f).name) for f in self.files
                    if f.startswith(prefix) and f.endswith(".py")]
            if not docs:
                continue
            _, lookup = import_resolution.lookups(
                docs, lambda d, prefix=prefix: d.path[len(prefix):], facts_mod.PY_SUFFIXES)
            self.import_roots[r] = lookup

    # -- classification ------------------------------------------------------
    @staticmethod
    def is_test(rel: str) -> bool:
        return is_test_path(rel)

    def python_files(self) -> list[str]:
        return [r for r in self.files if r.endswith(".py")]

    def js_files(self) -> list[str]:
        return [r for r in self.files if r.lower().endswith(facts_mod.JS_SUFFIXES)]

    def kotlin_files(self) -> list[str]:
        return [r for r in self.files if r.lower().endswith(facts_mod.KT_SUFFIXES)]

    # -- Kotlin declarations --------------------------------------------------
    def kotlin_packages(self) -> dict[str, dict[str, list[str]]]:
        """{package: {top-level name: [files declaring it]}}. Kotlin imports a
        name, not a file, and a file sees its own package's names unimported."""
        if self._kt_packages is None:
            out: dict[str, dict[str, list[str]]] = {}
            for rel in self.kotlin_files():
                f = self.facts[rel]
                names = out.setdefault(f.get("package") or "", {})
                for name in f.get("top") or ():
                    names.setdefault(name, []).append(rel)
            self._kt_packages = out
        return self._kt_packages

    def resolve_kotlin(self, dotted: str) -> tuple[str | None, str]:
        """(file, name) for an imported or fully qualified Kotlin name: the
        file of package ``a.b`` declaring ``C`` for "a.b.C", or for "a.b.C.D"
        (a member of C). (None, "") when it is not declared in the tree."""
        packages = self.kotlin_packages()
        parts = dotted.split(".")
        for cut in range(len(parts) - 1, 0, -1):
            names = packages.get(".".join(parts[:cut]))
            if names is None:
                continue
            files = names.get(parts[cut]) or []
            return (files[0] if len(files) == 1 else (sorted(files, key=is_test_path)[0] if files else None)), parts[cut]
        return None, ""

    def roots_for(self, rel: str) -> list[str]:
        """Import roots containing ``rel``, most specific first."""
        return sorted((r for r in self.import_roots if rel.startswith(r + "/")), key=len, reverse=True)

    # -- resolution ----------------------------------------------------------
    def resolve_python(self, rel: str, level: int, module: str) -> str | None:
        """The file a Python import in ``rel`` lands on, or None when external."""
        if level:
            return import_resolution.resolve_python_import(rel, level, module, self.module_lookup)
        for r in self.roots_for(rel):
            hit = _exact_or_prefix(module, self.import_roots[r])
            if hit:
                return hit
        hit = import_resolution.resolve_python_import(rel, 0, module, self.module_lookup)
        return hit or self._bare_sibling(rel, module)

    def _bare_sibling(self, rel: str, module: str) -> str | None:
        """``import helper`` in a file that edits sys.path: the helper.py next
        to it, else the only file of that name in the tree. Without the
        sys.path edit a bare name is an installed package, not ours."""
        if "." in module or not module:
            return None
        scopes = (self.facts.get(rel) or {}).get("scopes") or {}
        if not any("sys.path" in scope.get("attrs", ()) for scope in scopes.values()):
            return None
        sibling = posixpath.join(posixpath.dirname(rel), module + ".py")
        if sibling in self.facts:
            return sibling
        if self._by_basename is None:
            self._by_basename = {}
            for other in self.python_files():
                self._by_basename.setdefault(PurePosixPath(other).name, []).append(other)
        named = self._by_basename.get(module + ".py") or []
        return named[0] if len(named) == 1 and not is_test_path(named[0]) else None

    def _python_module_exact(self, rel: str, level: int, dotted: str) -> str | None:
        """The file for exactly ``dotted`` (no prefix fallback), or None."""
        target = import_resolution.python_import_target(rel, level, dotted)
        if not level:
            for r in self.roots_for(rel):
                hit = self.import_roots[r].get(target)
                if hit:
                    return hit
        return self.module_lookup.get(target)

    def resolve_js(self, rel: str, spec: str) -> str | None:
        if not (spec.startswith(".") or spec.startswith("/") or any(spec.startswith(a) for a in self.js_aliases)):
            return None
        return import_resolution.resolve_js_import(rel, spec, self.path_lookup, self.module_lookup,
                                                   self.js_aliases)

    def resolve_js_glob(self, rel: str, pattern: str) -> list[str]:
        for prefix, folder in self.js_aliases.items():
            if pattern.startswith(prefix):
                pattern = folder + pattern[len(prefix):]
                break
        else:
            if pattern.startswith("."):
                pattern = posixpath.normpath(str(PurePosixPath(rel).parent / pattern))
        return [f for f in self.files if fnmatch.fnmatchcase(f, pattern)]

    # -- edges ---------------------------------------------------------------
    def edges(self) -> list[Edge]:
        """Every resolved in-repository import, one per (src, dst, kind, line)."""
        if self._edges is not None:
            return self._edges
        out: list[Edge] = []
        seen: set[tuple] = set()

        def add(src: str, dst: str | None, kind: str, line: int) -> None:
            if not dst or dst == src:
                return
            key = (src, dst, kind)
            if key in seen:
                return
            seen.add(key)
            out.append(Edge(src, dst, kind, line))

        for rel in self.files:
            f = self.facts[rel]
            if f["lang"] == "py":
                for imp in f["imports"]:
                    kind = imp["scope"]
                    if imp.get("prefix"):
                        for other in self.python_files():
                            if module_name(other).startswith(imp["module"]):
                                add(rel, other, kind, imp["line"])
                        continue
                    if imp["names"] is None:
                        add(rel, self.resolve_python(rel, imp["level"], imp["module"]), kind, imp["line"])
                        continue
                    package = self.resolve_python(rel, imp["level"], imp["module"]) if (
                        imp["module"] or imp["level"]) else None
                    for name, _as in imp["names"]:
                        if name == "*":
                            add(rel, package, kind, imp["line"])
                            continue
                        dotted = f"{imp['module']}.{name}" if imp["module"] else name
                        sub = self._python_module_exact(rel, imp["level"], dotted)
                        add(rel, sub or package, kind, imp["line"])
                # A string naming one of our modules ("commands.chat" in a
                # loader's list) is an import made by name when it runs. Tests
                # name modules in assertions and patch targets, so theirs are not.
                for dotted, line in ({} if is_test_path(rel) else (f.get("dotted") or {})).items():
                    target = self._python_module_exact(rel, 0, dotted)
                    if target and target != rel:
                        add(rel, target, "lazy", line)
            elif f["lang"] == "kt":
                for target, _name, line in self._kotlin_refs(rel):
                    add(rel, target, "top", line)
            else:
                for imp in f["imports"]:
                    if imp["kind"] == "glob":
                        for target in self.resolve_js_glob(rel, imp["spec"]):
                            add(rel, target, "lazy", imp["line"])
                        continue
                    kind = "lazy" if imp["kind"] == "lazy" else "top"
                    add(rel, self.resolve_js(rel, imp["spec"]), kind, imp["line"])
        self._edges = out
        return out

    # -- entry points --------------------------------------------------------
    _ENTRY_SOURCES = (".sh", ".bash", ".service", "plugin.json", "Procfile", "Dockerfile", ".yml", ".yaml", ".toml")
    _NOT_TARGETS = frozenset({"uvicorn", "gunicorn", "pip", "pytest", "venv", "http.server", "celery",
                              "flask", "playwright", "json.tool", "unittest", "ensurepip", "torch.utils"})

    def entry_points(self) -> dict[str, list[str]]:
        """{file: [scripts, manifests and Python modules that start it]}; an
        Android manifest starts the activities, services and receivers it
        names, and a Python module starts a script it names by path: a
        sibling through ``Path(__file__).with_name("x.py")``, or
        ``<dir> / "scripts" / "x.py"``. A ComfyUI model-paths file starts
        every Python file of a folder it names under ``custom_nodes:``, which
        ComfyUI loads as nodes at its own start."""
        import re as _re

        if self._entries is not None:
            return self._entries
        out: dict[str, list[str]] = {}
        py = set(self.python_files())
        for src in self.all_files:
            name = PurePosixPath(src).name
            if not (src.endswith(self._ENTRY_SOURCES) or name in ("Procfile", "Dockerfile")):
                continue
            try:
                text = (self.root / src).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if len(text) > 400_000:
                continue
            base_dirs = [str(PurePosixPath(src).parent)]
            parts = src.split("/")
            if len(parts) >= 2 and parts[0] == "plugins":
                base_dirs.append(f"plugins/{parts[1]}")
            base_dirs.append("")
            targets: set[str] = set()
            modules = [m.group(1) for m in _re.finditer(r"\buvicorn\s+([A-Za-z_][\w.]*):", text)]
            modules += [m.group(1) for m in _re.finditer(r"\s-m\s+([A-Za-z_][\w.]*)", text)]
            for module in modules:
                if module in self._NOT_TARGETS:
                    continue
                for base in base_dirs:
                    cand = (base.replace("/", ".") + "." if base else "") + module
                    hit = self.module_lookup.get(cand)
                    if hit in py:
                        targets.add(hit)
                        break
            for m in _re.finditer(r"([\w-]+(?:/[\w-]+)*\.py)\b", text):
                tail = m.group(1)
                for base in base_dirs:
                    cand = posixpath.normpath(posixpath.join(base, tail)) if base else tail
                    if cand in py:
                        targets.add(cand)
                        break
            if src.endswith((".yml", ".yaml")):
                for m in _re.finditer(r"(?m)^\s*custom_nodes:\s*[\"']?([\w./-]+?)[\"']?\s*(?:#.*)?$", text):
                    folder = posixpath.normpath(posixpath.join(str(PurePosixPath(src).parent), m.group(1)))
                    targets.update(f for f in py if str(PurePosixPath(f).parent) == folder)
            for t in targets:
                if t != src:
                    out.setdefault(t, []).append(src)
        # A script run as a subprocess has no importer; the module that starts
        # it names it by path. Tests are skipped as sources, as they are for
        # dormancy: a script only a test starts is still unused.
        scripts: dict[str, list[str]] = {}
        for rel in py:
            if "/scripts/" in rel:
                scripts.setdefault(PurePosixPath(rel).name, []).append(rel)
        for src in self.python_files():
            if self.is_test(src):
                continue
            try:
                text = (self.root / src).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if len(text) > 400_000:
                continue
            targets = set()
            for m in _re.finditer(r"""with_name\(\s*["']([\w-]+\.py)["']\s*\)""", text):
                cand = posixpath.normpath(posixpath.join(str(PurePosixPath(src).parent), m.group(1)))
                if cand in py:
                    targets.add(cand)
            for m in _re.finditer(r"""["']scripts["']\s*/\s*["']([\w-]+\.py)["']""", text):
                hits = scripts.get(m.group(1), ())
                if len(hits) == 1:
                    targets.add(hits[0])
            for t in sorted(targets):
                if t != src:
                    out.setdefault(t, []).append(src)
        for src in self.all_files:
            if PurePosixPath(src).name != "AndroidManifest.xml":
                continue
            try:
                text = (self.root / src).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            # The app module the manifest belongs to: everything above its src/.
            module = src.split("/src/", 1)[0] + "/" if "/src/" in src else ""
            for m in _re.finditer(r'android:name="\.?([\w.]+)"', text):
                simple = m.group(1).rsplit(".", 1)[-1]
                for rel in self.kotlin_files():
                    if rel.startswith(module) and simple in (self.facts[rel].get("top") or ()):
                        out.setdefault(rel, []).append(src)
        self._entries = out
        return out

    # -- name bindings (for the call graph) ----------------------------------
    def bindings(self, rel: str) -> dict[str, tuple[str, str]]:
        """{local name: (file, symbol)} for what ``rel`` imports; symbol is ""
        when the name is bound to a module itself."""
        if self._bindings is None:
            self._bindings = {}
        if rel in self._bindings:
            return self._bindings[rel]
        out: dict[str, tuple[str, str]] = {}
        f = self.facts.get(rel) or {}
        if f.get("lang") == "py":
            for imp in f.get("imports", []):
                if imp.get("dynamic"):
                    continue  # binds no name
                if imp["names"] is None:
                    module = imp["module"]
                    if imp["alias"]:
                        target = self._python_module_exact(rel, 0, module) or self._bare_sibling(rel, module)
                        if target:
                            out[imp["alias"]] = (target, "")
                    else:
                        head = module.split(".", 1)[0]
                        target = self._python_module_exact(rel, 0, head) or self._bare_sibling(rel, head)
                        if target:
                            out[head] = (target, "")
                    continue
                for name, asname in imp["names"]:
                    if name == "*":
                        continue
                    local = asname or name
                    dotted = f"{imp['module']}.{name}" if imp["module"] else name
                    sub = self._python_module_exact(rel, imp["level"], dotted)
                    if sub:
                        out[local] = (sub, "")
                        continue
                    package = self.resolve_python(rel, imp["level"], imp["module"])
                    if package:
                        out[local] = (package, name)
        elif f.get("lang") == "kt":
            for target, name, _line in self._kotlin_refs(rel, with_star=False):
                out.setdefault(name, (target, name))
            for imp in f.get("imports", []):
                if imp["alias"] and not imp["star"]:
                    target, name = self.resolve_kotlin(imp["name"])
                    if target:
                        out[imp["alias"]] = (target, name)
        elif f.get("lang") == "js":
            for imp in f.get("imports", []):
                target = self.resolve_js(rel, imp["spec"]) if imp["kind"] != "glob" else None
                if not target:
                    continue
                for local, exported in imp["names"].items():
                    out[local] = (target, "" if exported == "*" else exported)
        self._bindings[rel] = out
        return out


    def _kotlin_refs(self, rel: str, with_star: bool = True) -> list[tuple[str, str, int]]:
        """[(file, name, line)] for what a Kotlin file uses from other files of
        the tree: its imports (a star import names every file of the package
        when ``with_star``, else only those whose names the file uses), names
        of its own package it uses unimported, and fully qualified names."""
        f = self.facts[rel]
        packages = self.kotlin_packages()
        idents = f.get("idents") or {}
        out: list[tuple[str, str, int]] = []
        for imp in f.get("imports", []):
            if imp["star"]:
                for name, files in (packages.get(imp["name"]) or {}).items():
                    if with_star or name in idents:
                        out.extend((t, name, imp["line"]) for t in files if t != rel)
                continue
            target, name = self.resolve_kotlin(imp["name"])
            if target and target != rel:
                out.append((target, name, imp["line"]))
        own = packages.get(f.get("package") or "") or {}
        mine = set(f.get("top") or ())
        for name, files in own.items():
            if name in idents and name not in mine:
                out.extend((t, name, idents[name]) for t in files if t != rel)
        for dotted, line in f.get("qualified", []):
            target, name = self.resolve_kotlin(dotted)
            if target and target != rel:
                out.append((target, name, line))
        return out


def _exact_or_prefix(module: str, lookup: dict[str, str]) -> str | None:
    pieces = module.split(".")
    for end in range(len(pieces), 0, -1):
        hit = lookup.get(".".join(pieces[:end]))
        if hit:
            return hit
    return None
