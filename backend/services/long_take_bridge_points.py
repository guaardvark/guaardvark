"""Directions for a clip-by-clip long take, placed as symbols on its timeline.

A clip takes a heading: which way its character goes relative to the camera
(toward it, away from it, to the left, to the right). The join where a clip
begins takes a bridge point: how the take crosses from the clip before into
this one (straight on, the character turns, the camera turns, the motion comes
to rest, the motion sets off).

Each one is wording the video model reads with the clip's note, so setting or
clearing one changes what the clip is made from and the clip reads as out of
date until it is made again. A heading is also checked after the render: the
clip's measured camera motion (long_shot.clip_motion) either agrees with it or
does not, and the row says which. A bridge point that plans a change of pace
tells the join reading to expect it.

The wording follows what the take planner's prompt was measured to need: a
character the video model is not told keeps moving stands still or glides, and
a quick turn is asked for in plain words, never by a film term.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

# What the video model is told for each heading, and what the camera reading
# shows when the clip did it: which reading leads ("zoom" or "across") and its sign.
# A camera backing away in front of a walker shrinks the place toward the middle
# (zoom below zero); one following behind grows it. A camera sliding left sends
# the place to the right across the frame (across above zero).
HEADINGS: Dict[str, Dict[str, Any]] = {
    "toward": {
        "says": ("The character keeps coming straight toward the camera, facing it, without stopping, "
                 "while the camera moves backward in front of them at their pace."),
        "reads": ("zoom", -1),
    },
    "away": {
        "says": ("The character is seen from behind and keeps going straight away from the camera, without "
                 "stopping, while the camera follows behind them at their pace."),
        "reads": ("zoom", 1),
    },
    "left": {
        "says": ("The character is seen from the side and keeps going to the left, without stopping, while the "
                 "camera slides to the left alongside them and keeps them in the middle of the frame."),
        "reads": ("across", 1),
    },
    "right": {
        "says": ("The character is seen from the side and keeps going to the right, without stopping, while the "
                 "camera slides to the right alongside them and keeps them in the middle of the frame."),
        "reads": ("across", -1),
    },
}

# A bridge point sits on the join where a clip begins. "before" is told to the
# clip that ends there, "after" to the clip that begins there. "pace" is what
# the join reading expects: "even" (the same pace on both sides) or "changes"
# (a planned change, so a change of pace across the join is not a fault).
# "carries": the picture at the join may be the last frame of the clip before.
BRIDGES: Dict[str, Dict[str, Any]] = {
    "continue": {
        "after": "This carries straight on from the moment before at the same pace, with no pause and no fresh start.",
        "pace": "even",
        "carries": True,
    },
    "character_turn": {
        "after": ("At the very start the character turns around on the spot in one smooth movement, "
                  "and then keeps going the new way."),
        "pace": "changes",
    },
    "camera_turn": {
        "after": ("At the very start the camera swings quickly around the character to its new side "
                  "in one fast movement, and then steadies."),
        "pace": "changes",
    },
    "come_to_rest": {
        "before": ("Over the last moments the character slows down and comes to a stop, "
                   "and the camera settles and holds still."),
        "pace": "changes",
    },
    "start_moving": {
        "after": ("It opens with the character standing still and the camera holding; "
                  "then the character sets off and the camera starts moving with them."),
        "pace": "changes",
    },
}

# A camera reading under this many pixels a frame (at long_take_seams.FLOW_WIDTH
# across) is a camera that holds still: the level long_take_seams.pace counts as still.
STILL_PX = 0.05


def check_heading(value: Any) -> Optional[str]:
    """A heading as stored, None for none; ValueError when it is not one."""
    if value in (None, "", False):
        return None
    if value not in HEADINGS:
        raise ValueError(f"A clip heads one of: {', '.join(HEADINGS)}.")
    return str(value)


def check_bridge(value: Any) -> Optional[str]:
    """A bridge point as stored, None for none; ValueError when it is not one."""
    if value in (None, "", False):
        return None
    if value not in BRIDGES:
        raise ValueError(f"A bridge point is one of: {', '.join(BRIDGES)}.")
    return str(value)


def wording(rows: Sequence[Mapping[str, Any]], seg: Mapping[str, Any]) -> str:
    """What clip ``seg`` is told beside its note: how it opens (the bridge point
    where it begins), its heading, and how it ends (the bridge point where the
    next clip begins). Empty when it has none of them."""
    said: List[str] = []
    at = next((i for i, row in enumerate(rows) if row is seg or (seg.get("id") and row.get("id") == seg.get("id"))), None)
    # The first clip begins at no join, whatever its row carried when it was moved there.
    opens = BRIDGES.get(seg.get("bridge_point") or "", {}).get("after") if at != 0 else None
    if opens:
        said.append(opens)
    heading = HEADINGS.get(seg.get("heading") or "")
    if heading:
        said.append(heading["says"])
    if at is not None and at + 1 < len(rows):
        ends = BRIDGES.get(rows[at + 1].get("bridge_point") or "", {}).get("before")
        if ends:
            said.append(ends)
    return " ".join(said)


def heading_of(camera: Sequence[Sequence[float]]) -> Optional[Dict[str, float]]:
    """The camera motion of a clip as a heading reading: mean pixels a frame
    across and of zoom, from long_take_seams.scan's "camera" series."""
    rows = [row for row in camera if row is not None and len(row) >= 3]
    if not rows:
        return None
    return {"across": round(sum(float(r[0]) for r in rows) / len(rows), 4),
            "zoom": round(sum(float(r[2]) for r in rows) / len(rows), 4)}


