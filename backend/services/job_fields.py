"""The settings of a job, as fields a form can show and change.

A job is saved as the request that starts it (``workflow_config['request']``).
This module says what that request can hold: for a chat tool, the parameters
the tool declares; for the other hand-off kinds, the fields listed here; and
for anything else a saved request carries, a field made from its value. The
Jobs page builds its New Job form and its job editor from these, so a new tool
has an editor without a change there.

A field is ``{name, type, required, default, description}`` with ``choices``,
``min`` and ``max`` where they are declared, and for a saved job ``value`` and
``is_set`` (False when the job left it out and runs with the default). Types:
string, text, int, float, bool, list, json.
"""

from __future__ import annotations

from typing import Any, Optional

# Arguments about how a caller waits for a reply, not about what is made.
TRANSPORT_ARGUMENTS = frozenset({"wait_for_result", "wait_seconds"})

_TYPES = {"str": "string", "boolean": "bool", "integer": "int", "number": "float", "array": "list",
          "object": "json", "dict": "json"}

# String arguments that hold prose.
_PROSE = frozenset({
    "prompt", "text", "lyrics", "scene", "brief", "facts", "goal", "task", "instructions", "instruction",
    "description", "data_description", "content_description", "script_text", "style_prompt", "thread_context",
    "negative_prompt", "raw_prompt", "motion", "storyboard_concept",
})

# Keys of a saved request that are a page's copy of its own form.
_INTERNAL = frozenset({"ui_config", "async", "async_mode", "as_job", "start_immediately"})


def _field(name: str, type_: str, default: Any = None, description: str = "", *, required: bool = False,
           choices: Optional[list] = None, min_: Optional[float] = None, max_: Optional[float] = None) -> dict:
    out = {"name": name, "type": type_, "required": required, "default": default, "description": description}
    if choices:
        out["choices"] = list(choices)
    if min_ is not None:
        out["min"] = min_
    if max_ is not None:
        out["max"] = max_
    return out


def _infographic() -> list[dict]:
    from backend.services.infographic_generator import ASPECT_DIMS, STYLE_PRESETS

    return [
        _field("scene", "text", None, "What the infographic explains", required=True),
        _field("title", "string", "", "The headline on the picture"),
        _field("callouts", "list", [], "Labels on the picture, one per line"),
        _field("footer", "string", "", "The line at the bottom"),
        _field("hashtags", "list", [], "One per line"),
        _field("style", "string", "editorial", "", choices=list(STYLE_PRESETS)),
        _field("aspect", "string", "16:9", "Width to height", choices=list(ASPECT_DIMS)),
        _field("quantity", "int", 1, "How many versions to make", min_=1),
        _field("seed", "int", None, "Empty picks a new one"),
        _field("model", "string", None, "Empty uses the default infographic model"),
    ]


def _music() -> list[dict]:
    return [
        _field("style_prompt", "text", None, "The sound: genre, instruments, mood, tempo", required=True),
        _field("lyrics", "text", None, "Sung when Instrumental only is off"),
        _field("instrumental_only", "bool", False),
        _field("duration_s", "float", 60, "Seconds", min_=1, max_=240),
        _field("title", "string", None, "The song's name in the library"),
        _field("model", "string", None, "Empty uses the installed default"),
        _field("bpm", "int", None, "Empty lets the model choose", min_=30, max_=300),
        _field("keyscale", "string", None, "For example G major"),
        _field("timesignature", "string", None, "For example 4"),
        _field("vocal_language", "string", None, "For example en"),
        _field("output_format", "string", "wav", "", choices=["wav", "mp3"]),
        _field("seed", "int", None, "Empty picks a new one"),
    ]


def _varkvid() -> list[dict]:
    return [
        _field("brief", "text", None, "What the video explains, or its script", required=True),
        _field("facts", "text", None, "Notes, figures or source text the video may use"),
        _field("seconds", "int", None, "About how long it runs; empty follows the brief"),
        _field("shapes", "list", ["wide"], "wide, tall or both, one per line"),
        _field("look", "string", None, "Empty uses the default look"),
        _field("voice", "string", None, "The narrator's voice id; empty uses the default"),
        _field("track", "string", None, "A music track id; empty picks one that fits"),
    ]


