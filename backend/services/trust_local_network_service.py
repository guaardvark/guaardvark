"""Trust local network, a sub-option of Network Access: whether every device
on this machine's local network may run protected actions without the API key.

The switch is ``GUAARDVARK_TRUST_LOCAL_NETWORK`` in the repo's ``.env`` (written
with the same writer as the API key and the profile) and in this process's
environment, which ``auth_guard`` reads on every request, so a change applies at
once and survives a restart. It counts only while Network Access is set to
Local network or Internet. ``GUAARDVARK_NETWORK_ACCESS``, its older name, is
still read where the new one is unset; saving from Settings writes the new name
and drops the old line. Off or unset is the stock behaviour.

Settings changes it only when ``.env`` is where the running value comes from.
In Docker every request reaches the backend from Docker's own network, so the
local-network test cannot tell devices apart and the switch stays off there.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from backend import profiles as P
from backend.services.api_key_service import in_docker
from backend.utils.auth_guard import (
    LEGACY_TRUST_LOCAL_NETWORK_ENV,
    TRUST_LOCAL_NETWORK_ENV,
    trust_local_network_setting,
)

DOCKER_NOTE = (
    "This install runs in Docker, where every device reaches Guaardvark through "
    "Docker's network, so Trust local network cannot tell local devices from others. "
    "Use the API key instead."
)
ENVIRONMENT_NOTE = (
    "Trust local network was set outside Settings (in the environment Guaardvark was "
    "started with, not in its .env file). Change it where it was set, then "
    "restart Guaardvark."
)
READ_ONLY_NOTE = "Guaardvark cannot write its .env file, so Trust local network cannot be changed from here."

_lock = threading.Lock()


class TrustLocalNetworkRefused(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class TrustLocalNetworkState:
    # The stored switch; whether it counts now also depends on Network Access.
    enabled: bool
    manageable: bool
    manage_note: Optional[str]


def _flag(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _saved(root: Optional[Path]) -> Optional[str]:
    """The value .env holds, the new name first."""
    saved = P.read_env_value(TRUST_LOCAL_NETWORK_ENV, root)
    if saved is None:
        saved = P.read_env_value(LEGACY_TRUST_LOCAL_NETWORK_ENV, root)
    return saved


def _set_in_launch_environment() -> bool:
    return any((os.environ.get(name) or "").strip()
               for name in (TRUST_LOCAL_NETWORK_ENV, LEGACY_TRUST_LOCAL_NETWORK_ENV))


def trust_local_network_state(root: Optional[Path] = None) -> TrustLocalNetworkState:
    running = trust_local_network_setting()
    saved = _saved(root)
    note = None
    if in_docker():
        note = DOCKER_NOTE
    elif _set_in_launch_environment() and (saved is None or _flag(saved) != running):
        note = ENVIRONMENT_NOTE
    elif not P.env_file_writable(root):
        note = READ_ONLY_NOTE
    return TrustLocalNetworkState(enabled=running, manageable=note is None, manage_note=note)


def set_trust_local_network(enabled: bool, root: Optional[Path] = None) -> bool:
    """Turn Trust local network on or off in .env and in this process. Returns
    the new stored state."""
    with _lock:
        state = trust_local_network_state(root)
        if not state.manageable:
            raise TrustLocalNetworkRefused(state.manage_note or READ_ONLY_NOTE)
        # .env first: if it cannot be written, the running value stays as it was.
        P.set_env_value(TRUST_LOCAL_NETWORK_ENV, "1" if enabled else None, root)
        P.set_env_value(LEGACY_TRUST_LOCAL_NETWORK_ENV, None, root)
        os.environ.pop(LEGACY_TRUST_LOCAL_NETWORK_ENV, None)
        if enabled:
            os.environ[TRUST_LOCAL_NETWORK_ENV] = "1"
        else:
            os.environ.pop(TRUST_LOCAL_NETWORK_ENV, None)
        return enabled
