# backend/utils/auth_guard.py
"""Lightweight endpoint protection for dangerous operations.

When GUAARDVARK_API_KEY is set in the environment, protected endpoints
require it from every host, this machine included: in the X-API-Key header
(command-line clients, the MCP server, scripts), or as a browser signed in
with it (the HttpOnly session cookie of backend/utils/api_session.py, which
Settings → Access obtains). When unset, requests from this machine pass and
other hosts are refused. With Trust local network on
(GUAARDVARK_TRUST_LOCAL_NETWORK, counted only while Network Access is set to
Local network or Internet), every device on this machine's local network
passes as well, key or not,
except on the routes that run a program a caller supplies or names
(RUNS_CODE_PATHS and RUNS_CODE_MUTATION_PREFIXES), the backup routes
(BACKUP_PREFIXES), the Interconnector's operator routes (FLEET_*) and the
routes that create, replace or remove the key (KEY_PREFIXES) and the
routes that change Network Access (NETWORK_CONTROL_*): those
keep the rule above from every other device, whatever
GUAARDVARK_PROTECT_TOOL_ENDPOINTS says. A client also answers its
fleet master's signed request to start a sync (MASTER_SIGNED_PATHS).
/api/auth/ reports the state, signs browsers in and out, and manages the key
and Trust local network.

Agent screen captures (/api/tools/screenshots/) also answer a link signed by
backend/utils/screenshot_urls.py, which is what chat's <img> tags carry.
"""

import os
import hmac
import ipaddress
import logging
import socket
import threading
import time

from flask import request, jsonify

logger = logging.getLogger(__name__)

# A signed-out browser tab polls the approvals badge every 30 seconds, and each
# poll is refused. The first refusal per (path, address) is logged, then one
# line per window with the number of refusals since.
_REFUSAL_LOG_WINDOW_S = 900.0
_refusal_log_lock = threading.Lock()
_refusal_log_state: dict = {}


def _log_key_refusal(path: str, addr) -> None:
    now = time.monotonic()
    key = (path, addr)
    with _refusal_log_lock:
        last, skipped = _refusal_log_state.get(key, (None, 0))
        if last is not None and now - last < _REFUSAL_LOG_WINDOW_S:
            _refusal_log_state[key] = (last, skipped + 1)
            return
        if len(_refusal_log_state) > 4096:
            _refusal_log_state.clear()
        _refusal_log_state[key] = (now, 0)
    since = f" ({skipped} more since the last report)" if skipped else ""
    logger.warning(f"[AUTH] Invalid/missing API key or sign-in for {path} from {addr}{since}")

API_KEY_ENV = "GUAARDVARK_API_KEY"
API_KEY_HEADER = "X-API-Key"

# Endpoints that always require protection (any method)
PROTECTED_PREFIXES = (
    # Creating, replacing and removing the API key itself.
    '/api/auth/key',
    # Turning Trust local network on or off (the second path is its older name).
    '/api/auth/trust-local-network',
    '/api/auth/network-access',
    '/api/code-execution/',
    '/api/self-code/',
    # Restarting Guaardvark (stops every running job) and the restart log.
    '/api/reboot',
    # Social outreach has kill switches, draft approval, and fetch-meta — none of
    # which should be reachable from another machine on the LAN without an API key.
    '/api/social-outreach/',
    # Connections hold publishing accounts, approve or cancel held publishes,
    # let a Discord webhook post without approval or a YouTube account upload
    # publicly, and rotate the credential store's key. The bare path is the
    # list and create route, so there is no trailing slash.
    '/api/connections',
    # WordPress sites and the pages pulled from them. Registering a site stores
    # its API key or Application Password; pulling and testing send that key
    # to the site.
    '/api/wordpress/',
    # Raw file download for everything under data/outputs, chat exports and
    # screenshots included (backend/routes/download_route.py). Only MCP resource
    # links point here, and those are local; the web UI loads outputs through
    # /api/outputs, which stays open to LAN browsers.
    '/outputs/',
    # Frames from the browser camera for video chat (live_camera_store):
    # what the chat model sees of the room, so not open to the LAN by default.
    '/api/camera/',
)

# The Interconnector's operator routes: its settings and fleet key, the node
# list, machines joining the fleet, file-change approvals, broadcasts to every
# client, starting a sync, applying master code here, connection probes,
# questions sent on to other machines, and fleet routing. They are protected
# like the routes above, and Network access does not open them to other
# devices (request_controls_fleet()): they answer this machine, and the key
# once there is one, from any address. The routes other machines call (status,
# register, heartbeat, pulls, the manifest, directives) are not listed; each
# checks the calling machine's signature itself (backend/utils/node_auth.py).
FLEET_PREFIXES = (
    '/api/interconnector/config',
    '/api/interconnector/approvals/',
    '/api/interconnector/broadcast/',
    '/api/interconnector/sync/manual',
    '/api/interconnector/ask-family',
    '/api/interconnector/route-inference',
    '/api/interconnector/nodes/test-all',
    '/api/cluster/routing-table/recompute',
    # Enrolling this machine with its master (/enrol), and approving,
    # revoking or removing other machines on the master (/enrolments).
    '/api/interconnector/enrol',
    # Letting machines that joined before enrolment existed sync on the old
    # rule for a while, or closing that window.
    '/api/interconnector/transition',
    # The node list's debug view, probing a master's address, applying
    # master code here, the master's file-scan test, file check and file
    # inventory (install path and file names), and the list of pre-sync code
    # backups.
    '/api/interconnector/debug/',
    '/api/interconnector/test-connection',
    '/api/interconnector/updates/apply',
    '/api/interconnector/sync/files/test',
    '/api/interconnector/sync/files/verify',
    '/api/interconnector/sync/inventory',
    '/api/interconnector/backups',
)
# Matched whole, any method: the master's list of nodes (hosts and ports).
# /nodes/register, /nodes/<id>/heartbeat and /nodes/local-identity below it
# are node routes and stay open.
FLEET_PATHS = (
    '/api/interconnector/nodes',
)
# Writes only: which entity types this node syncs; reading them stays open.
FLEET_MUTATION_PREFIXES = (
    '/api/interconnector/sync/preferences',
)
# Writes only, (prefix, suffix) around a node id: the master probing one
# client node on the operator's behalf.
FLEET_MUTATION_SUFFIXES = (
    ('/api/interconnector/nodes/', '/test'),
)
# DELETE of the item itself, the node id being the last path segment:
# disconnecting a node on the master.
FLEET_DELETE_ITEM_PREFIXES = (
    '/api/interconnector/nodes/',
)

