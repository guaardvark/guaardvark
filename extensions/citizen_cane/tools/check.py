#!/usr/bin/env python3
"""Check every style, the example edits, the license ledger, the imports and the version. Exit 1 on any error.

    python3 tools/check.py            development check ("review" rows warn)
    python3 tools/check.py --release  every asset a style uses must be ship = yes

Every third-party module a Python file here imports needs a ledger row that lists it under
"imports", and extension.json and plugin/plugin.json must carry the same version.
"""
import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cane.edit import check_edit  # noqa: E402
from cane.ledger import check_ledger, load_ledger  # noqa: E402
from cane.style import (ROOT, STYLES_DIR, Problem, check_catalog, check_style, load_catalog, load_style,  # noqa: E402
                        referenced_assets, style_files)

# Folders never read for imports, on top of hidden ones and the folders .gitignore names.
SKIP_DIRS = {"__pycache__", "node_modules"}


def _skipped_dirs(root: Path) -> Set[str]:
    """Top-level folders .gitignore keeps out of the repository: render output, environments, working notes."""
    names = set()
    ignore = root / ".gitignore"
    if ignore.is_file():
        for line in ignore.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.endswith("/") and not line.startswith(("#", "!")) and "*" not in line:
                names.add(line.strip("/"))
    return names


def python_files(root: Path = ROOT) -> List[Path]:
    ignored = _skipped_dirs(root)
    found = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        parts = rel.parts[:-1]
        if any(part.startswith(".") or part in SKIP_DIRS for part in parts):
            continue
        if any("/".join(parts[:n]) in ignored for n in range(1, len(parts) + 1)):
            continue
        found.append(path)
    return found


def third_party_imports(root: Path = ROOT, unreadable: Optional[List[Problem]] = None) -> Dict[str, List[str]]:
    """Module name -> the files that import it, for every import that is neither the standard library nor the pack.

    A file that does not parse is added to `unreadable` instead of being passed over.
    """
    own = {p.stem if p.is_file() else p.name for p in root.iterdir() if p.is_dir() or p.suffix == ".py"}
    found: Dict[str, List[str]] = {}
    for path in python_files(root):
        rel = path.relative_to(root).as_posix()
        beside = {p.stem if p.is_file() else p.name for p in path.parent.iterdir() if p.is_dir() or p.suffix == ".py"}
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as exc:
            if unreadable is not None:
                unreadable.append(Problem(rel, f"cannot be read for imports: {exc.msg}, line {exc.lineno}"))
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top in sys.stdlib_module_names or top in own or top in beside:
                    continue
                if rel not in found.setdefault(top, []):
                    found[top].append(rel)
    return found


def check_imports(rows: List[Dict[str, Any]], root: Path = ROOT) -> List[Problem]:
    listed = {name for row in rows for name in row.get("imports") or []}
    problems: List[Problem] = []
    for module, files in sorted(third_party_imports(root, problems).items()):
        if module not in listed:
            shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
            problems.append(Problem("ledger", f"'{module}' is imported by {shown} but no ledger row lists it under \"imports\""))
    return problems


def check_versions(root: Path = ROOT) -> List[Problem]:
    versions = {}
    for rel in ("extension.json", "plugin/plugin.json"):
        try:
            versions[rel] = json.loads((root / rel).read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError) as exc:
            return [Problem(rel, f"cannot read the version: {exc}")]
        if not versions[rel]:
            return [Problem(rel, "has no version")]
    if len(set(versions.values())) > 1:
        both = " and ".join(f"{rel} says {v}" for rel, v in versions.items())
        return [Problem("version", f"{both}; they must be the same")]
    return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", action="store_true")
    args = ap.parse_args()

    catalog = load_catalog()
    problems, used = check_catalog(catalog), []
    files = style_files()
    for path in files:
        style = load_style(path)
        problems += check_style(style, name=path.name, catalog=catalog)
        used += referenced_assets(style)
    rows = load_ledger()
    problems += check_ledger(rows, used, release=args.release)
    problems += check_imports(rows)
    problems += check_versions()
    edits = sorted((ROOT / "examples").glob("*.edit.json"))
    for path in edits:
        edit = json.loads(path.read_text(encoding="utf-8"))
        style_path = STYLES_DIR / f"{edit.get('style')}.json"
        if not style_path.is_file():
            problems.append(Problem(f"{path.name}:style", f"no style '{edit.get('style')}'"))
            continue
        # The footage is generated (tools/sample.py), so the files are not required here.
        problems += check_edit(edit, load_style(style_path), name=path.name)

    for p in problems:
        print(p)
    errors = sum(p.severity == "error" for p in problems)
    warnings = len(problems) - errors
    print(f"{len(files)} style(s), {len(edits)} example edit(s), {errors} error(s), {warnings} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
