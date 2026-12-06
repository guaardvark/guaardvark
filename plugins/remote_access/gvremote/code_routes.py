"""What a paired phone may not do until "Allow running code" is turned on for it.

The backend's own guard (backend/utils/auth_guard.py) decides between "this
machine or the key" and everyone else; a paired phone arrives with the key, so
that guard lets it do everything. This list is the narrower rule for phones:
anything that makes the machine run code or commands the caller chose, install
programs or packages, put code on disk that runs later, change what the machine
reaches on the network, or show its desktop. It is data, so a route the backend
gains is one line here.

Every other write route of the backend is listed in phone_safe_writes.txt once
it has been reviewed and found safe for a phone. A write under /api/ that is in
neither is one the backend gained since: it is held back like the rest (the
switch lets it through) until someone has looked, and route_audit.py names it.
Live-connection events work the same way (SAFE_EVENTS, HELD_EVENTS).

Reads pass unless a rule here holds them (the screen, files outside Guaardvark's
folders). phone_safe_reads.txt lists the reads that were looked at, so that
route_audit.py names one the backend gains; the proxy does not hold a read for
being new, because a page that cannot load is a worse answer than the risk.

A write of another extension installed in the same Guaardvark passes when that
extension's manifest lists it under "phone_safe_writes", and is held otherwise
(`Extensions`).

Downloading a model from one of Guaardvark's catalogues, and starting a research
run, are not held back: they run nothing the phone supplies, and Guaardvark's
Network Access already decides whether anything may be downloaded at all.

Each rule is (methods, kind, path, reason). `methods` is ANY, or WRITE for
everything but GET/HEAD/OPTIONS. `kind` is "exact", "prefix" or "regex", matched
on the path as the backend routes it (a trailing slash reaches the same view).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Optional

# Routes no phone may use, switch or not: Remote Access's own pages (a phone must not be able
# to pair another phone), and the routes that hand out or replace the machine key.
OWN_PREFIX = "/api/remote-access"
MACHINE_ONLY_PREFIXES = (OWN_PREFIX, "/api/auth/key")

ANY, WRITE = "any", "write"
_READS = ("GET", "HEAD", "OPTIONS")

RUNS = "It runs code or a command the phone supplies."
TOOLS = "It runs a tool or an agent directly, without the approval card chat shows."
MCP = "MCP servers are programs the machine starts, and their tools run with the caller as the approver."
SWARM = "It starts coding agents that work with their permission prompts off, merges their work or removes a folder."
DESKTOP = "It drives the mouse and keyboard of the agent's desktop, where a terminal is a shell."
WRITES = "It puts code on disk that the machine runs later."
SYNC = "It pulls code from another machine, or changes where code is pulled from."
BACKUP = "A backup holds the whole install and its secrets, and a restore overwrites code."
GUARD = "It turns off the check on incoming code, or lets held code in."
GRANT = "It lets tools run in chat without asking, or widens what they may reach."
RESTART = "It restarts Guaardvark, which loads whatever code is on disk."
INSTALL = "It downloads and installs programs or packages."
PICKLE = "It adds model files that can carry code."
TESTS = "It runs the install's test and diagnostic programs."
NETWORK = "It changes what this machine may reach on the network, or who may reach it."
SCREEN = "It opens the agent's desktop or shows its screen."
FILES = "It reads files on the machine outside Guaardvark's own folders."
PROGRAM = "It starts a program on the machine's own desktop."
UNREVIEWED = ("This action is newer than this version of Remote Access, and nobody has checked yet that it is safe "
              "to run from a phone.")
UNDECLARED = "The extension this action belongs to has not listed it as safe to run from a phone."

RULES: tuple[tuple[str, str, str, str], ...] = (
    # Code and commands, now.
    (ANY, "prefix", "/api/code-execution/", RUNS),
    (WRITE, "exact", "/api/tools/execute", TOOLS),
    (WRITE, "exact", "/api/tools/route-and-execute", TOOLS),
    (WRITE, "exact", "/api/chat/unified/direct-tool", TOOLS),
    (WRITE, "exact", "/api/agents/execute", TOOLS),
    (WRITE, "exact", "/api/agent/chat", TOOLS),
    (WRITE, "prefix", "/api/orchestrator/", TOOLS),
    (WRITE, "prefix", "/api/automation/", MCP),
    # Stopping a swarm stays possible from a phone.
    (WRITE, "regex", r"^/api/swarm/(?!cancel$).+", SWARM),
    (WRITE, "regex", r"^/api/websites/[^/]+/code-run$", SWARM),
    (WRITE, "exact", "/api/agent-control/execute", DESKTOP),
    (WRITE, "exact", "/api/agent-control/learn/input", DESKTOP),
    (WRITE, "regex", r"^/api/agent-control/learn/demonstrations/[^/]+/(steps|attempt)$", DESKTOP),
    (WRITE, "exact", "/api/agent-control/learn/attempt/respond", DESKTOP),
    (WRITE, "exact", "/api/agent-control/learn/start", DESKTOP),
    (WRITE, "exact", "/api/agent-control/learn/answer", DESKTOP),
    (WRITE, "exact", "/api/agent-control/calibrate", DESKTOP),
    (WRITE, "regex", r"^/api/agent-control/candidate-recipes/[^/]+/promote$", DESKTOP),
    # Stopping the display and the kill switch stay possible from a phone.
    (WRITE, "exact", "/api/agent-control/start-display", SCREEN),
    (WRITE, "prefix", "/api/agent-control/capture", SCREEN),
    # A read, and auto_start=1 on it opens the display.
    (ANY, "exact", "/api/agent-control/stream", SCREEN),
    # ?path= is any .json or .jsonl file or folder on the machine, and rows of it come back.
    (ANY, "exact", "/api/training/datasets/inspect", FILES),
    (WRITE, "exact", "/api/video-editor/open-in-shotcut", PROGRAM),
    (WRITE, "regex", r"^/api/varkvid/runs/[^/]+/open/[^/]+$", PROGRAM),
    # Code that runs later.
    (WRITE, "prefix", "/api/self-improvement/", WRITES),
    (WRITE, "prefix", "/api/self-code/", WRITES),
    (WRITE, "regex", r"^/api/self-edits/[^/]+/revert$", WRITES),
    # Restores files an agent tool changed, wherever on the machine they are.
    (WRITE, "regex", r"^/api/agent-undo/[^/]+/undo$", WRITES),
    (WRITE, "regex", r"^/api/system-map/findings/[^/]+/dispatch$", WRITES),
    (WRITE, "regex", r"^/api/files/(write|create|rename|mkdir|delete)$", WRITES),
    (WRITE, "prefix", "/api/scheduler/", WRITES),
    (WRITE, "prefix", "/api/interconnector/", SYNC),
    # The two reads that hand an install's code and records to another machine.
    (ANY, "regex", r"^/api/interconnector/sync/(files/)?pull$", SYNC),
    (WRITE, "prefix", "/api/cluster/", SYNC),
    (ANY, "prefix", "/api/backups", BACKUP),
    (ANY, "prefix", "/api/meta/backup/", BACKUP),
    (WRITE, "exact", "/api/meta/diagnostics/restore", BACKUP),
    (WRITE, "prefix", "/api/settings/inbound_guard", GUARD),
    (WRITE, "exact", "/api/settings/chat_tools_always_approved", GRANT),
    (WRITE, "exact", "/api/settings/confine_tool_paths", GRANT),
    (WRITE, "exact", "/api/settings/agent_taint_approval", GRANT),
    (WRITE, "exact", "/api/settings/model_code_network", GRANT),
    (WRITE, "exact", "/api/settings/profile", GRANT),
    (ANY, "prefix", "/api/reboot", RESTART),
    (WRITE, "exact", "/api/meta/run-tests", TESTS),
    (WRITE, "prefix", "/api/meta/selftest", TESTS),
    # The network: the body of network_access also carries model_code_network.
    (WRITE, "exact", "/api/settings/network_access", NETWORK),
    (WRITE, "exact", "/api/settings/web_access", NETWORK),
    (WRITE, "exact", "/api/auth/network-access", NETWORK),
    (WRITE, "exact", "/api/auth/trust-local-network", NETWORK),
    (WRITE, "exact", "/api/claude/config", NETWORK),
    # Installs. Starting and stopping a plugin that is already installed stays possible: it runs
    # that plugin's own script, and nothing here lets a phone put a new plugin on disk.
    (WRITE, "regex", r"^/api/plugins/[^/]+/install$", INSTALL),
    (WRITE, "regex", r"^/api/plugins/comfyui/(install|update|update/repair|update/restore-previous)$", INSTALL),
    (WRITE, "regex", r"^/api/plugins/[^/]+/config$", GRANT),
    (WRITE, "exact", "/api/plugins/refresh", INSTALL),
    (WRITE, "prefix", "/api/training/libraries/", INSTALL),
    (WRITE, "exact", "/api/voice/install-whisper", INSTALL),
    (WRITE, "exact", "/api/agent-control/install-display", INSTALL),
    (WRITE, "exact", "/api/agent-browser/install", INSTALL),
    (WRITE, "exact", "/api/update/apply", INSTALL),
    (WRITE, "exact", "/api/meta/docling/install", INSTALL),
    (WRITE, "regex", r"^/api/cast-library/(identity-check|train-adapter)/install$", INSTALL),
    (WRITE, "regex", r"^/api/batch-(image|video)/models/from-hf$", PICKLE),
    (WRITE, "regex", r"^/api/batch-(image|video)/models/user$", PICKLE),
)

_COMPILED = tuple((m, k, re.compile(p) if k == "regex" else p, why) for m, k, p, why in RULES)

# Chat asks before it runs these tools (requires_approval in backend/tools). A phone without the
# switch may answer the card only when every tool on it is in this list; any other tool, known or
# new, runs code, edits code or starts agents and waits for someone at the machine.
APPROVABLE_TOOLS = frozenset({
    "find_files", "update_memory", "delete_memory", "generate_identity",
    "outreach_approve_draft", "outreach_post_draft", "outreach_execute_intent",
})
CARD = "The tool on this card runs code, edits code or starts agents on the machine."
PLAN_TOOLS = "Approving a plan together with all its tools lets them run without their cards."
DIRECT_TOOL = TOOLS
STEP = DESKTOP

# Socket.IO events from the phone (socketio.py). Two are read before they are passed on: an answer
# to a tool card and a chat turn. HELD_EVENTS wait for the switch. Every other event the backend
# handles is in SAFE_EVENTS once it has been read; one in neither is held back as unreviewed, and
# route_audit.py names it.
APPROVAL_EVENT = "chat:tool_approval_response"
CHAT_EVENT = "chat:send"
STEP_EVENT = "agent:step_confirm"
HELD_EVENTS = {
    STEP_EVENT: STEP,
    # The answer steers what the agent does on its desktop next, as /api/agent-control/learn/answer does.
    "agent:learning_answer": DESKTOP,
    "cluster:routing_table": SYNC,
}
SAFE_EVENTS = frozenset({
    APPROVAL_EVENT, CHAT_EVENT, "chat:join", "chat:abort",
    # Ends a previewed desktop step instead of running it.
    "agent:step_correct",
    "voice:stream_start", "voice:stream_chunk", "voice:stream_end",
    "subscribe", "subscribe_health", "subscribe_gpu", "subscribe_plugins", "subscribe_swarm", "subscribe_changes",
    "gpu:intent", "callUser", "answerCall", "ice-candidate",
})
UNREVIEWED_EVENT = ("This live message is newer than this version of Remote Access, and nobody has checked yet that "
                    "it is safe to send from a phone.")


def event_refusal(event: str) -> Optional[str]:
    """Why a phone without the switch may not send this event at all, or None."""
    if event in HELD_EVENTS:
        return HELD_EVENTS[event]
    return None if event in SAFE_EVENTS else UNREVIEWED_EVENT

# Bodies that are read before they are passed on: a chat turn naming a tool to run, a plan
# approved together with its tools, and a task whose type makes it a code run (the type
# /api/websites/<id>/code-run gives the task it queues).
CHAT_PATH = "/api/chat/unified"
_PLAN_RE = re.compile(r"^/api/chat/plans/[^/]+/(approve|continue)$")
PLAN_TOOLS_MODE = "allow_plan_tools"
_TASK_RE = re.compile(r"^/api/tasks(/[^/]+)?$")
CODE_TASK_PREFIX = "website_code_"


SAFE_FILE = Path(__file__).with_name("phone_safe_writes.txt")
SAFE_READS_FILE = Path(__file__).with_name("phone_safe_reads.txt")
_PARAM = re.compile(r"<[^>]+>")
API = "/api/"


def normalize_rule(rule: str) -> str:
    """A Flask rule with its parameters reduced to <> (<path> for one that spans slashes), no trailing slash."""
    return _PARAM.sub(lambda m: "<path>" if m.group(0).startswith("<path") else "<>", rule).rstrip("/") or "/"


def _rule_regex(rule: str) -> re.Pattern:
    parts = re.split(r"(<path>|<>)", normalize_rule(rule))
    return re.compile("^" + "".join(".+" if p == "<path>" else "[^/]+" if p == "<>" else re.escape(p) for p in parts) + "$")


def parse_lines(lines: Iterable[object]) -> set[tuple[str, str]]:
    """(method, normalized rule) for every "METHOD /rule" line; blanks, comments and anything else are skipped."""
    found = set()
    for line in lines:
        parts = line.split("#", 1)[0].split() if isinstance(line, str) else []
        if len(parts) == 2 and parts[1].startswith("/"):
            found.add((parts[0].upper(), normalize_rule(parts[1])))
    return found


def load_safe(path: Path = SAFE_FILE) -> set[tuple[str, str]]:
    """(method, normalized rule) for every line of a reviewed list."""
    return parse_lines(path.read_text(encoding="utf-8").splitlines())


def _under(path: str, prefixes: Iterable[str]) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


class Extensions:
    """The other extensions installed in this Guaardvark: their URL prefixes, and the writes each
    one's manifest lists as safe for a phone. A line counts only under its own extension's prefixes."""

    def __init__(self, declared: Iterable[tuple[Iterable[str], Iterable[tuple[str, str]]]] = ()):
        prefixes: list[str] = []
        self.safe: set[tuple[str, str]] = set()
        self.misplaced: list[str] = []
        for own, lines in declared:
            own = [p.rstrip("/") for p in own if p.rstrip("/") != OWN_PREFIX]
            prefixes += own
            for method, rule in lines:
                if _under(rule, own):
                    self.safe.add((method, rule))
                else:
                    self.misplaced.append(f"{method} {rule}")
        self.prefixes = tuple(prefixes)
        self._patterns: dict[str, list[re.Pattern]] = {}
        for method, rule in self.safe:
            self._patterns.setdefault(method, []).append(_rule_regex(rule))

    def owns(self, path: str) -> bool:
        return _under(path, self.prefixes)

    def declared(self, method: str, path: str) -> bool:
        return any(rx.match(path) for rx in self._patterns.get(method.upper(), ()))


NO_EXTENSIONS = Extensions()


_SAFE: Optional[dict[str, list[re.Pattern]]] = None


def reviewed(method: str, path: str) -> bool:
    """True when this write matches a line of phone_safe_writes.txt."""
    global _SAFE
    if _SAFE is None:
        by_method: dict[str, list[re.Pattern]] = {}
        for m, rule in load_safe():
            by_method.setdefault(m, []).append(_rule_regex(rule))
        _SAFE = by_method
    p = path.rstrip("/") or "/"
    return any(rx.match(p) for rx in _SAFE.get(method.upper(), ()))


def refusal(method: str, path: str, extensions: Extensions = NO_EXTENSIONS) -> Optional[str]:
    """Why this request is not for a phone without the switch, or None when it may pass."""
    p = path.rstrip("/") or "/"
    why = _rule_refusal(method, p)
    if why:
        return why
    if method.upper() in _READS or not p.startswith(API) or p.startswith(MACHINE_ONLY_PREFIXES):
        return None
    if extensions.owns(p):
        return None if extensions.declared(method, p) else UNDECLARED
    return None if reviewed(method, p) else UNREVIEWED


def _rule_refusal(method: str, p: str) -> Optional[str]:
    for methods, kind, pattern, why in _COMPILED:
        if methods == WRITE and method.upper() in _READS:
            continue
        if kind == "exact":
            hit = p == pattern
        elif kind == "prefix":
            hit = p.startswith(pattern) or p == pattern.rstrip("/")
        else:
            hit = pattern.match(p) is not None
        if hit:
            return why
    return None


def body_is_read(method: str, path: str) -> bool:
    p = path.rstrip("/")
    if method.upper() in ("POST", "PUT", "PATCH") and _TASK_RE.match(p):
        return True
    return method.upper() == "POST" and (p == CHAT_PATH or _PLAN_RE.match(p) is not None)


def body_refusal(path: str, body: object) -> Optional[str]:
    """Why this JSON body is not for a phone without the switch, or None."""
    if not isinstance(body, dict):
        return None
    p = path.rstrip("/")
    if p == CHAT_PATH:
        return DIRECT_TOOL if names_a_tool(body) else None
    if _TASK_RE.match(p):
        return SWARM if str(body.get("type") or "").strip().lower().startswith(CODE_TASK_PREFIX) else None
    return PLAN_TOOLS if body.get("mode") == PLAN_TOOLS_MODE else None


def names_a_tool(chat_request: dict) -> bool:
    """True when a chat turn asks for a tool to be run directly (options.direct_tool)."""
    options = chat_request.get("options")
    holders = [chat_request] + ([options] if isinstance(options, dict) else [])
    return any(h.get("direct_tool") or h.get("direct_tool_params") for h in holders)


def card_tools(card: object) -> set[str]:
    """Every tool named on an approval card, wherever the card puts them."""
    found: set[str] = set()

    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and key in ("tool", "tool_name", "tools", "name"):
            found.add(value)

    for part in ("tools", "tool_calls", "tool", "tool_name"):
        if isinstance(card, dict) and part in card:
            walk(card[part], part)
    return found


def card_refusal(cards: object) -> Optional[str]:
    """Why a phone without the switch may not approve what is waiting, or None. Fails closed: a
    card that cannot be read, or names nothing, is refused."""
    if not isinstance(cards, list) or not cards:
        return CARD
    for card in cards:
        tools = card_tools(card)
        if not tools or not tools <= APPROVABLE_TOOLS:
            return CARD
    return None