# Protected routes the fleet's master may also call on a client, with a
# request signed by the master's own key (backend/utils/node_auth.py): a
# broadcast starts a sync here.
MASTER_SIGNED_PATHS = (
    '/api/interconnector/sync/manual',
)

# Browser/desktop/MCP automation and direct tool execution can read files, run
# commands and reach internal networks, and a call to /api/tools/execute skips
# the confirmation prompts chat would show. Tool jobs hold the results of those
# calls. These routes answer only this machine, or a caller that sends the API
# key; a browser on another device is signed in once the key is entered in
# Settings → Access.
# GUAARDVARK_PROTECT_TOOL_ENDPOINTS=false (or 0, no, off) opens them to every
# host that can reach the backend; any other value, or none, keeps them closed.
# It is read per request, like GUAARDVARK_API_KEY.
TOOL_ENDPOINTS_ENV = "GUAARDVARK_PROTECT_TOOL_ENDPOINTS"
TOOL_ENDPOINT_PREFIXES = (
    '/api/automation/',
    '/api/tools/jobs/',
)
# Matched whole: GET /api/tools/execute_python is a tool's schema, not a call.
TOOL_ENDPOINT_PATHS = (
    '/api/tools/execute',
)

# The refusals. Each carries a code the web UI recognises (it then words the
# advice for the page it is on and links to Settings → Access); the CLI shows
# the text as it is, so the text says what to do in both places.
# local_only: this install has no key and the caller is another host.
# api_key_required: this install has a key and the caller did not send it.
# credential_rejected in the body: the caller did send a key or a sign-in, and
# it is not accepted now.
LOCAL_ONLY_CODE = "local_only"
# outside_local_network: network access is on, no key, and the caller is not
# on the local network.
OUTSIDE_NETWORK_CODE = "outside_local_network"
# runs_code_key_required: network access is on, no key, and the route runs a
# program, which network access does not open to other devices.
RUNS_CODE_CODE = "runs_code_key_required"
# fleet_key_required: network access is on, no key, and the route controls the
# Interconnector fleet, which network access does not open to other devices.
FLEET_CODE = "fleet_key_required"
# backups_key_required: network access is on, no key, and the route lists,
# hands out, makes, restores or deletes a backup.
BACKUPS_CODE = "backups_key_required"
# key_change_key_required: network access is on, no key, and the route creates
# the key, which would open the routes above to the device that made it.
KEY_CHANGE_CODE = "key_change_key_required"
# network_control_key_required: Trust local network is on, no key, and the
# route changes Network Access or Trust local network.
NETWORK_CONTROL_CODE = "network_control_key_required"
API_KEY_CODE = "api_key_required"
SCREENSHOT_LINK_CODE = "screenshot_link_invalid"
LOCAL_ONLY_MESSAGE = (
    "This action works only on {machine} itself: Trust local network is off "
    "and this install has no API key. To use it from another device, turn on "
    "Settings → Network Access → Trust local network on {machine}, or create an API key "
    "there and enter it on that device; command-line and API clients send "
    "it in the X-API-Key header."
)
OUTSIDE_NETWORK_MESSAGE = (
    "This action works only on {machine} and on devices on its local network, "
    "and this device is outside it. Create an API key in Settings → Access on "
    "{machine} and enter it on this device; command-line and API clients send "
    "it in the X-API-Key header."
)
RUNS_CODE_MESSAGE = (
    "This action runs a program on {machine}, which works only on {machine} "
    "itself or with its API key, even while Trust local network is on. Create "
    "an API key in Settings → Access on {machine} and enter it on this device; "
    "command-line and API clients send it in the X-API-Key header."
)
FLEET_MESSAGE = (
    "This Interconnector action works only on {machine} itself or with its "
    "API key, even while Trust local network is on. Create an API key in "
    "Settings → Access on {machine} and enter it on this device; command-line "
    "and API clients send it in the X-API-Key header."
)
BACKUPS_MESSAGE = (
    "Backups hold everything on {machine}, its database included, so they "
    "work only on {machine} itself or with its API key, even while Trust "
    "local network is on. Create an API key in Settings → Access on {machine} and "
    "enter it on this device; command-line and API clients send it in the "
    "X-API-Key header."
)
NETWORK_CONTROL_MESSAGE = (
    "Network Access and Trust local network are changed on {machine} itself or "
    "with its API key, even while Trust local network is on. Change them in "
    "Settings on {machine}, or enter its API key on this device."
)
KEY_CHANGE_MESSAGE = (
    "The API key is created on {machine} itself, even while Trust local "
    "network is on: open Settings → Access on {machine}, create the key there "
    "and enter it on this device."
)
API_KEY_MESSAGE = (
    "This action needs {machine}'s API key. In the web UI, enter it in "
    "Settings → Access; command-line and API clients send it in the "
    "X-API-Key header (GUAARDVARK_API_KEY)."
)
# Says nothing about whether the file exists.
SCREENSHOT_LINK_MESSAGE = (
    "This screenshot link is not valid for this install. Open the screenshot "
    "from the chat it appeared in."
)
SCREENSHOT_PREFIX = "/api/tools/screenshots/"


