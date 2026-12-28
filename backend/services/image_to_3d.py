"""Image-to-3D results: where they live, what is delivered, and the sidecar.

A result is a set of files in ``<OUTPUT_DIR>/generated_3d/`` sharing one stem:
``<stem>.glb`` (UV-textured), ``<stem>_vc.glb`` (vertex colours),
``<stem>_preview.png``, ``<stem>_clay.png``, ``<stem>_cutout.png``, for a figure
that was given moves ``<stem>_moves.glb`` and ``<stem>_vc_moves.glb`` (a skeleton and animations), and the
sidecar ``<stem>.json``. The sidecar is the record: nothing about a result is
kept in the database.

ComfyUI's GLB writer embeds the whole graph, input file names included, in
``asset.extras.prompt``. The delivered file has it removed; the graph goes in
the sidecar instead.
"""

from __future__ import annotations

import json
import logging
import os
import re
import struct
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SUBDIR = "generated_3d"
URL_PREFIX = "/api/outputs/generated_3d"
# The files one result can own, by the key its sidecar and URLs give each.
FILES = {"glb": ".glb", "glb_vertexcolor": "_vc.glb", "preview_png": "_preview.png",
         "clay_png": "_clay.png", "cutout_png": "_cutout.png", "glb_moves": "_moves.glb",
         "glb_vertexcolor_moves": "_vc_moves.glb"}
SUFFIXES = (*FILES.values(), ".json")
_STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")

_GLB_MAGIC = b"glTF"
_CHUNK_JSON = 0x4E4F534A
_CHUNK_BIN = 0x004E4942

# glTF accessor component types -> struct format and size.
_COMPONENTS = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2),
               5125: ("I", 4), 5126: ("f", 4)}


def output_dir() -> Path:
    from backend.config import OUTPUT_DIR
    return Path(OUTPUT_DIR) / SUBDIR


def valid_stem(stem: str) -> bool:
    return bool(stem) and bool(_STEM_RE.match(stem))


def new_stem(prefix: str = "model3d") -> str:
    return f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}"


# ── GLB reading and the metadata strip ───────────────────────────────────
def read_glb(path) -> tuple[dict, bytes]:
    """The JSON chunk (parsed) and the BIN chunk of a GLB 2.0 file."""
    data = Path(path).read_bytes()
    if len(data) < 20 or data[:4] != _GLB_MAGIC:
        raise ValueError(f"{Path(path).name} is not a binary glTF file")
    version, total = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise ValueError(f"{Path(path).name} is glTF version {version}, not 2")
    offset, gltf, binary = 12, None, b""
    while offset + 8 <= min(total, len(data)):
        length, kind = struct.unpack_from("<II", data, offset)
        body = data[offset + 8: offset + 8 + length]
        if kind == _CHUNK_JSON and gltf is None:
            gltf = json.loads(body.decode("utf-8"))
        elif kind == _CHUNK_BIN and not binary:
            binary = body
        offset += 8 + length
    if gltf is None:
        raise ValueError(f"{Path(path).name} has no JSON chunk")
    return gltf, binary


def write_glb(path, gltf: dict, binary: bytes) -> None:
    """Write a GLB 2.0 file; chunks padded to 4 bytes (JSON with spaces, BIN with zeros)."""
    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    chunks = struct.pack("<II", len(js), _CHUNK_JSON) + js
    if binary:
        bin_body = binary + b"\x00" * (-len(binary) % 4)
        chunks += struct.pack("<II", len(bin_body), _CHUNK_BIN) + bin_body
    out = _GLB_MAGIC + struct.pack("<II", 2, 12 + len(chunks)) + chunks
    target = Path(path)
    part = target.with_name(target.name + ".part")
    part.write_bytes(out)
    os.replace(part, target)


def strip_graph(path) -> Optional[Any]:
    """Remove ``asset.extras`` from a GLB in place; return what it held
    (the ComfyUI graph and its metadata), or None when there was nothing."""
    gltf, binary = read_glb(path)
    asset = gltf.get("asset") or {}
    extras = asset.pop("extras", None)
    if extras is None:
        return None
    write_glb(path, gltf, binary)
    return extras


def mesh_stats(gltf: dict) -> dict:
    """Vertex and triangle counts, bounds and material facts of a parsed glTF."""
    accessors = gltf.get("accessors") or []
    vertices = triangles = 0
    lo, hi = [None] * 3, [None] * 3
    attributes: set = set()
    for mesh in gltf.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            attributes.update(attrs)
            pos = accessors[attrs["POSITION"]] if "POSITION" in attrs else None
            if pos:
                vertices += int(pos.get("count", 0))
                for i in range(3):
                    if pos.get("min") and pos.get("max"):
                        lo[i] = pos["min"][i] if lo[i] is None else min(lo[i], pos["min"][i])
                        hi[i] = pos["max"][i] if hi[i] is None else max(hi[i], pos["max"][i])
            if prim.get("mode", 4) == 4:
                count = accessors[prim["indices"]]["count"] if "indices" in prim else (
                    pos.get("count", 0) if pos else 0)
                triangles += int(count) // 3
    textures = []
    for mat in gltf.get("materials") or []:
        pbr = mat.get("pbrMetallicRoughness") or {}
        textures += [k for k in ("baseColorTexture", "metallicRoughnessTexture") if k in pbr]
    bounds = None
    if None not in lo and None not in hi:
        bounds = {"min": [round(v, 5) for v in lo], "max": [round(v, 5) for v in hi]}
    return {
        "vertices": vertices,
        "triangles": triangles,
        "meshes": len(gltf.get("meshes") or []),
        "attributes": sorted(attributes),
        "textures": textures,
        "skinned": bool(gltf.get("skins")),
        "animated": bool(gltf.get("animations")),
        "bounds": bounds,
    }


