"""Edits: the content of one video, separate from its style.

An edit (schema "gx.edit/1") lists shots (source, in-point, speed, duration,
optional framing and dim; or a still; or a triptych or single-panel layout of 9:16
clips on a wide frame), overlays (a style preset, the words, when and where), hit
times for flashes and shakes, and the audio (a music bed plus sting cues).
The style decides how all of it looks and sounds.

Positions are in the edit's `layout` frame (1080x1920 for a vertical Short) and
scale with the export size. Times are seconds on the output timeline.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .moves import motion
from .style import ROOT, STYLES_DIR, Problem, load_style
from .timeline import Timeline, resolve_export

SCHEMA = "gx.edit/1"
SCHEMA_PATH = ROOT / "schema" / "gx.edit-1.schema.json"


class EditError(ValueError):
    """An edit that can't be used; `problems` lists every reason."""

    def __init__(self, problems: List[Problem]):
        self.problems = problems
        super().__init__("; ".join(f"{p.where}: {p.message}" for p in problems))


def _files(edit: Dict[str, Any]) -> Iterator[Tuple[str, Dict[str, Any], str]]:
    """(where, holder, key) for every file path an edit names."""
    for i, s in enumerate(edit.get("shots") or []):
        if "src" in s:
            yield f"shots/{i}/src", s, "src"
        for j, p in enumerate(s.get("panels") or []):
            yield f"shots/{i}/panels/{j}/src", p, "src"
    bed = (edit.get("audio") or {}).get("bed")
    if bed:
        yield "audio/bed/path", bed, "path"


def check_edit(edit: Dict[str, Any], style: Optional[Dict[str, Any]] = None, *, name: str = "edit",
               media: bool = False) -> List[Problem]:
    """Schema errors first; then, given the style, what the schema can't see: presets, enter
    moves, sting cues and the export preset must exist in that style. With `media`, every file
    the edit names must exist."""
    import jsonschema

    problems: List[Problem] = []
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    for err in sorted(validator.iter_errors(edit), key=lambda e: [str(p) for p in e.absolute_path]):
        loc = "/".join(str(p) for p in err.absolute_path) or "(top)"
        problems.append(Problem(f"{name}:{loc}", err.message))
    if problems:
        return problems  # the checks below assume the shape is right

    def bad(where: str, message: str, severity: str = "error") -> None:
        problems.append(Problem(f"{name}:{where}", message, severity))

    for i, o in enumerate(edit.get("overlays") or []):
        if o["until"] <= o["at"]:
            bad(f"overlays/{i}", f"ends at {o['until']}, before it starts at {o['at']}")
    if media:
        for where, holder, key in _files(edit):
            if not Path(holder[key]).is_file():
                bad(where, f"{holder[key]} does not exist")
    if style is None:
        return problems

    gx = style["gx_style"]
    presets = (gx.get("graphics") or {}).get("presets") or {}
    exports = gx["export"]["presets"]
    try:
        resolve_export(gx, edit.get("export"))
        export_ok = True
    except ValueError:
        export_ok = False
        spec = edit.get("export")   # absent when it is the style's own default that names no preset
        named = (spec.get("like") if isinstance(spec, dict) else spec) or gx["export"]["default"]
        bad("export/like" if isinstance(spec, dict) and spec.get("like") else "export",
            f"'{named}' is not one of the style's presets {sorted(exports)}")
    for i, o in enumerate(edit.get("overlays") or []):
        if o["preset"] not in presets:
            bad(f"overlays/{i}/preset", f"'{o['preset']}' is not one of the style's presets {sorted(presets)}")
            continue
        enter = o.get("enter", presets[o["preset"]].get("enter", "none"))
        if enter not in motion.ENTER:
            bad(f"overlays/{i}/enter", f"'{enter}' is not one of {sorted(motion.ENTER)}")
    cues = ((gx.get("audio") or {}).get("stings") or {}).get("set") or {}
    for i, ev in enumerate((edit.get("audio") or {}).get("stings") or []):
        if ev["cue"] not in cues:
            bad(f"audio/stings/{i}/cue", f"'{ev['cue']}' is not one of the style's cues {sorted(cues)}")
    if "ff" not in presets:
        for i, s in enumerate(edit["shots"]):
            if s.get("ff"):
                bad(f"shots/{i}/ff", "the style has no 'ff' preset, so no fast-forward badge is drawn", "warning")

    # Events past the end never show; almost always a slip in the timing.
    if export_ok:
        total = Timeline(style, edit).total_s
        late = [(f"overlays/{i}", o["at"]) for i, o in enumerate(edit.get("overlays") or [])]
        late += [(f"flashes/{i}", t) for i, t in enumerate(edit.get("flashes") or [])]
        late += [(f"shakes/{i}", t) for i, t in enumerate(edit.get("shakes") or [])]
        late += [(f"audio/stings/{i}", ev["at"]) for i, ev in enumerate((edit.get("audio") or {}).get("stings") or [])]
        for where, t in late:
            if t >= total:
                bad(where, f"starts at {t} s, after the video ends at {total:.3f} s", "warning")
    return problems


def _raise_on_errors(problems: List[Problem]) -> None:
    errors = [p for p in problems if p.severity == "error"]
    if errors:
        raise EditError(errors)


STYLE_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def prepare_edit(edit: Dict[str, Any], *, base: Path, style_id: Optional[str] = None, name: str = "edit",
                 media: bool = True, allowed=None) -> Tuple[Dict[str, Any], Dict[str, Any], List[Problem]]:
    """An edit as data, made ready to render: its shape checked, its file paths made absolute
    (a relative path starts at `base`), its style loaded and the two checked against each other.
    `allowed(path)` may refuse footage outside the folders the pack may read. Returns (a copy of
    the edit, the style, warnings); raises EditError on anything that would fail later."""
    edit = copy.deepcopy(edit)
    _raise_on_errors(check_edit(edit, name=name))
    for where, holder, key in _files(edit):
        holder[key] = str((Path(base) / holder[key]).resolve())
        if allowed is not None and not allowed(Path(holder[key])):
            raise EditError([Problem(f"{name}:{where}", f"{holder[key]} is outside the folders footage may be read from")])
    style_id = style_id or edit.get("style")
    if not style_id:
        raise EditError([Problem(f"{name}:style", "the edit names no style and none was given")])
    # A style id sent over the API may be any JSON value.
    style_path = STYLES_DIR / f"{style_id}.json"
    if not isinstance(style_id, str) or not STYLE_ID.match(style_id) or not style_path.is_file():
        raise EditError([Problem(f"{name}:style", f"there is no style '{style_id}'")])
    style = load_style(style_path)
    problems = check_edit(edit, style, name=name, media=media)
    _raise_on_errors(problems)
    return edit, style, problems


def open_edit(path, style_id: Optional[str] = None, *, media: bool = True) -> Tuple[Dict[str, Any], Dict[str, Any], List[Problem]]:
    """prepare_edit for an edit file: relative paths start at the file's folder."""
    path = Path(path)
    edit = json.loads(path.read_text(encoding="utf-8"))
    return prepare_edit(edit, base=path.resolve().parent, style_id=style_id, name=path.name, media=media)