def heading_read(reading: Optional[Mapping[str, Any]]) -> Optional[str]:
    """The heading a clip's camera reading shows: one of HEADINGS, "still" for a
    camera that holds, None without a reading. The larger of the two motions leads."""
    if not reading or "across" not in reading or "zoom" not in reading:
        return None
    across, zoom = float(reading["across"]), float(reading["zoom"])
    if max(abs(across), abs(zoom)) < STILL_PX:
        return "still"
    lead, value = ("across", across) if abs(across) > abs(zoom) else ("zoom", zoom)
    sign = 1 if value > 0 else -1
    return next(name for name, row in HEADINGS.items() if row["reads"] == (lead, sign))


def heading_kept(seg: Mapping[str, Any], moves: Optional[Mapping[str, Any]]) -> Optional[bool]:
    """Whether the clip as made went the way its heading asks; None when it has
    no heading or no reading of the file it holds."""
    if not seg.get("heading") or not moves:
        return None
    read = heading_read(moves.get("heading"))
    return None if read is None else read == seg["heading"]


def _still(moves: Mapping[str, Any], end: int, floors: Sequence[float]) -> bool:
    return float(moves["speed"][end]) < floors[0] and float(moves["zoom"][end]) < floors[1]


def bridge_kept(bridge: Optional[str], join: Optional[Mapping[str, Any]], before: Optional[Mapping[str, Any]],
                after: Optional[Mapping[str, Any]], floors: Sequence[float]) -> Optional[bool]:
    """Whether the two clips as made did what the bridge point between them asks.
    ``before`` and ``after`` are their motion readings (speed and zoom as
    [opening, closing, whole]), ``join`` the measured join, ``floors`` the
    speed and zoom under which an end counts as still. None when it cannot be
    told from the readings: a turn is not measured."""
    if bridge == "come_to_rest":
        return _still(before, 1, floors) if before else None
    if bridge == "start_moving":
        return _still(after, 0, floors) and not _still(after, 1, floors) if after else None
    if bridge == "continue":
        if not join:
            return None
        return not join.get("flagged") and not (join.get("pace") or {}).get("flagged")
    return None


def plans_pace_change(bridge: Optional[str]) -> bool:
    """Whether a change of pace across this bridge point is asked for, not a fault."""
    return BRIDGES.get(bridge or "", {}).get("pace") == "changes"