# ── results ──────────────────────────────────────────────────────────────
def file_url(name: str) -> str:
    return f"{URL_PREFIX}/{name}"


def _files_of(stem: str, root: Path) -> dict:
    return {key: f"{stem}{suffix}" for key, suffix in FILES.items()
            if (root / f"{stem}{suffix}").is_file()}


def finish_result(stem: str, *, source: dict, seed: int, seconds: float,
                  vram_booked_mb: Optional[int] = None, cast: Optional[dict] = None,
                  root: Optional[Path] = None) -> dict:
    """Strip the graph from the delivered GLBs, read the model's facts and
    write ``<stem>.json``. Returns the sidecar as written."""
    from backend.services import image_to_3d_data as d
    root = Path(root) if root else output_dir()
    files = _files_of(stem, root)
    if "glb" not in files:
        raise FileNotFoundError(f"{stem}.glb is not in {SUBDIR}")
    graph = None
    for key in ("glb", "glb_vertexcolor"):
        if key in files:
            try:
                removed = strip_graph(root / files[key])
            except Exception as e:  # noqa: BLE001 - a GLB that cannot be rewritten stays as made
                logger.warning("could not strip metadata from %s: %s", files[key], e)
                removed = None
            if graph is None and removed is not None:
                graph = removed.get("prompt", removed) if isinstance(removed, dict) else removed
    gltf, _ = read_glb(root / files["glb"])
    try:
        from backend.services.comfyui_version import comfyui_version
        ver = comfyui_version()
        comfy = ".".join(str(p) for p in ver) if ver else None
    except Exception:  # noqa: BLE001
        comfy = None
    if isinstance(graph, str):
        try:
            graph = json.loads(graph)
        except ValueError:
            pass
    sidecar = {
        "stem": stem,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": "TRELLIS.2",
        "model_ids": ["trellis2-int8", "trellis2-dinov3", "trellis2-shape-vae",
                      "trellis2-texture-vae", "comfy-birefnet"],
        "comfyui": comfy,
        "seed": seed,
        "seconds": round(float(seconds), 1),
        "vram_booked_mb": vram_booked_mb,
        "source": source,
        "cast": cast or None,
        "files": files,
        "sizes": {key: (root / name).stat().st_size for key, name in files.items()},
        **mesh_stats(gltf),
        **d.GLB_FRAME,
        "height_m": None,
        "graph": graph,
    }
    _write_json(root / f"{stem}.json", sidecar)
    return sidecar


def _write_json(path: Path, data: dict) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, indent=1))
    os.replace(part, path)


def public_record(sidecar: dict) -> dict:
    """The sidecar as the page and the tools see it: URLs, no graph."""
    out = {k: v for k, v in sidecar.items() if k != "graph"}
    out["urls"] = {key: file_url(name) for key, name in (sidecar.get("files") or {}).items()}
    return out


def list_results(subject_id: Optional[int] = None, root: Optional[Path] = None) -> list:
    """Every result with a sidecar, newest first; only one Cast member's with ``subject_id``."""
    root = Path(root) if root else output_dir()
    if not root.is_dir():
        return []
    rows = []
    for path in root.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if subject_id is not None and (data.get("cast") or {}).get("subject_id") != subject_id:
            continue
        rows.append(public_record(data))
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return rows


def get_result(stem: str, root: Optional[Path] = None) -> Optional[dict]:
    if not valid_stem(stem):
        return None
    path = (Path(root) if root else output_dir()) / f"{stem}.json"
    try:
        return public_record(json.loads(path.read_text()))
    except (OSError, ValueError):
        return None


def delete_result(stem: str, root: Optional[Path] = None) -> list:
    """Remove the files of one result; returns the names removed."""
    if not valid_stem(stem):
        raise ValueError("invalid model name")
    root = Path(root) if root else output_dir()
    # Only a result that has its sidecar is deleted, so "<stem>_vc" can never
    # name another result's vertex-colour file.
    if not (root / f"{stem}.json").is_file():
        return []
    removed = []
    for suffix in SUFFIXES:
        path = root / f"{stem}{suffix}"
        if path.is_file():
            path.unlink()
            removed.append(path.name)
    return removed


