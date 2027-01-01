"""The human skeleton every figure gets: 52 bones, depth first, the order the
skeleton network writes a person in."""
from __future__ import annotations

FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")


def _bones() -> list[tuple[str, str | None]]:
    out: list[tuple[str, str | None]] = []

    def chain(parent, *names):
        for name in names:
            out.append((name, parent))
            parent = name

    chain(None, "Hips", "Spine", "Chest", "UpperChest", "Neck", "Head")
    for s in ("Left", "Right"):
        chain("UpperChest", s + "Shoulder", s + "UpperArm", s + "LowerArm", s + "Hand")
        for finger in FINGERS:
            chain(s + "Hand", *(f"{s}{finger}{i}" for i in (1, 2, 3)))
    for s in ("Left", "Right"):
        chain("Hips", s + "UpperLeg", s + "LowerLeg", s + "Foot", s + "Toes")
    return out


BONES = _bones()
NAMES = [name for name, _ in BONES]
INDEX = {name: i for i, name in enumerate(NAMES)}
PARENTS = [INDEX[parent] if parent else -1 for _, parent in BONES]