def _film_crew() -> list[dict]:
    return [
        _field("script_text", "text", None, "The screenplay or scene list", required=True),
        _field("name", "string", None, "The production's name", required=True),
        _field("project_id", "int", None, "The project to file it under"),
        _field("settings", "json", {}, "The production's render settings"),
    ]


def _upscale() -> list[dict]:
    return [
        _field("input_path", "string", None, "The video to upscale", required=True),
        _field("model", "string", None, "Empty uses the default upscaler"),
        _field("scale", "float", None, "Times the original size"),
        _field("target_width", "int", None, "Long edge in pixels; wins over the scale"),
        _field("two_pass", "bool", False),
        _field("sharpen", "float", None, "0 to 1", min_=0, max_=1),
        _field("denoise_strength", "float", None, "0 to 1", min_=0, max_=1),
        _field("face_enhance", "bool", False),
        _field("double_fps", "bool", False),
        _field("suffix", "string", None, "Added to the file name"),
    ]


_KIND_FIELDS = {
    ("infographic", None): _infographic,
    ("music", None): _music,
    ("varkvid", "make"): _varkvid,
    ("film_crew", "start"): _film_crew,
    ("upscale", None): _upscale,
}


def tool_fields(tool_name: str) -> list[dict]:
    """The arguments a chat tool declares, or [] for a tool this install does not have."""
    from backend.tools import initialize_all_tools

    tool = initialize_all_tools().get_tool(tool_name)
    out = []
    for name, p in (getattr(tool, "parameters", None) or {}).items():
        if name in TRANSPORT_ARGUMENTS:
            continue
        type_ = _TYPES.get(p.type, p.type)
        if type_ == "string" and name in _PROSE:
            type_ = "text"
        out.append(_field(name, type_, p.default, p.description or "", required=bool(p.required),
                          choices=getattr(p, "enum", None), min_=getattr(p, "minimum", None),
                          max_=getattr(p, "maximum", None)))
    # What the job is about comes first, then what else it cannot run without.
    return sorted(out, key=lambda f: (not f["required"], f["type"] != "text"))


def kind_fields(task_type: str, variant: Optional[str] = None) -> list[dict]:
    """The declared fields of a hand-off kind's start request; [] when it has none listed."""
    make = _KIND_FIELDS.get((task_type, None))
    if make is None:
        from backend.services.job_handoff import HANDOFFS

        kind = HANDOFFS.get(task_type)
        make = _KIND_FIELDS.get((task_type, variant or (next(iter(kind.starts)) if kind else None)))
    return make() if make else []


def type_of(name: str, value: Any) -> str:
    """The field type that shows a saved value without losing any of it."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, dict):
        return "json"
    if isinstance(value, (list, tuple)):
        # A list is edited one item per line, which only suits one-line text.
        plain = all(isinstance(v, int) and not isinstance(v, bool) for v in value) or all(
            isinstance(v, str) and "\n" not in v for v in value)
        return "list" if plain else "json"
    return "text" if name in _PROSE or "\n" in str(value or "") or len(str(value or "")) > 120 else "string"


def with_values(declared: list[dict], saved: Optional[dict]) -> list[dict]:
    """``declared`` with a saved request's values, then a field for each saved
    key nothing declares. A declared type gives way to the value's own when the
    value would not survive it."""
    saved = saved if isinstance(saved, dict) else {}
    out, seen = [], set()
    for spec in declared:
        name = spec["name"]
        seen.add(name)
        is_set = saved.get(name) is not None
        value = saved[name] if is_set else spec.get("default")
        row = {**spec, "value": value, "is_set": is_set}
        if is_set:
            own = type_of(name, value)
            fits = {"float": ("int", "float"), "text": ("string", "text"), "string": ("string", "text")}
            if own not in fits.get(spec["type"], (spec["type"],)):
                row["type"] = own
                row.pop("choices", None)
            elif spec["type"] == "string" and own == "text" and not spec.get("choices"):
                row["type"] = "text"
        out.append(row)
    for name, value in saved.items():
        if name in seen or name in _INTERNAL or name in TRANSPORT_ARGUMENTS or value is None:
            continue
        out.append({**_field(name, type_of(name, value)), "value": value, "is_set": True})
    return out