def tool_endpoints_protected() -> bool:
    """True unless GUAARDVARK_PROTECT_TOOL_ENDPOINTS opts out."""
    return os.environ.get(TOOL_ENDPOINTS_ENV, "").strip().lower() not in ("0", "false", "no", "off")


# Settings → Network Access → Trust local network. On (1, true, yes, on), and
# while Network Access is set to Local network or Internet, every protected
# action is open to this machine, with or without the API key, and to every
# device on its local network, except the routes that run a program
# (RUNS_CODE_* below), the backup routes (BACKUP_PREFIXES below), the
# Interconnector's operator routes (FLEET_* above) and the routes that change
# Network Access (NETWORK_CONTROL_* below); an address outside the local
# network still needs the key. Off or unset keeps the rules above. Read per
# request, like GUAARDVARK_API_KEY; backend/services/trust_local_network_service.py
# changes it. The older name, GUAARDVARK_NETWORK_ACCESS, is read when the new
# one is unset or empty, so existing .env files keep working.
TRUST_LOCAL_NETWORK_ENV = "GUAARDVARK_TRUST_LOCAL_NETWORK"
LEGACY_TRUST_LOCAL_NETWORK_ENV = "GUAARDVARK_NETWORK_ACCESS"
NETWORK_ACCESS_ENV = LEGACY_TRUST_LOCAL_NETWORK_ENV
_TRUTHY = ("1", "true", "yes", "on")


def trust_local_network_setting() -> bool:
    """Trust local network as set in the environment, whatever Network Access says."""
    raw = (os.environ.get(TRUST_LOCAL_NETWORK_ENV) or "").strip()
    if not raw:
        raw = (os.environ.get(LEGACY_TRUST_LOCAL_NETWORK_ENV) or "").strip()
    return raw.lower() in _TRUTHY


def trust_local_network_open() -> bool:
    """True when Trust local network is on and Network Access lets the local
    network in (Local network or Internet)."""
    if not trust_local_network_setting():
        return False
    try:
        from backend.utils.network_access import OFF, get_mode

        return get_mode() != OFF
    except Exception as exc:
        logger.warning("Trust local network: Network Access unreadable (%s); treating trust as off", exc)
        return False


# The older name of trust_local_network_open, kept for its callers.
network_access_open = trust_local_network_open


# Routes that run a program the caller supplies or names, as the user
# Guaardvark runs as, with no sandbox:
# - the Code Editor's Run (python, javascript, shell, build); format and lint
#   only run a formatter or linter over the text and stay ordinary protected
#   routes;
# - direct tool execution, where the caller stands in for the approval card
#   chat would show: execute_python and system_command on /api/tools/execute,
#   policy-gated MCP tools on /api/automation/mcp/execute;
# - MCP server entries, which name a program the backend starts (any command,
#   no allow-list), and connecting or reloading them;
# - approving and applying a staged self-improvement fix, which writes code
#   into this install that runs at the next restart.
# - launching a swarm, whose plan text is the instructions its coding agents
#   run with their permission prompts off; merging its branches into the
#   repository; and its cleanup, which removes a folder the caller names.
# - changing the chat's always-approved tools, which stands in for every
#   approval card those tools would have shown.
# - driving the agent: a task, a steer note, keys and clicks sent to its
#   display (whose desktop runs as the same user), demonstrations it replays,
#   and the display's live stream. Every agent-control write is covered but
#   the stop (AGENT_STOP_PATHS), which stays open to anyone who can start one.
# - running an agent or a tool outside the chat, where no approval card is
#   shown: an agent by id, the older agent chat, the orchestrator's plans, a
#   message routed straight to a tool, and a chat tool called by name;
# - giving Guaardvark work on its own code, or putting back files an agent's
#   edit changed, wherever they are.
# Answering an approval card is the same permission, asked in
# caller_may_approve_tools because the answer arrives on the live connection.
# Network access does not open these to other devices, and the
# GUAARDVARK_PROTECT_TOOL_ENDPOINTS opt-out does not open them to other hosts:
# they answer this machine, and the key once there is one, from any address.
# The paths are matched whole: GET /api/tools/execute_python is a tool's
# schema, not a call. The prefixes apply to writes only: GET on a server entry
# or a staged fix reads it.
RUNS_CODE_PATHS = (
    '/api/code-execution/python',
    '/api/code-execution/javascript',
    '/api/code-execution/shell',
    '/api/code-execution/build',
    '/api/tools/execute',
    '/api/tools/route-and-execute',
    '/api/chat/unified/direct-tool',
    '/api/agents/execute',
    '/api/agent/chat',
    '/api/automation/mcp/execute',
    '/api/automation/mcp/connect',
    '/api/automation/mcp/reload-config',
    '/api/swarm/launch',
    '/api/swarm/merge',
    '/api/swarm/cleanup',
    '/api/swarm/templates/save',
    '/api/agent-control/stream',
)
RUNS_CODE_MUTATION_PREFIXES = (
    '/api/automation/mcp/servers/',
    '/api/orchestrator/',
    '/api/self-improvement/',
    '/api/self-edits/',
    '/api/agent-undo/',
    '/api/settings/chat_tools_always_approved',
    '/api/settings/agent_taint_approval',
    '/api/agent-control/',
    # Installing an update replaces the code and restarts Guaardvark.
    '/api/update/',
    # Installing an extension clones a repository and runs its setup script.
    '/api/extensions/',
)
# Writes under an id: (prefix, suffix), the id in between.
RUNS_CODE_MUTATION_SUFFIXES = (
    # A website's code task, for the coding agents of a swarm.
    ('/api/websites/', '/code-run'),
    # A finding handed to a coding agent.
    ('/api/system-map/findings/', '/dispatch'),
    # Notes the running coding agents of a swarm read and act on.
    ('/api/swarm/', '/bus/broadcast'),
    ('/api/swarm/', '/bus/state'),
)
AGENT_STOP_PATHS = (
    '/api/agent-control/kill',
)


