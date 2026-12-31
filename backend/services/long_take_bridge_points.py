"""Directions for a clip-by-clip long take, placed as symbols on its timeline.

A clip takes a heading: which way its character goes relative to the camera
(toward it, away from it, to the left, to the right). The join where a clip
begins takes a bridge point: how the take crosses from the clip before into
this one (straight on, the character turns, the camera turns, the motion comes
to rest, the motion sets off).

Each one is wording the video model reads with the clip's note, so setting or
clearing one changes what the clip is made from and the clip reads as out of
date until it is made again. A bridge point that plans a change of pace tells
the join reading to expect it.

A heading also decides the view of the picture its clip opens on, for a
picture the take draws: the picture editor is told to show the character from
the front, from behind or from the side (picture_view). Measured 2026-12-25 on
a three-picture take at 832x480 on the four-step speed LoRA: from an opening
picture that shows a man from the front, the wording for "away", "left" and
"right" gave clips all but identical to "toward". The video model keeps the
view its opening picture shows, so a heading counts through the picture. The
same editor drew that man from behind, on the same street, from one sentence.
A turn is the clip between a picture in one view and the next picture in
another.

A heading is checked after the render against the clip's face reading
(long_shot.judge_faces: how many of the frames read show a frontal face).
The camera's own motion was tried first and dropped: with a walker filling
the middle of the frame, all four headings read as the same sideways drift.

The wording follows what the take planner's prompt was measured to need: a
character the video model is not told keeps moving stands still or glides, and
a quick turn is asked for in plain words, never by a film term.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

# For each heading: what the video model is told ("says") and how the picture
# editor is told to show the character in a picture the take draws ("view").
# The two side views are not offered. Measured 2026-12-25 on the same take, twice: the
# editor drew the man in profile (once three-quarter from behind, once facing the wrong
# side), and the clip made from that picture turned him to face the camera within two
# seconds, with a face that was not his, also when it was not told what he looks like from
# the front and was told not to turn. A side view needs a way to hold a face the opening
# picture shows only in profile.
HEADINGS: Dict[str, Dict[str, Any]] = {
    "toward": {
        "says": ("The character keeps coming straight toward the camera, facing it, without stopping, "
                 "while the camera moves backward in front of them at their pace."),
        "view": "seen from the front, coming toward the camera, the face toward us",
    },
    "away": {
        "says": ("The character is seen from behind and keeps going straight away from the camera, without "
                 "stopping and without ever turning around, the face never seen, while the camera follows "
                 "behind them at their pace."),
        "view": ("seen from behind, walking away from the camera: the back of the head and the back toward us, "
                 "the face not visible"),
    },
    "left": {
        "says": ("The character is seen from the side and keeps going to the left, without stopping and without "
                 "turning to face the camera, while the camera slides to the left alongside them and keeps "
                 "them in the middle of the frame."),
        "view": "seen from the side, in profile, facing and walking toward the left of the frame",
        "offered": False,
    },
    "right": {
        "says": ("The character is seen from the side and keeps going to the right, without stopping and without "
                 "turning to face the camera, while the camera slides to the right alongside them and keeps "
                 "them in the middle of the frame."),
        "view": "seen from the side, in profile, facing and walking toward the right of the frame",
        "offered": False,
    },
}

# A bridge point sits on the join where a clip begins. "before" is told to the
# clip that ends there, "after" to the clip that begins there. "pace" is what
# the join reading expects: "even" (the same pace on both sides) or "changes"
# (a planned change, so a change of pace across the join is not a fault).
# "turns": the clip that begins there opens in the view of the clip before and
# turns to its own, so the picture at the join shows the earlier view.
BRIDGES: Dict[str, Dict[str, Any]] = {
    "continue": {
        "after": "This carries straight on from the moment before at the same pace, with no pause and no fresh start.",
        "pace": "even",
    },
    "character_turn": {
        "after": ("At the very start the character turns around on the spot in one smooth movement, "
                  "and then keeps going the new way."),
        "pace": "changes",
        "turns": True,
    },
    # Not offered. Measured 2026-12-25 between a picture of a man from the front and one of
    # him from behind on the same street: this wording gave the same clip as character_turn
    # (he turned; the street stayed where it was). A camera that swings around someone needs
    # the picture it lands on to show the street behind the camera, which no picture here did.
    "camera_turn": {
        "after": ("At the very start the camera swings quickly around the character to its new side "
                  "in one fast movement, and then steadies."),
        "pace": "changes",
        "turns": True,
        "offered": False,
    },
    "come_to_rest": {
        "before": ("Over the last moments the character slows down and comes to a stop, "
                   "and the camera settles and holds still."),
        "pace": "changes",
        "holds": "before",
    },
    "start_moving": {
        "after": ("It opens with the character standing still and the camera holding; "
                  "then the character sets off and the camera starts moving with them."),
        "pace": "changes",
        "holds": "after",
    },
}

# A bridge point that "holds" also pins the picture at its join a second time
# in the clip on that side ("before": the clip that ends there, "after": the
# clip that begins there), this many frames from that end, so the clip is still
# over them. Wording alone did not do it (2026-12-25, a clip landing on a
# picture of another spot: told to come to a stop, it closed at 2.8 pixels a
# frame against a still level of 0.05). The second pin follows the quick turn
# of a single-pass take, which holds between two pins of one picture; pins
# fall on every fourth frame.
HOLD_FRAMES = 12

# A clip shows the character from the front when at least this share of the
# frames read hold a frontal face, and from behind or the side when none does.
FRONT_SHARE = 0.5


def check_heading(value: Any) -> Optional[str]:
    """A heading as stored, None for none; ValueError when it is not one."""
    if value in (None, "", False):
        return None
    if value not in offered_headings():
        raise ValueError(f"A clip heads one of: {', '.join(offered_headings())}.")
    return str(value)


def offered_headings() -> List[str]:
    """The headings a person can place: those whose trial held up."""
    return [name for name, row in HEADINGS.items() if row.get("offered", True)]


def check_bridge(value: Any) -> Optional[str]:
    """A bridge point as stored, None for none; ValueError when it is not one."""
    if value in (None, "", False):
        return None
    if value not in offered_bridges():
        raise ValueError(f"A bridge point is one of: {', '.join(offered_bridges())}.")
    return str(value)


def offered_bridges() -> List[str]:
    """The bridge points a person can place: those whose trial held up."""
    return [name for name, row in BRIDGES.items() if row.get("offered", True)]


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


def hides_face(seg: Mapping[str, Any]) -> bool:
    """Whether the clip shows its character from behind or from the side from
    start to end: it heads away, left or right and does not open with a turn.
    Measured 2026-12-25: a clip made from a picture of a man's back, told who
    he is from the front (white shirt, bow tie), walked away for two seconds,
    then turned him around with an invented face; a clip from a picture of him
    from the side did the same."""
    return seg.get("heading") in ("away", "left", "right") and not BRIDGES.get(seg.get("bridge_point") or "", {}).get("turns")


def turns_from_camera(seg: Mapping[str, Any]) -> bool:
    """Whether the clip is directed to show less of its character's face: it
    heads away or to a side, or opens with a turn."""
    return seg.get("heading") in ("away", "left", "right") or bool(
        BRIDGES.get(seg.get("bridge_point") or "", {}).get("turns"))


def picture_view(rows: Sequence[Mapping[str, Any]], k: int) -> Optional[str]:
    """The heading whose view picture ``k`` shows: that of the clip it opens,
    or of the clip before when a bridge point that turns sits at its join.
    None when that clip has no heading."""
    if not 0 <= k < len(rows):
        return None
    if k and BRIDGES.get(rows[k].get("bridge_point") or "", {}).get("turns"):
        return rows[k - 1].get("heading") or None
    return rows[k].get("heading") or None


def view_wording(rows: Sequence[Mapping[str, Any]], k: int) -> str:
    """What the picture editor is told about the character's view in picture ``k``; empty for none."""
    view = HEADINGS.get(picture_view(rows, k) or "", {}).get("view")
    return f"The character is {view}." if view else ""


