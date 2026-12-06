"""Reading the Socket.IO messages a phone sends, to hold back the few that run code.

A phone's live connection carries events inside it; the path alone says nothing. For a phone
without "Allow running code", every event is checked against code_routes.py: some wait for the
switch, an event nobody has reviewed is held back, and two are read first (an answer that
approves a tool card, a chat turn that names a tool to run). Frames that are not events pass
untouched, as do all messages of a phone that has the switch on.

Engine.IO frames: "4" + a Socket.IO packet is a message; over long-polling several frames are
joined with the record separator. A Socket.IO event packet is "2" (or "5<n>-" with binary
attachments), an optional "/namespace,", an optional ack id, then a JSON array [event, args…].
The event itself is always the text frame; its <n> attachments follow as binary frames (as
"b" + base64 over long-polling). Attachments of an event that was held back are dropped with
it, and a binary frame no text frame announced is not passed on (`Owed`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from . import code_routes

SEPARATOR = "\x1e"
REFUSED_EVENT = "remote_access:refused"


def parse_event(frame: str) -> Optional[tuple[str, list, str]]:
    """(event name, arguments, namespace) for an event frame; None for anything else."""
    if len(frame) < 3 or frame[0] != "4" or frame[1] not in "25":
        return None
    rest = frame[2:]
    if frame[1] == "5":
        head, dash, rest = rest.partition("-")
        if not dash or not head.isdigit():
            return None
    namespace = "/"
    if rest.startswith("/"):
        namespace, comma, rest = rest.partition(",")
        if not comma:
            return None
    start = 0
    while start < len(rest) and rest[start].isdigit():
        start += 1
    try:
        data = json.loads(rest[start:])
    except ValueError:
        return None
    if not isinstance(data, list) or not data or not isinstance(data[0], str):
        return None
    return data[0], data[1:], namespace


def attachments(frame: str) -> int:
    """How many binary frames follow this one as its attachments (a "5<n>-" or "6<n>-" packet)."""
    if len(frame) < 4 or frame[0] != "4" or frame[1] not in "56":
        return 0
    head, dash, _ = frame[2:].partition("-")
    return int(head) if dash and head.isdigit() else 0


def refusal_frame(namespace: str, message: str, event: str) -> str:
    """An event telling the phone's app why its message was not passed on."""
    ns = "" if namespace == "/" else namespace + ","
    return "42" + ns + json.dumps([REFUSED_EVENT, {"message": message, "code": "phone_code_not_allowed", "event": event}])


async def refusal(frame: str, pending_cards: Callable[[str], Awaitable[object]]) -> Optional[tuple[str, str, str]]:
    """(reason, event, namespace) when this frame is held back from a phone without the switch.

    `pending_cards(session_id)` returns what the backend says is waiting for that chat."""
    parsed = parse_event(frame)
    if parsed is None:
        return None
    event, args, namespace = parsed
    payload = args[0] if args and isinstance(args[0], dict) else {}
    why = code_routes.event_refusal(event)
    if why:
        return why, event, namespace
    if event == code_routes.CHAT_EVENT and code_routes.names_a_tool(payload):
        return code_routes.DIRECT_TOOL, event, namespace
    if event == code_routes.APPROVAL_EVENT and payload.get("approved"):
        session = payload.get("session_id")
        cards = await pending_cards(session) if isinstance(session, str) and session else None
        why = code_routes.card_refusal(cards)
        if why:
            return why, event, namespace
    return None


@dataclass
class Owed:
    """Binary frames a connection still owes after the text frames seen so far: attachments of
    events that were passed on, and of events that were held back. One per connection (a websocket,
    or a long-polling session, whose attachments may arrive in a later request than their event)."""
    expected: int = 0
    dropped: int = 0

    def text(self, frame: str, held: bool) -> None:
        if held:
            self.dropped += attachments(frame)
        else:
            self.expected += attachments(frame)

    def binary_passes(self) -> bool:
        """True for the next binary frame when it belongs to an event that was passed on."""
        if self.dropped:
            self.dropped -= 1
            return False
        if self.expected:
            self.expected -= 1
            return True
        return False


async def filter_payload(body: str, pending_cards, owed: Optional[Owed] = None) -> tuple[str, list[tuple[str, str, str]]]:
    """A long-polling POST body with the held-back frames removed, and what was held back.

    `owed` carries the attachment counts from this session's earlier requests."""
    owed = Owed() if owed is None else owed
    kept, held = [], []
    for frame in body.split(SEPARATOR):
        if frame.startswith("b"):
            # A base64 attachment: it goes where its event went, and nowhere when none announced it.
            if owed.binary_passes():
                kept.append(frame)
            continue
        r = await refusal(frame, pending_cards)
        owed.text(frame, r is not None)
        if r is None:
            kept.append(frame)
        else:
            held.append(r)
    return SEPARATOR.join(kept), held