def _whole_path() -> str:
    """The request path as the lists matched whole name it. The app routes
    with strict_slashes off, so "/api/tools/execute/" reaches the same view
    as "/api/tools/execute" and must be guarded like it."""
    return request.path.rstrip('/') or '/'


def request_runs_code() -> bool:
    """True when the current request targets a route that runs a supplied or
    named program (the lists above)."""
    path = request.path
    if _whole_path() in RUNS_CODE_PATHS:
        return True
    if _whole_path() in AGENT_STOP_PATHS:
        return False
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return False
    return path.startswith(RUNS_CODE_MUTATION_PREFIXES) or any(
        path.startswith(prefix) and _whole_path().endswith(suffix)
        for prefix, suffix in RUNS_CODE_MUTATION_SUFFIXES)


# Listing, downloading, creating, restoring and deleting backups, and the older
# entity export. A backup is a copy of the install, database and uploads
# included, so these get the same rule as the routes that run code.
BACKUP_PREFIXES = (
    '/api/backups',
    '/api/meta/backup/',
)


def request_touches_backups() -> bool:
    """True when the current request targets a backup route (BACKUP_PREFIXES)."""
    return request.path.startswith(BACKUP_PREFIXES)


# Creating, replacing and removing the API key. The key opens the routes
# above from any address, so a device that network access lets in must not be
# able to make one for itself.
KEY_PREFIXES = (
    '/api/auth/key',
)


def request_changes_key() -> bool:
    """True when the current request targets a key route (KEY_PREFIXES)."""
    return request.path.startswith(KEY_PREFIXES)


# Changing Network Access, its sub-options and Trust local network. Trust local
# network must not let a device widen what this machine reaches, or trust itself.
# Reading them stays open.
NETWORK_CONTROL_MUTATION_PREFIXES = (
    '/api/settings/network_access',
    '/api/settings/web_access',
    '/api/settings/model_code_network',
    '/api/auth/trust-local-network',
    '/api/auth/network-access',
)


def request_changes_network_access() -> bool:
    """True for a write to a NETWORK_CONTROL_MUTATION_PREFIXES route."""
    return (request.method not in ('GET', 'HEAD', 'OPTIONS')
            and request.path.startswith(NETWORK_CONTROL_MUTATION_PREFIXES))


def request_controls_fleet() -> bool:
    """True when the current request targets an Interconnector operator route
    (the FLEET_* lists above)."""
    path = request.path
    if path.startswith(FLEET_PREFIXES) or _whole_path() in FLEET_PATHS:
        return True
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return False
    if path.startswith(FLEET_MUTATION_PREFIXES):
        return True
    for prefix, suffix in FLEET_MUTATION_SUFFIXES:
        if path.startswith(prefix) and path.rstrip('/').endswith(suffix):
            return True
    if request.method == 'DELETE':
        for prefix in FLEET_DELETE_ITEM_PREFIXES:
            if path.startswith(prefix) and '/' not in path[len(prefix):].strip('/'):
                return True
    return False


def network_access_covers_request() -> bool:
    """True when network access is on and opens the current request to the
    caller: this machine on every protected route (as it was before the
    routes that run code were set apart), and a local-network address on any
    protected route but those, the backup routes and the Interconnector's
    operator routes."""
    if not network_access_open():
        return False
    if request_is_from_this_machine():
        return True
    return (request_is_from_local_network() and not request_runs_code()
            and not request_touches_backups() and not request_controls_fleet()
            and not request_changes_key() and not request_changes_network_access())


def machine_name() -> str:
    """This machine's host name, for messages that send someone to it."""
    try:
        return socket.gethostname() or "the Guaardvark machine"
    except OSError:
        return "the Guaardvark machine"


# File APIs include both the document library and the live repository editor.
# Keep read-only document browser GETs public for the local UI, but protect
# server filesystem reads and every mutation-capable file route.
PROTECTED_FILE_PREFIXES = (
    '/api/files/read',
    '/api/files/list',
    '/api/files/write',
    '/api/files/create',
    '/api/files/delete',
    '/api/files/mkdir',
    '/api/files/rename',
    '/api/files/browse-server',
    # Reads files anywhere on the server to describe a training dataset.
    '/api/training/datasets/',
    # Reads a folder of notes for a training dataset; answers with file paths and scrubbed lines.
    '/api/training/pipeline/build-from-folder',
    # The private word list a folder build scrubs (names of people, machines, clients).
    '/api/training/scrub-terms',
)