def heading_read(faces: Optional[Mapping[str, Any]]) -> Optional[str]:
    """What a clip's face reading shows of its heading: "toward" when the
    character's frontal face is in FRONT_SHARE of the frames read or more,
    "away" when it is in none (from behind, or from the side: a profile is not
    a frontal face), None in between or without a reading."""
    if not faces or not faces.get("frames"):
        return None
    seen, frames = int(faces.get("seen") or 0), int(faces["frames"])
    if seen >= FRONT_SHARE * frames:
        return "toward"
    return "away" if seen == 0 else None


def heading_kept(seg: Mapping[str, Any], faces: Optional[Mapping[str, Any]]) -> Optional[bool]:
    """Whether the clip as made shows the character the way its heading asks;
    None when it has no heading or its faces were not read. A side view cannot
    be told from a back view by the face, so "left" and "right" are only ever
    found wrong (the face is toward the camera), never confirmed."""
    read = heading_read(faces)
    if not seg.get("heading") or read is None:
        return None
    if seg["heading"] in ("left", "right"):
        return False if read == "toward" else None
    return read == seg["heading"]


# An end of a clip counts as held still when it moves under the still level, or
# under this share of the clip's faster end: film grain alone reads near the
# level. Measured 2026-12-25 on one clip set to set off from rest: its opening
# read 0.051 pixels a frame against 3.29 at its close when held by the second
# pin, and 0.53 against 3.24 when only told in words.
HELD_SHARE = 0.1


def _still(moves: Mapping[str, Any], end: int, floors: Sequence[float]) -> bool:
    return all(float(moves[of][end]) < max(floor, HELD_SHARE * max(float(moves[of][0]), float(moves[of][1])))
               for of, floor in (("speed", floors[0]), ("zoom", floors[1])))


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
        return _still(after, 0, floors) and float(after["speed"][1]) >= floors[0] if after else None
    if bridge == "continue":
        if not join or not join.get("pace"):
            return None  # the pace across the join was not read
        return not join.get("flagged") and not join["pace"].get("flagged")
    return None


def plans_pace_change(bridge: Optional[str]) -> bool:
    """Whether a change of pace across this bridge point is asked for, not a fault."""
    return BRIDGES.get(bridge or "", {}).get("pace") == "changes"
