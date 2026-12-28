"""Reading a GLB's triangles into numpy and writing accessors back into one."""
from __future__ import annotations

import numpy as np

_TYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
ARRAY_BUFFER = 34962


def read_accessor(gltf: dict, binary: bytes, index: int) -> np.ndarray:
    acc = gltf["accessors"][index]
    dtype, width = np.dtype(_TYPES[acc["componentType"]]), _WIDTH[acc["type"]]
    if "bufferView" not in acc:
        return np.zeros((acc["count"], width), dtype)
    view = gltf["bufferViews"][acc["bufferView"]]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    size = dtype.itemsize * width
    stride = view.get("byteStride") or size
    if stride == size:
        return np.frombuffer(binary, dtype, acc["count"] * width, start).reshape(-1, width)
    rows = np.lib.stride_tricks.as_strided(np.frombuffer(binary, np.uint8, stride * (acc["count"] - 1) + size, start),
                                           (acc["count"], size), (stride, 1))
    return np.frombuffer(rows.tobytes(), dtype).reshape(-1, width)


class Writer:
    """Appends accessors to a parsed GLB; ``binary()`` is the grown buffer."""

    def __init__(self, gltf: dict, binary: bytes):
        self.gltf, self._parts, self._size = gltf, [binary], len(binary)

    def add(self, data: np.ndarray, kind: str, *, target: int | None = None, bounds: bool = False, normalized: bool = False) -> int:
        pad = -self._size % 4
        self._parts.append(b"\x00" * pad)
        body = np.ascontiguousarray(data).tobytes()
        view = {"buffer": 0, "byteOffset": self._size + pad, "byteLength": len(body)}
        if target:
            view["target"] = target
        self._parts.append(body)
        self._size += pad + len(body)
        self.gltf.setdefault("bufferViews", []).append(view)
        code = next(c for c, t in _TYPES.items() if np.dtype(t) == data.dtype)
        acc = {"bufferView": len(self.gltf["bufferViews"]) - 1, "componentType": code, "count": len(data), "type": kind}
        if normalized:
            acc["normalized"] = True
        if bounds:
            flat = data.reshape(len(data), -1)
            acc["min"], acc["max"] = flat.min(0).tolist(), flat.max(0).tolist()
        self.gltf.setdefault("accessors", []).append(acc)
        return len(self.gltf["accessors"]) - 1

    def binary(self) -> bytes:
        out = b"".join(self._parts)
        out += b"\x00" * (-len(out) % 4)
        self.gltf["buffers"] = [{"byteLength": len(out)}]
        return out


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.asarray(node["matrix"], np.float64).reshape(4, 4).T
    out = np.eye(4)
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    out[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                   [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                   [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    out[:3, :3] *= np.asarray(node.get("scale", (1, 1, 1)), np.float64)
    out[:3, 3] = node.get("translation", (0, 0, 0))
    return out


def primitives(gltf: dict, binary: bytes) -> list[dict]:
    """Every triangle primitive in the scene as world-space arrays:
    ``{"primitive", "node", "world", "vertices", "faces"}``, the primitive being the glTF one."""
    nodes = gltf.get("nodes") or []
    scene = (gltf.get("scenes") or [{}])[gltf.get("scene", 0)]
    out, stack = [], [(i, np.eye(4)) for i in scene.get("nodes", [])]
    while stack:
        index, parent = stack.pop()
        world = parent @ _node_matrix(nodes[index])
        stack += [(c, world) for c in nodes[index].get("children", [])]
        if "mesh" not in nodes[index]:
            continue
        for prim in gltf["meshes"][nodes[index]["mesh"]]["primitives"]:
            if prim.get("mode", 4) != 4 or "POSITION" not in prim.get("attributes", {}):
                continue
            points = read_accessor(gltf, binary, prim["attributes"]["POSITION"]).astype(np.float64)
            points = points @ world[:3, :3].T + world[:3, 3]
            faces = (read_accessor(gltf, binary, prim["indices"]).astype(np.int64) if "indices" in prim
                     else np.arange(len(points)))
            out.append({"primitive": prim, "node": index, "world": world, "vertices": points, "faces": faces.reshape(-1, 3)})
    return out


def normals_of(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vertex normals (area weighted), face normals and face areas."""
    a, b, c = (vertices[faces[:, i]] for i in range(3))
    cross = np.cross(b - a, c - a)
    length = np.linalg.norm(cross, axis=1)
    face = cross / np.maximum(length, 1e-20)[:, None]
    vertex = np.zeros_like(vertices)
    for axis in range(3):
        for corner in range(3):
            vertex[:, axis] += np.bincount(faces[:, corner], cross[:, axis], len(vertices))
    return vertex / np.maximum(np.linalg.norm(vertex, axis=1), 1e-20)[:, None], face, length / 2


def sample(vertices: np.ndarray, faces: np.ndarray, *, total: int = 54000, corners: int = 16384,
           seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """``total`` points and normals: up to ``corners`` mesh vertices, the rest
    spread over the surface by area (what the skeleton network was trained on)."""
    rng = np.random.default_rng(seed)
    vertex_normals, face_normals, area = normals_of(vertices, faces)
    pick = rng.permutation(len(vertices))[:corners]
    rest = total - len(pick)
    chosen = np.minimum(np.searchsorted(np.cumsum(area), rng.random(rest) * area.sum()), len(faces) - 1)
    u, v = rng.random((2, rest, 1))
    over = (u + v) > 1
    u, v = np.where(over, 1 - u, u), np.where(over, 1 - v, v)
    a, b, c = (vertices[faces[chosen, i]] for i in range(3))
    return (np.concatenate((vertices[pick], a + u * (b - a) + v * (c - a))),
            np.concatenate((vertex_normals[pick], face_normals[chosen])))