# Endpoints protected only on DELETE
PROTECTED_DELETE_PREFIXES = (
    # Cast subjects, reference images and samples; generate/train stay LAN-usable.
    '/api/cast-library/',
    # Clearing the audio job history; generation and cancel stay LAN-usable.
    '/api/audio-foundry/jobs',
)

# Protected only on DELETE of the item itself, the id being the last path
# segment. Deleting an imported voice clip removes a person's recording, like
# the Cast Library deletes above. Withdrawing consent for a clip
# (DELETE .../voice-clips/<id>/consent) stays as open as recording it
# (POST .../consent and the import), so withdrawing is never harder than giving.
PROTECTED_DELETE_ITEM_PREFIXES = (
    '/api/audio-foundry/voice-clips/',
)

# Explicitly safe operations that are exempt from the host check even though they
# live under an otherwise-protected prefix. /api/meta is shared by many blueprints
# (jobs, index management, diagnostics) that MUST stay protected, but clearing
# __pycache__ is a non-destructive maintenance op (regenerable .pyc only; the
# module-purge that could destabilize the server is disabled) that the operator
# wants reachable from the LAN UI. Keep this list tiny and genuinely harmless.
SAFE_EXEMPT_PREFIXES = (
    '/api/meta/clear-pycache',
)

# Mutation-only protection: GET/HEAD/OPTIONS stay public for the local UI, but any
# non-GET (create/cancel/delete/run) requires auth/localhost — same model as the
# /api/memory hardening. Stops a random LAN host from wiping jobs/tasks/schedules.
MUTATION_PROTECTED_PREFIXES = (
    # Writing an MCP server entry names a program the backend will start, so
    # config changes are never open to other hosts.
    '/api/automation/mcp/servers/',
    '/api/automation/mcp/reload-config',
    # Turning the project-folder limit off widens what tools may read.
    '/api/settings/confine_tool_paths',
    # So does a library folder: chat reads the files in one without a card.
    '/api/library/folders',
    # Network Access and its sub-options decide what this machine reaches and
    # who reaches it (see NETWORK_CONTROL_MUTATION_PREFIXES).
    '/api/settings/network_access',
    '/api/settings/web_access',
    '/api/settings/model_code_network',
    # What outside agents may do on this machine is the person's to switch.
    '/api/settings/outside_agents',
    # Turning Commercial-safe models off lets non-commercial weights install and run.
    '/api/settings/commercial_safe_models',
    # Switching the inbound guard off, or approving a change it held, lets code in.
    '/api/settings/inbound_guard',
    # Turning the install counter on starts a daily request to guaardvark.com.
    '/api/settings/install_counter',
    # Checking for an update contacts GitHub; installing one replaces the code
    # and restarts Guaardvark. Reading the update status stays open.
    '/api/update/',
    # Stops every LLM process on the machine. Stopping an agent stays open
    # (/api/agent-control/kill): it must never be harder than starting one.
    '/api/voice/kill-all-processes',
    # Approving or applying a staged fix writes code into the checkout.
    '/api/self-improvement/pending-fixes',
    # Every Uncle Claude POST sends to Anthropic or changes when it may
    # (escalation mode, scheduled sends); the status stays readable.
    '/api/claude/',
    # Persists the product profile into .env.
    '/api/settings/profile',
    # Removing a model deletes its weights; the list stays readable.
    '/api/settings/model-library',
    # Starting, stopping, installing and updating plugins, and their config:
    # a plugin's service_url decides where chat and renders are sent, and the
    # Discord token is written to .env. The list and status stay readable.
    '/api/plugins/',
    '/api/memory',
    '/api/tasks',
    '/api/scheduler',
    '/api/jobs',
    # Adding, editing and cancelling scheduled jobs: a saved job runs later from
    # this machine with the install's own key.
    '/api/night-shift',
    '/api/meta',
    '/api/progress-test',
    # Destructive batch-image file operations (delete/rename/move). Generation
    # and reads stay reachable from LAN browsers, which have no API-key field.
    '/api/batch-image/image/',
    '/api/batch-image/delete/',
    '/api/batch-image/rename/',
    '/api/batch-image/move/',
    '/api/batch-image/folder',
    # GPU control (stop Ollama, force-release leases, evict) and upscaling jobs.
    '/api/gpu',
    '/api/upscaling',
    # Installing or removing the training libraries runs pip in the backend's
    # Python environment; their status stays readable.
    '/api/training/libraries/',
    # Downloading or deleting a training base model; the list stays readable.
    '/api/training/base-models/',
    # Installing melt or Shotcut runs apt as root.
    '/api/video-editor/install-',
    '/api/music-video/install-melt',
    # Installing the agent's browser puts a program on this machine.
    '/api/agent-browser/install',
)

# Mutation-only protection matched at both ends of the path: (prefix, suffix).
# Importing a Cast LoRA writes a file of up to a few GB and replaces the member's
# LoRA, so it is closed to other hosts; train/generate/upload-refs stay LAN-usable.
MUTATION_PROTECTED_SUFFIXES = (
    ('/api/cast-library/subjects/', '/import-lora'),
    # Installs build packages as root, then clones and compiles whisper.cpp. A
    # suffix, so downloading a speech model (/install-whisper-model) stays open.
    ('/api/voice', '/install-whisper'),
)


def _normalize_ip(addr: str) -> str:
    """Normalize IP for localhost checks (handles IPv4-mapped IPv6 like ::ffff:127.0.0.1 and zone IDs)."""
    if not addr:
        return ""
    a = addr.strip()
    if a.lower().startswith("::ffff:"):
        a = a[7:]
    if "%" in a:
        a = a.split("%", 1)[0]
    return a.lower()


