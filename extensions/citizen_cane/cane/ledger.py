"""The licence ledger: one row per asset, dependency and outside tool.

Every file under assets/ needs a row whose sha256 matches the file, so a
swapped font or sound can't ride along under an old row. Licence files a row
names must exist. In release mode every asset a style uses must be marked
ship = "yes"; "review" rows are reported as warnings until then.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List

from .style import ASSETS_DIR, ROOT, Problem

LEDGER_PATH = ROOT / "ledger" / "ledger.json"
SHIP_VALUES = {"yes", "no", "review", "separate-program", "not-bundled"}
LICENCE_FILES_ARE_ASSETS = {".txt", ".md"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_ledger(path: Path = LEDGER_PATH) -> List[Dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["rows"]


def check_ledger(rows: List[Dict[str, Any]], used_assets: Iterable[str], *, release: bool = False,
                 assets_dir: Path = ASSETS_DIR) -> List[Problem]:
    problems: List[Problem] = []
    by_path: Dict[str, Dict[str, Any]] = {}
    for i, row in enumerate(rows):
        where = f"ledger:{row.get('id', i)}"
        for key in ("id", "kind", "licence", "source", "ship"):
            if not row.get(key):
                problems.append(Problem(where, f"missing '{key}'"))
        if row.get("ship") not in SHIP_VALUES:
            problems.append(Problem(where, f"ship must be one of {sorted(SHIP_VALUES)}"))
        lic = row.get("licence_file")
        if lic and not (assets_dir / lic).is_file():
            problems.append(Problem(where, f"licence file assets/{lic} does not exist"))
        if row.get("path"):
            by_path[row["path"]] = row
            f = assets_dir / row["path"]
            if not f.is_file():
                problems.append(Problem(where, f"assets/{row['path']} does not exist"))
            elif row.get("sha256") != sha256(f):
                problems.append(Problem(where, f"sha256 of assets/{row['path']} does not match the row"))

    licence_paths = {r["licence_file"] for r in rows if r.get("licence_file")}
    for f in sorted(p for p in assets_dir.rglob("*") if p.is_file()):
        rel = f.relative_to(assets_dir).as_posix()
        if rel in by_path or rel in licence_paths:
            continue
        problems.append(Problem("ledger", f"assets/{rel} has no ledger row"))

    for rel in sorted(set(used_assets)):
        row = by_path.get(rel)
        if row is None:
            continue  # reported above, or the style check reports a missing file
        if row.get("ship") != "yes":
            sev = "error" if release else "warning"
            problems.append(Problem(f"ledger:{row['id']}", f"used by a style but ship = {row.get('ship')} (see the row's note)", sev))
    return problems
