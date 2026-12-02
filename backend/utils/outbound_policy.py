"""One question asked before Guaardvark opens a connection of its own accord:
may this install reach that host for this purpose?

Nothing answers by default, so the answer is yes. A network guard (a firewall
front end, an egress allow-list, a site policy) plugs in by registering a
policy: a callable that takes an :class:`OutboundRequest` and returns None to
allow, or a sentence saying why not. Every registered policy must allow; the
first refusal wins. A policy that raises refuses the connection, since a guard
that cannot answer has not said yes.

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
    with _lock:
        return sorted(_policies)


def check_outbound(host: str, *, port: int = 443, scheme: str = "https", purpose: str = "") -> OutboundDecision:
    """Ask every registered policy about one destination."""
    request = OutboundRequest(host=host, port=port, scheme=scheme, purpose=purpose)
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