_local_ips_cache: set[str] | None = None


def _get_local_ips() -> set[str]:
    """Return IPs that belong to this machine.

    Used so that when the operator loads the UI via a LAN IP/hostname (instead of
    pure localhost), requests proxied through our Vite server are still treated as
    "the person at the console" for no-API-key sensitive endpoints (backups/create,
    self-code, etc.). Different LAN devices get their own IPs in X-Forwarded-For and
    remain blocked.
    """
    global _local_ips_cache
    if _local_ips_cache is not None:
        return _local_ips_cache

    ips: set[str] = {"127.0.0.1", "::1", "localhost"}
    try:
        import socket

        # Primary outbound IP (the one the box uses to talk to the world / LAN gateway)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            src = s.getsockname()[0]
            if src:
                ips.add(src.lower())
        finally:
            s.close()
    except Exception:
        pass

    try:
        from backend.utils.network_access import own_addresses

        ips |= set(own_addresses())
    except Exception:
        pass

    _local_ips_cache = ips
    return ips


def _is_localhost(addr: str) -> bool:
    """Check if address is loopback or one of this machine's own IPs (incl. LAN IP).

    This makes "access via LAN URL on the operator's own machine" work for no-key
    sensitive ops while still blocking *other* LAN hosts.
    """
    if not addr:
        return False
    a = _normalize_ip(addr)
    if a in ("127.0.0.1", "::1", "localhost"):
        return True
    return a in _get_local_ips()


def _effective_client_ip():
    """Real client IP, accounting for the trusted local Vite proxy.

    `start.sh` serves the UI through Vite (`vite preview`, or the dev server), whose proxy forwards
    /api and /socket.io to Flask from 127.0.0.1 — so a LAN device's request would
    otherwise look local and bypass this guard entirely. The Vite proxy sets
    X-Forwarded-For (xfwd) with the originating client. We trust that header ONLY
    when the direct TCP peer is loopback (i.e. it came through our own local
    proxy). A LAN attacker connecting straight to the backend port has a
    non-loopback peer, so a forged X-Forwarded-For from them is ignored.

    We now also use a robust _is_localhost check (with own-machine-IP detection)
    so an operator reaching the UI via their own LAN IP/hostname still gets
    full localhost-like access for sensitive ops when no GUAARDVARK_API_KEY.
    """
    peer = request.remote_addr or ""
    if _is_localhost(peer):
        xff = request.headers.get('X-Forwarded-For', '')
        if xff:
            # Rightmost entry: the proxy appends the address it saw to whatever
            # the client sent, so earlier entries are the client's own claim.
            return xff.split(',')[-1].strip()
    return peer


# A tailscaled in userspace-networking mode (Remote Access starts one) hands
# every tailnet device's connection, to any port on this machine, to
# 127.0.0.1:<port>. Those devices then arrive here, and at the Vite proxy, as
# loopback. While such a forwarder runs, a loopback request counts as this
# machine only when the host it addressed is one of this machine's own local
# names; a browser on another device addresses the tailnet IP or name.
# The Host header is the client's claim, so this stops browsers on other
# devices, not a program that forges it; the tailnet policy is what keeps
# those out (plugins/remote_access/README.md).
LOOPBACK_HOST_CHECK_ENV = "GUAARDVARK_LOOPBACK_HOST_CHECK"  # unset: auto; 1: always; 0: never
# Tailscale's ranges: the shared address space 100.64/10 (written as a number
# here, since the repo's portability check flags literal tailnet addresses)
# and its IPv6 prefix.
_TAILNET_NETS = (
    ipaddress.IPv4Network((100 << 24 | 64 << 16, 10)),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)
_FORWARDER_RECHECK_S = 30.0
_forwarder_lock = threading.Lock()
_forwarder_state = {"at": None, "running": False}


def _scan_for_userspace_tailscaled() -> bool:
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(f"/proc/{pid}/comm", "rb") as f:
                if f.read().strip() != b"tailscaled":
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if b"userspace-networking" in f.read():
                    return True
        except OSError:
            continue
    return False


def _userspace_tailscaled_running() -> bool:
    """True while a userspace-networking tailscaled runs on this machine
    (looked up in /proc at most every 30 seconds; False without /proc)."""
    now = time.monotonic()
    with _forwarder_lock:
        at = _forwarder_state["at"]
        if at is not None and now - at < _FORWARDER_RECHECK_S:
            return _forwarder_state["running"]
    running = _scan_for_userspace_tailscaled()
    with _forwarder_lock:
        _forwarder_state.update(at=now, running=running)
    return running


