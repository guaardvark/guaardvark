"""One question asked before Guaardvark opens a connection of its own accord:
may this install reach that host for this purpose?

Network Access answers first (built in, :data:`BUILTIN_POLICY`): a host the
current mode does not reach is refused with its plain sentence, code and the
mode it needs. A network guard (a firewall front end, an egress allow-list, a
site policy) adds to that by registering a policy: a callable that takes an
:class:`OutboundRequest` and returns None to allow, or a sentence saying why
not. Every policy must allow; the first refusal wins. A policy that raises
refuses the connection, since a guard that cannot answer has not said yes.

An extension registers from ``extensions/<id>/outbound_policy.py``::

    def register(registry):
        registry.policy("allow-list", my_policy)

Callers ask :func:`check_outbound` and, when it refuses, tell the person what
was blocked, by what, and what to change. This is a consent point, not an
enforcement point: it covers the code paths that ask.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutboundRequest:
    host: str
    port: int = 443
    scheme: str = "https"
    # A short, stable name for why the connection is made, e.g. "update-check".
    purpose: str = ""


@dataclass(frozen=True)
class OutboundDecision:
    allowed: bool
    # The policy that refused, and its reason. Empty when allowed.
    policy: str = ""
    reason: str = ""
    # Set by the Network Access policy: its error code and the mode the host needs.
    code: str = ""
    needed: str = ""


BUILTIN_POLICY = "network-access"


Policy = Callable[[OutboundRequest], Optional[str]]

_lock = threading.Lock()
_policies: Dict[str, Policy] = {}


def register_outbound_policy(name: str, fn: Policy) -> None:
    if not name or not callable(fn):
        raise ValueError("an outbound policy needs a name and a callable")
    with _lock:
        _policies[name] = fn


def unregister_outbound_policy(name: str) -> bool:
    with _lock:
        return _policies.pop(name, None) is not None


def registered_policies() -> List[str]:
    """The policies extensions registered (the built-in one is not listed)."""
    with _lock:
        return sorted(_policies)


def _network_access_decision(request: OutboundRequest) -> Optional[OutboundDecision]:
    try:
        from backend.utils.network_access import check

        blocked = check(request.host, purpose=request.purpose)
    except Exception as exc:  # noqa: BLE001 - a guard that fails has not allowed
        logger.warning("network access policy failed for %s: %s", request.host, exc, exc_info=True)
        return OutboundDecision(False, BUILTIN_POLICY, "Network Access could not be checked")
    if blocked is None:
        return None
    return OutboundDecision(False, BUILTIN_POLICY, blocked.message, blocked.code, blocked.needed)


def check_outbound(host: str, *, port: int = 443, scheme: str = "https", purpose: str = "") -> OutboundDecision:
    """Ask Network Access, then every registered policy, about one destination."""
    request = OutboundRequest(host=host, port=port, scheme=scheme, purpose=purpose)
    refused = _network_access_decision(request)
    if refused is not None:
        return refused
    with _lock:
        policies = sorted(_policies.items())
    for name, policy in policies:
        try:
            reason = policy(request)
        except Exception as exc:  # noqa: BLE001 - a guard that fails has not allowed
            logger.warning("outbound policy %s failed for %s: %s", name, host, exc, exc_info=True)
            return OutboundDecision(False, name, "the policy could not answer")
        if reason:
            return OutboundDecision(False, name, str(reason))
    return OutboundDecision(True)