MIMETYPES = {".glb": "model/gltf-binary", ".png": "image/png", ".json": "application/json"}


def mimetype_for(name: str) -> Optional[str]:
    return MIMETYPES.get(Path(name).suffix.lower())


# ── making one ───────────────────────────────────────────────────────────
class CastSampleRefused(ValueError):
    """A Cast sample that is missing, not this member's, not approved or has no picture."""


def resolve_cast_sample(subject_id: int, sample_id: int) -> tuple[str, dict]:
    """The picture of an approved Cast sample, resolved on the server, and a
    record of where it came from. Raises CastSampleRefused otherwise."""
    from backend.models import Subject, SubjectSample, db
    from backend.api.cast_library_api import _resolve_ref_path
    row = db.session.get(SubjectSample, int(sample_id))
    if row is None or row.subject_id != int(subject_id):
        raise CastSampleRefused("That Cast sample does not exist.")
    if not row.approved:
        raise CastSampleRefused("Only approved Cast samples can be made into 3D models; approve it first.")
    path = _resolve_ref_path(row.image_path) if row.image_path else None
    if not path:
        raise CastSampleRefused("That Cast sample has no picture yet.")
    subject = db.session.get(Subject, int(subject_id))
    return path, {"subject_id": int(subject_id), "sample_id": int(sample_id),
                  "name": getattr(subject, "name", None), "angle": row.angle}


def make_model(src_path: str, *, seed: Optional[int] = None, source: Optional[dict] = None,
               cast: Optional[dict] = None, gpu_wait: Optional[dict] = None,
               should_stop=None) -> dict:
    """Run TRELLIS.2 on one picture and record the result. Returns the
    public record (URLs, counts, axes). Raises on any failure."""
    import random
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator, _registry_vram
    if seed in (None, ""):
        seed = random.randint(0, 2 ** 31 - 1)
    seed = int(seed)
    root = output_dir()
    root.mkdir(parents=True, exist_ok=True)
    stem = new_stem()
    started = time.monotonic()
    ComfyUIImageGenerator().generate_3d_trellis2(
        image_path=src_path, output_dir=root, stem=stem, seed=seed,
        gpu_wait=gpu_wait, should_stop=should_stop,
    )
    sidecar = finish_result(
        stem, source=source or {"kind": "file", "name": Path(src_path).name}, seed=seed,
        seconds=time.monotonic() - started,
        vram_booked_mb=_registry_vram("trellis2-int8", default=9500), cast=cast, root=root,
    )
    return public_record(sidecar)


def add_moves(stem: str, *, gpu_wait: Optional[dict] = None, should_stop=None,
              root: Optional[Path] = None) -> dict:
    """Give a finished model a skeleton and the shipped moves, as
    ``<stem>_moves.glb`` beside it. Returns the public record. Raises
    NotAFigure when the model is not a standing figure with free arms."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator, _registry_vram
    from backend.services.figure_moves import runner
    from backend.services.job_operation_gate import GpuCapacityError
    root = Path(root) if root else output_dir()
    if get_result(stem, root) is None:
        raise FileNotFoundError("That 3D model is no longer on this machine.")
    # Each file with moves, from the one it is made of; the vertex-color one is not always there.
    pairs = [(root / f"{stem}{FILES[key]}", root / f"{stem}{FILES[made]}")
             for key, made in (("glb", "glb_moves"), ("glb_vertexcolor", "glb_vertexcolor_moves"))]
    pairs = pairs[:1] + [p for p in pairs[1:] if p[0].is_file()]
    parts = [target.with_name(f"{target.name}.part") for _, target in pairs]

    def make(device: str) -> dict:
        return runner.add_moves(pairs[0][0], parts[0], device=device, should_stop=should_stop,
                                lighter=(pairs[1][0], parts[1]) if len(pairs) > 1 else None)

    try:
        try:
            with ComfyUIImageGenerator._edit_gpu_session(
                f"figure_moves_{os.urandom(4).hex()}", gpu_wait, evict_ollama=True, free_comfyui=True,
                vram_estimate_mb=_registry_vram(runner.MODEL_ID, default=2800),
                require_fit=True, cross_process=True,
            ):
                made = make("cuda")
        except GpuCapacityError as e:
            logger.info("moves for %s are made on the processor: %s", stem, e)
            made = make("cpu")
        path = root / f"{stem}.json"
        if not path.is_file():
            raise FileNotFoundError("That 3D model was deleted while its moves were being made.")
        for part, (_, target) in zip(parts, pairs):
            os.replace(part, target)
    finally:
        for part in parts:
            part.unlink(missing_ok=True)
    sidecar = json.loads(path.read_text())
    sidecar["files"] = _files_of(stem, root)
    sidecar["sizes"] = {key: (root / name).stat().st_size for key, name in sidecar["files"].items()}
    sidecar["moves"] = made["moves"]
    sidecar["moves_made"] = {k: made.get(k) for k in ("seconds", "device", "peak_vram_mib")}
    _write_json(path, sidecar)
    return public_record(sidecar)
