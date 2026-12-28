"""The pistol the figure holds in the Ready, Aim and wall moves: plain shapes
with cut edges, in units of the figure's hip height, muzzle toward +Z."""
from __future__ import annotations

import numpy as np

from backend.services.figure_moves.mesh import ARRAY_BUFFER

STEEL, GRIP = 0, 1
MATERIALS = (
    {"name": "Steel", "pbrMetallicRoughness": {"baseColorFactor": [0.055, 0.058, 0.064, 1], "metallicFactor": 0.85, "roughnessFactor": 0.36}},
    {"name": "Grip", "pbrMetallicRoughness": {"baseColorFactor": [0.018, 0.018, 0.02, 1], "metallicFactor": 0.0, "roughnessFactor": 0.72}},
)
# low corner, high corner, how far the edges are cut, lean (z per y), material
_PARTS = (
    ((-0.0140, 0.0340, -0.0520), (0.0140, 0.0660, 0.1560), 0.0040, 0.0, STEEL),    # slide
    ((-0.0060, 0.0660, 0.1420), (0.0030, 0.0715, 0.1490), 0.0008, 0.0, STEEL),     # front sight
    ((-0.0100, 0.0660, -0.0440), (0.0100, 0.0725, -0.0360), 0.0010, 0.0, STEEL),   # rear sight
    ((-0.0065, 0.0420, 0.1560), (0.0065, 0.0560, 0.1610), 0.0025, 0.0, STEEL),     # barrel end
    ((-0.0125, 0.0160, -0.0400), (0.0125, 0.0350, 0.1300), 0.0030, 0.0, GRIP),     # frame
    ((-0.0135, -0.0830, -0.0330), (0.0135, 0.0220, 0.0150), 0.0050, 0.22, GRIP),   # grip
    ((-0.0050, -0.0150, 0.0130), (0.0050, -0.0090, 0.0660), 0.0015, 0.0, GRIP),    # guard
    ((-0.0050, -0.0150, 0.0610), (0.0050, 0.0200, 0.0670), 0.0015, 0.0, GRIP),     # guard front
    ((-0.0035, -0.0060, 0.0330), (0.0035, 0.0180, 0.0390), 0.0010, -0.15, STEEL),  # trigger
)


def _block(low, high, cut, lean):
    """A box with its edges cut off, flat shaded."""
    from scipy.spatial import ConvexHull
    low, high = np.array(low), np.array(high)
    corners = []
    for sign in np.array(np.meshgrid((0, 1), (0, 1), (0, 1))).T.reshape(-1, 3):
        corner = np.where(sign, high, low)
        inward = np.where(sign, -cut, cut)
        corners += [corner + inward * mask for mask in ((0, 1, 1), (1, 0, 1), (1, 1, 0))]
    points = np.array(corners)
    hull = ConvexHull(points)
    places, normals = [], []
    for face, plane in zip(hull.simplices, hull.equations):
        tri = points[face]
        if np.cross(tri[1] - tri[0], tri[2] - tri[0]) @ plane[:3] < 0:
            tri = tri[::-1]
        places.append(tri)
        normals.append(np.repeat(plane[None, :3], 3, axis=0))
    places, normals = np.concatenate(places), np.concatenate(normals)
    places[:, 2] += places[:, 1] * lean
    return places, normals


def add_prop(writer, scale: float) -> int:
    """Append the pistol's mesh to a GLB; returns the mesh's number."""
    gltf = writer.gltf
    first = len(gltf.setdefault("materials", []))
    gltf["materials"] += [dict(m) for m in MATERIALS]
    primitives = []
    for material in (STEEL, GRIP):
        blocks = [_block(*part[:4]) for part in _PARTS if part[4] == material]
        places = np.concatenate([b[0] for b in blocks]) * scale
        normals = np.concatenate([b[1] for b in blocks])
        primitives.append({"attributes": {
            "POSITION": writer.add(places.astype(np.float32), "VEC3", target=ARRAY_BUFFER, bounds=True),
            "NORMAL": writer.add(normals.astype(np.float32), "VEC3", target=ARRAY_BUFFER)}, "material": first + material})
    gltf.setdefault("meshes", []).append({"name": "Pistol", "primitives": primitives})
    return len(gltf["meshes"]) - 1
