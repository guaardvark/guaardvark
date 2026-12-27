"""Takes: several renders of every scene, queued on Guaardvark's night shift.

A take file names the scenes (a prompt, and a start image for image-to-video) and how many takes each gets.
Every take is its own night-shift job with its own seed, written into the job's name and into the manifest, so
a take worth keeping can be rendered again exactly. Guaardvark does not check a held job's request until it
is released, so everything a request needs is checked here first: a bad scene would otherwise fail at 3 a.m.

    {"name": "hey-babe-broll", "model": "wan22-14b-i2v", "takes": 4, "seed": 1000,
     "settings": {"aspect_ratio": "16:9"},
     "scenes": [{"id": "dusk-drive", "prompt": "...", "image": "/abs/start.png", "takes": 2,
                 "settings": {"duration_frames": 81}}]}
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_TAKES = 20
# The tool owns these request fields; a scene or file setting them is refused rather than silently overridden.
OWNED = {"prompt", "prompts", "image_paths", "image_ids", "seed", "model"}
SCENE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# Prompts in a take file come from the shot writer, already at full length; Guaardvark's rewrite would replace
# them. A file can still turn it back on in its settings.
DEFAULTS = {"enhance_prompt": "false"}


class TakesError(ValueError):
    """The take file cannot be queued; the message lists every problem."""


@dataclass
class Take:
    scene: str
    index: int          # 1-based within its scene
    of: int
    seed: int
    variant: str        # "image" or "text", the night shift's video_batch start route
    name: str
    request: Dict[str, Any] = field(default_factory=dict)

    def job(self, when: str = "night_shift", at: Optional[str] = None) -> Dict[str, Any]:
        body = {"type": "video_batch", "variant": self.variant, "name": self.name, "request": self.request,
                "when": when}
        if at:
            body["at"] = at
        return body


def _int(value: Any, what: str, problems: List[str], lo: int, hi: int) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        problems.append(f"{what} must be a whole number from {lo} to {hi}, not {value!r}")
        return None
    return value


def _settings(value: Any, what: str, problems: List[str]) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append(f"{what} must be an object")
        return {}
    owned = sorted(OWNED & set(value))
    if owned:
        problems.append(f"{what} sets {', '.join(owned)}, which come from the scene and the take")
    return {k: v for k, v in value.items() if k not in OWNED}


def plan(spec: Dict[str, Any], *, models: Optional[List[str]] = None) -> List[Take]:
    """Every take the file asks for, in scene order. Raises TakesError listing all problems.

    ``models`` is the list of video model ids the machine offers; when given, the model must be one of them."""
    problems: List[str] = []
    if not isinstance(spec, dict):
        raise TakesError("the take file must be a JSON object")
    name = spec.get("name")
    if not isinstance(name, str) or not name.strip():
        problems.append("name is required")
        name = "takes"
    model = spec.get("model")
    if not isinstance(model, str) or not model.strip():
        problems.append("model is required (a video model id, e.g. wan22-14b-i2v)")
    elif models is not None and model not in models:
        problems.append(f"model {model!r} is not one of this machine's video models")
    takes = _int(spec.get("takes", 1), "takes", problems, 1, MAX_TAKES) or 1
    seed = _int(spec.get("seed", 1000), "seed", problems, 0, 2**31 - 1 - MAX_TAKES)
    seed = 1000 if seed is None else seed
    common = {**DEFAULTS, **_settings(spec.get("settings"), "settings", problems)}

    scenes = spec.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        problems.append("scenes must be a non-empty list")
        scenes = []
    seen = set()
    out: List[Take] = []
    for i, sc in enumerate(scenes, start=1):
        where = f"scene {i}"
        if not isinstance(sc, dict):
            problems.append(f"{where} must be an object")
            continue
        sid = sc.get("id")
        if not isinstance(sid, str) or not SCENE_ID.match(sid):
            problems.append(f"{where}: id must be letters, digits, '.', '_' or '-' (up to 64), not {sid!r}")
            sid = f"scene-{i}"
        elif sid in seen:
            problems.append(f"{where}: id {sid!r} is used twice")
        seen.add(sid)
        where = f"scene {sid!r}"
        prompt = sc.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            problems.append(f"{where}: prompt is required")
            prompt = ""
        image = sc.get("image")
        if image is not None:
            p = Path(str(image))
            if not p.is_absolute():
                problems.append(f"{where}: image must be an absolute path on this machine")
            elif not p.is_file():
                problems.append(f"{where}: image {image} does not exist")
        n = _int(sc.get("takes", takes), f"{where}: takes", problems, 1, MAX_TAKES) or 1
        settings = {**common, **_settings(sc.get("settings"), f"{where}: settings", problems)}
        for k in range(1, n + 1):
            s = seed + k - 1
            if image is not None:
                variant = "image"
                req = {**settings, "model": model, "prompt": prompt, "image_paths": [str(image)], "seed": s}
            else:
                variant = "text"
                req = {**settings, "model": model, "prompts": [prompt], "seed": s}
            out.append(Take(scene=sid, index=k, of=n, seed=s, variant=variant,
                            name=f"{name} · {sid} · take {k}/{n} · seed {s}", request=req))
    if problems:
        raise TakesError("\n".join(problems))
    return out


class Guaardvark:
    """The few Guaardvark routes the takes queue uses, over plain HTTP on this machine."""

    def __init__(self, base: str = "http://127.0.0.1:5000", api_key: Optional[str] = None, timeout: float = 30):
        self.base = base.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("X-API-Key", self.api_key)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read() or b"{}")
                msg = msg.get("message") or msg.get("error") or msg
            except ValueError:
                msg = e.reason
            raise RuntimeError(f"{method} {path}: {e.code} {msg}") from None
        return payload.get("data", payload) if isinstance(payload, dict) else payload

    def video_models(self) -> List[str]:
        data = self._call("GET", "/api/batch-video/models")
        models = data.get("models", data) if isinstance(data, dict) else data
        return [m["id"] for m in models or [] if isinstance(m, dict) and m.get("id")]

    def queue(self, take: Take, when: str = "night_shift", at: Optional[str] = None) -> Dict[str, Any]:
        return self._call("POST", "/api/night-shift/jobs", take.job(when, at))


def manifest(spec: Dict[str, Any], takes: List[Take], queued: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What was queued, take by take: enough to find each render later and to render a take again."""
    rows = []
    for t, q in zip(takes, queued):
        rows.append({"scene": t.scene, "take": t.index, "of": t.of, "seed": t.seed, "variant": t.variant,
                     "name": t.name, "task_id": (q or {}).get("id") or (q or {}).get("task_id"),
                     "request": t.request})
    return {"schema": "cane.takes/1", "name": spec.get("name"), "model": spec.get("model"), "takes": rows}