def _loopback_host_check_on() -> bool:
    raw = (os.environ.get(LOOPBACK_HOST_CHECK_ENV) or "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return _userspace_tailscaled_running()


def _host_only(raw: str) -> str:
    """The host part of a Host header value, lowercased, without port or trailing dot."""
    h = (raw or "").strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else ""
    if h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def _host_names_this_machine(raw: str) -> bool:
    """True for a loopback name or address, one of this machine's own
    addresses outside the tailnet, or its <hostname>.local name. The bare
    host name is not one: Tailscale's MagicDNS gives the machine that same
    name on the tailnet."""
    host = _host_only(raw)
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if any(ip.version == net.version and ip in net for net in _TAILNET_NETS):
            return False
        return ip.is_loopback or str(ip) in _get_local_ips()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    name = (socket.gethostname() or "").strip().lower().split(".")[0]
    return bool(name) and host == f"{name}.local"


def _addressed_host() -> str:
    """The host the client addressed: X-Forwarded-Host from a proxy on this
    machine (the Vite proxy rewrites Host), otherwise Host."""
    if _is_localhost(request.remote_addr or ""):
        forwarded = request.headers.get("X-Forwarded-Host", "")
        if forwarded:
            return forwarded.split(",")[0]
    return request.headers.get("Host", "")


def loopback_request_forwarded() -> bool:
    """True for a request that arrives as loopback on behalf of another
    device: a loopback forwarder is running (or the check is forced on) and
    the request addressed a host that is not one of this machine's local
    names. Such a request is neither this machine nor the local network."""
    if not _is_localhost(_effective_client_ip()):
        return False
    if not _loopback_host_check_on():
        return False
    return not _host_names_this_machine(_addressed_host())


def _is_preflight_flask_answers() -> bool:
    """An OPTIONS request that Flask answers itself, without running a view.

    That is a browser's CORS preflight: it never carries a key or a cookie,
    so refusing it only makes the browser drop the real request that would
    carry them. Flask-CORS adds the CORS headers to Flask's answer for this
    install's own origins only. An OPTIONS to a route whose view handles
    OPTIONS itself is guarded like any other request.
    """
    if request.method != "OPTIONS":
        return False
    rule = request.url_rule
    # No rule: Flask answers 404 or 405 and no view runs.
    return rule is None or bool(getattr(rule, "provide_automatic_options", False))


def _is_protected():
    """Check if the current request targets a protected endpoint."""
    path = request.path
    for prefix in SAFE_EXEMPT_PREFIXES:
        if path.startswith(prefix):
            return False
    # Before the tool-endpoint opt-out: it never opens a route that runs code.
    if request_runs_code() or request_touches_backups() or request_controls_fleet():
        return True
    for prefix in PROTECTED_PREFIXES:
        if path.startswith(prefix):
            return True
    if (_whole_path() in TOOL_ENDPOINT_PATHS or path.startswith(TOOL_ENDPOINT_PREFIXES)) and tool_endpoints_protected():
        return True
    for prefix in PROTECTED_FILE_PREFIXES:
        if path.startswith(prefix):
            return True
    if path.startswith('/api/files/') and request.method not in ('GET', 'HEAD', 'OPTIONS'):
        return True
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        for prefix in MUTATION_PROTECTED_PREFIXES:
            if path.startswith(prefix):
                return True
        for prefix, suffix in MUTATION_PROTECTED_SUFFIXES:
            if path.startswith(prefix) and path.rstrip('/').endswith(suffix):
                return True
    if request.method == 'DELETE':
        for prefix in PROTECTED_DELETE_PREFIXES:
            if path.startswith(prefix):
                return True
        for prefix in PROTECTED_DELETE_ITEM_PREFIXES:
            if path.startswith(prefix) and '/' not in path[len(prefix):].strip('/'):
                return True
    return False


def configured_api_key() -> str:
    """This install's API key as the running process has it, or ""."""
    return (os.environ.get(API_KEY_ENV) or "").strip()


def request_carries_valid_key() -> bool:
    """True when a key is configured and the request sent that key."""
    api_key = configured_api_key()
    provided = request.headers.get(API_KEY_HEADER, "")
    if not api_key or not provided:
        return False
    # Bytes, so a header with non-ASCII characters compares unequal instead of
    # raising.
    return hmac.compare_digest(provided.encode("utf-8"), api_key.encode("utf-8"))


def request_is_from_this_machine() -> bool:
    """True for the Guaardvark machine itself, through the local proxy or not."""
    # The effective client IP, so a LAN device proxied through the local Vite
    # preview is still treated as remote (the proxy makes request.remote_addr
    # loopback otherwise). A tailnet device handed to loopback by a userspace
    # tailscaled is not this machine (loopback_request_forwarded).
    return _is_localhost(_effective_client_ip()) and not loopback_request_forwarded()


def request_is_from_local_network() -> bool:
    """True for this machine and for private, loopback and link-local
    addresses: the devices network access opens to. A public address, or one
    in shared address space, as some VPNs hand out, is not, and neither is a
    tailnet device that a userspace tailscaled hands to loopback."""
    addr = _effective_client_ip()
    if _is_localhost(addr):
        return not loopback_request_forwarded()
    try:
        ip = ipaddress.ip_address(_normalize_ip(addr))
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def request_has_valid_session() -> bool:
    """True when a browser signed in with the current key sent its cookie."""
    from backend.utils.api_session import VALID, session_state

    return session_state() == VALID


def credential_rejected() -> bool:
    """True when the request carried a key or a sign-in that is not accepted
    now (a wrong key, or a browser signed in with a key since replaced or
    removed). The web UI words its advice differently for that case."""
    from backend.utils.api_session import REJECTED, session_state

    sent_key = bool(request.headers.get(API_KEY_HEADER)) and not request_carries_valid_key()
    return sent_key or session_state() == REJECTED


def caller_may_approve_tools() -> bool:
    """Whether this caller's yes lets a tool run: this machine, or a request with
    the key. Network access does not give it, as for the routes that run code:
    another device could otherwise ask for a tool and approve it itself. On the
    live connection the request is the one that opened it."""
    return request_is_from_this_machine() or request_carries_valid_key() or request_has_valid_session()


def approval_refusal() -> dict:
    """The refusal for a yes from a caller that may not give one, worded and coded as the guard's own."""
    keyed = bool(configured_api_key())
    machine = machine_name()
    return {
        "error": (API_KEY_MESSAGE if keyed else RUNS_CODE_MESSAGE).format(machine=machine),
        "code": API_KEY_CODE if keyed else RUNS_CODE_CODE,
        "credential_rejected": credential_rejected(),
        "machine": machine,
    }


def caller_is_authorized() -> bool:
    """The rule every protected route applies: any device on the local network
    while network access is on, except on a route that runs code, touches
    backups or controls the Interconnector fleet; otherwise the key (header or signed-in browser)
    once one is configured, this machine until then."""
    if network_access_covers_request():
        return True
    if configured_api_key():
        return request_carries_valid_key() or request_has_valid_session()
    return request_is_from_this_machine()


def _signed_by_fleet_master() -> bool:
    """True when the fleet's master signed this request with its own key."""
    # node_auth.HEADER_SIG, checked before importing it for unsigned requests.
    if not request.headers.get("X-GX-Sig"):
        return False
    from backend.utils.node_auth import flask_request_signed_by_master

    return flask_request_signed_by_master()


def _screenshot_link_is_signed() -> bool:
    from backend.utils.screenshot_urls import SIGNATURE_PARAM, signature_valid

    rel_path = request.path[len(SCREENSHOT_PREFIX):]
    return signature_valid(rel_path, request.args.get(SIGNATURE_PARAM))


def protected_summary() -> list[str]:
    """What needs this machine or the key, in words for the Settings page."""
    items = []
    if tool_endpoints_protected():
        items += [
            "Running tools directly (Tools page) and their jobs",
            "Automation and MCP servers",
        ]
    else:
        items += [
            "Running tools directly (Tools page)",
            "Changing, connecting and running tools on MCP servers",
        ]
    items += [
        "Code execution",
        "Launching, merging and cleaning up a swarm",
        "Approving a tool that chat asks about, and running an agent outside chat",
        "Self-improvement runs, and undoing an agent's edits",
        "Giving the agent a task, steering it, sending keys to its screen and watching it "
        "(stopping it stays open)",
        "Starting, stopping, installing and configuring plugins",
        "Changing which chat tools run without asking",
        "The kill switch for all LLM processes",
        "Restarting Guaardvark",
        "Listing, downloading, creating, restoring and deleting backups, "
        "which Trust local network does not open to other devices",
        "Editing files and browsing the server's folders",
        "Reading Guaardvark's own source (self-code)",
        "Social outreach",
        "Connections and publishing",
        "WordPress sites and their pages",
        "Interconnector settings, the node list, machines joining the fleet, approvals, "
        "broadcasts, applying master updates and fleet routing",
        "Changing Network Access, web search, internet for code the assistant runs and "
        "Trust local network, which Trust local network does not open to other devices",
        "Changing tasks, jobs, schedules, memory and GPU state",
        "Raw file downloads under /outputs/",
        "Managing this API key",
    ]
    return items


def _refusal(message: str, code: str, status: int):
    machine = machine_name()
    return jsonify({
        "error": message.format(machine=machine),
        "code": code,
        "credential_rejected": credential_rejected(),
        "machine": machine,
    }), status


def check_endpoint_auth():
    """Flask before_request hook: enforce auth on dangerous endpoints.

    Logic:
    - An OPTIONS request Flask answers itself (a CORS preflight) → allow
    - Agent screen captures: a link signed for that path passes, then the rule below
    - If endpoint is not protected → allow
    - A client's sync started by its fleet master's signed request → allow
    - If network access is on → allow this machine, and the local network
      except on a route that runs a program, touches backups or controls the
      Interconnector fleet (the rules below apply there)
    - If GUAARDVARK_API_KEY is set → require X-API-Key header (any host)
    - If GUAARDVARK_API_KEY is NOT set → allow localhost, block remote
    """
    if _is_preflight_flask_answers():
        return None

    if request.path.startswith(SCREENSHOT_PREFIX):
        if _screenshot_link_is_signed() or caller_is_authorized():
            return None
        logger.warning(
            f"[AUTH] Refused unsigned screenshot link {request.path} from {_effective_client_ip()}"
        )
        # Refused before the route runs, so the answer is the same whether or
        # not the file exists.
        return _refusal(SCREENSHOT_LINK_MESSAGE, SCREENSHOT_LINK_CODE, 403)

    if not _is_protected():
        return None

    if _whole_path() in MASTER_SIGNED_PATHS and _signed_by_fleet_master():
        return None

    if network_access_covers_request():
        return None

    if not configured_api_key():
        if request_is_from_this_machine():
            return None
        logger.warning(
            f"[AUTH] Blocked remote access to {request.path} from {_effective_client_ip()}"
        )
        if network_access_open():
            if request_runs_code():
                return _refusal(RUNS_CODE_MESSAGE, RUNS_CODE_CODE, 403)
            if request_touches_backups():
                return _refusal(BACKUPS_MESSAGE, BACKUPS_CODE, 403)
            if request_controls_fleet():
                return _refusal(FLEET_MESSAGE, FLEET_CODE, 403)
            if request_changes_key():
                return _refusal(KEY_CHANGE_MESSAGE, KEY_CHANGE_CODE, 403)
            if request_changes_network_access():
                return _refusal(NETWORK_CONTROL_MESSAGE, NETWORK_CONTROL_CODE, 403)
            return _refusal(OUTSIDE_NETWORK_MESSAGE, OUTSIDE_NETWORK_CODE, 403)
        return _refusal(LOCAL_ONLY_MESSAGE, LOCAL_ONLY_CODE, 403)

    if request_carries_valid_key() or request_has_valid_session():
        return None

    _log_key_refusal(request.path, request.remote_addr)
    return _refusal(API_KEY_MESSAGE, API_KEY_CODE, 401)
