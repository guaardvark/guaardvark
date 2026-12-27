"""Load and check gx.style/1 files.

check_style() returns a list of Problem; an empty list means the style is
usable. Schema errors come first, then the checks a schema can't express:
shares that must sum to 1, moves that must exist in the catalog, files that
must exist under assets/, and an export default that must name a preset.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema" / "gx.style-1.schema.json"
CATALOG_PATH = ROOT / "moves" / "catalog.json"
STYLES_DIR = ROOT / "styles"
ASSETS_DIR = ROOT / "assets"

SCHEMA_ID = "gx.style/1"


@dataclass(frozen=True)
class Problem:
    where: str
    message: str
    severity: str = "error"  # "error" fails the check; "warning" is reported only

    def __str__(self) -> str:
        return f"{self.severity}: {self.where}: {self.message}"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_catalog(path: Path = CATALOG_PATH) -> Dict[str, Dict[str, Any]]:
    return _load_json(path)["moves"]


MOVE_STATUSES = {"editor-builtin", "script", "ported", "planned"}


def check_catalog(catalog: Dict[str, Dict[str, Any]], root: Path = ROOT) -> List[Problem]:
    """Every status is known, and every ported move names a function that exists.
    Read with ast, so the check runs without the render dependencies installed."""
    import ast

    problems: List[Problem] = []
    defined: Dict[str, set] = {}
    for name, entry in catalog.items():
        where = f"catalog:{name}"
        if entry.get("status") not in MOVE_STATUSES:
            problems.append(Problem(where, f"status must be one of {sorted(MOVE_STATUSES)}"))
        if entry.get("status") != "ported":
            continue
        impl = entry.get("impl", "")
        mod, _, fn = impl.partition(":")
        src = root / (mod.replace(".", "/") + ".py")
        if not fn or not src.is_file():
            problems.append(Problem(where, f"ported move needs impl = module:function, got '{impl}'"))
            continue
        if mod not in defined:
            tree = ast.parse(src.read_text(encoding="utf-8"))
            defined[mod] = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        if fn not in defined[mod]:
            problems.append(Problem(where, f"{mod} defines no function '{fn}'"))
    return problems


def load_style(path: Path) -> Dict[str, Any]:
    return _load_json(Path(path))


def style_files(directory: Path = STYLES_DIR) -> List[Path]:
    return sorted(Path(directory).glob("*.json"))


def referenced_assets(style: Dict[str, Any]) -> List[str]:
    """Every asset path (relative to assets/) the style names."""
    gx = style.get("gx_style") or {}
    out = [f"fonts/{f}" for f in (gx.get("graphics") or {}).get("fonts") or []]
    captions = gx.get("captions") or {}
    if captions.get("font"):
        out.append(f"fonts/{captions['font']}")
    for preset in ((gx.get("graphics") or {}).get("presets") or {}).values():
        font = (preset.get("params") or {}).get("font")
        if font:
            out.append(f"fonts/{font}")
    stings = ((gx.get("audio") or {}).get("stings") or {}).get("set") or {}
    out += [f"stings/{f}" for f in stings.values()]
    lut = (gx.get("look") or {}).get("lut")
    if lut:
        out.append(f"luts/{lut}")
    return sorted(set(out))


def check_style(style: Dict[str, Any], *, name: str = "style",
                catalog: Optional[Dict[str, Dict[str, Any]]] = None,
                assets_dir: Path = ASSETS_DIR) -> List[Problem]:
    import jsonschema

    problems: List[Problem] = []
    schema = _load_json(SCHEMA_PATH)
    validator = jsonschema.Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(style), key=lambda e: list(e.absolute_path)):
        loc = "/".join(str(p) for p in err.absolute_path) or "(top)"
        problems.append(Problem(f"{name}:{loc}", err.message))
    if problems:
        return problems  # the checks below assume the shape is right

    catalog = catalog if catalog is not None else load_catalog()
    gx = style["gx_style"]

    def need_move(where: str, move: str, kinds: Iterable[str]) -> None:
        entry = catalog.get(move)
        if entry is None:
            problems.append(Problem(f"{name}:{where}", f"move '{move}' is not in moves/catalog.json"))
        elif entry["kind"] not in kinds:
            problems.append(Problem(f"{name}:{where}", f"move '{move}' is a {entry['kind']}, expected {'/'.join(kinds)}"))

    # Base StyleRecipe keys must use names the stock Video Editor knows.
    for slug in style["filter_palette"] + ([style["global_filter"]] if style.get("global_filter") else []):
        entry = catalog.get(slug)
        if not entry or entry["kind"] != "filter" or entry["status"] != "editor-builtin":
            problems.append(Problem(f"{name}:filter_palette", f"'{slug}' is not a Video Editor filter"))
    for slug in style["transition_palette"]:
        entry = catalog.get(slug)
        if not entry or entry["kind"] != "transition" or entry["status"] != "editor-builtin":
            problems.append(Problem(f"{name}:transition_palette", f"'{slug}' is not a Video Editor transition"))

    tr = gx["transitions"]
    need_move("transitions/default", tr["default"], ["transition"])
    for move in tr["mix"]:
        need_move(f"transitions/mix/{move}", move, ["transition"])
    total = sum(tr["mix"].values())
    if abs(total - 1.0) > 1e-6:
        problems.append(Problem(f"{name}:transitions/mix", f"shares sum to {total:.4f}, not 1"))
    if tr["default"] not in tr["mix"]:
        problems.append(Problem(f"{name}:transitions/default", "the default transition has no share in the mix"))

    for pname, preset in (gx["graphics"].get("presets") or {}).items():
        need_move(f"graphics/presets/{pname}", preset["move"], ["graphic"])
        if preset.get("enter"):
            need_move(f"graphics/presets/{pname}/enter", preset["enter"], ["animation"])
    for colour in (gx["graphics"].get("palette") or {}):
        if not colour.isidentifier():
            problems.append(Problem(f"{name}:graphics/palette", f"colour name '{colour}' should be a plain word"))

    cam = gx.get("camera") or {}
    punch = cam.get("punch_in") or {}
    if punch.get("on") not in (None, "never"):
        if "zoom_from" not in punch or "zoom_to" not in punch:
            problems.append(Problem(f"{name}:camera/punch_in", "a punch-in that runs needs zoom_from and zoom_to"))

    pacing = gx["pacing"]
    for section, (lo, hi) in (pacing.get("shot_beats") or {}).items():
        if lo > hi:
            problems.append(Problem(f"{name}:pacing/shot_beats/{section}", f"shortest {lo} is longer than longest {hi}"))
    if pacing.get("shot_seconds") and pacing["shot_seconds"][0] > pacing["shot_seconds"][1]:
        problems.append(Problem(f"{name}:pacing/shot_seconds", "shortest is longer than longest"))
    if pacing["grid"] in ("beat", "bar", "phrase") and not pacing.get("shot_beats"):
        problems.append(Problem(f"{name}:pacing", f"a {pacing['grid']} grid needs shot_beats"))

    exp = gx["export"]
    if exp["default"] not in exp["presets"]:
        problems.append(Problem(f"{name}:export/default", f"'{exp['default']}' is not one of the presets"))
    for pname, p in exp["presets"].items():
        if p["w"] % 2 or p["h"] % 2:
            problems.append(Problem(f"{name}:export/presets/{pname}", "width and height must be even for yuv420p"))

    rule_ids = [r["id"] for r in gx["rules"]]
    if len(rule_ids) != len(set(rule_ids)):
        problems.append(Problem(f"{name}:rules", "rule ids repeat"))
    if not any(r["check"] == "dead-air" for r in gx["rules"]):
        problems.append(Problem(f"{name}:rules", "every style carries the dead-air rule"))

    for rel in referenced_assets(style):
        if not (assets_dir / rel).is_file():
            problems.append(Problem(f"{name}:assets", f"assets/{rel} does not exist"))

    prov = gx["provenance"]
    if gx.get("status") == "shipped" and not prov.get("own_work_only"):
        problems.append(Problem(f"{name}:provenance", "a shipped style must be measured from the owner's own work only"))
    if gx["id"] != Path(name).stem:
        problems.append(Problem(f"{name}:gx_style/id", f"id '{gx['id']}' does not match the file name"))
    return problems
