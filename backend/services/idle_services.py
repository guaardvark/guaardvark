"""Plugin services that are running with nothing to do, and the RAM they hold.

When the system load gate makes a job wait for RAM (system_load_gate.py), an
idle service can be what holds it: a sidecar keeps its Python process, torch
and libraries resident after its last request (issue #491). The wait message
names such services so the person can stop one (job_operation_gate.py); the
progress footer offers the Stop. Nothing here stops anything.

A service is listed only when it says it is idle. Each service that can say so
has a probe below that reads its own job state; a service without a probe is
not listed, since stopping one that is working would cut a request off.

Never raises: the wait message has to be written even when a probe fails.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# The wait message is rewritten every few seconds while a job waits; the
# answer is reused for this long so that is not a round of HTTP probes and a
# process scan each time.
CACHE_S = 5.0
_PROBE_TIMEOUT = (1.0, 3.0)
# A service holding less than this is not worth stopping for RAM, so it is not
# named (an idle upscaler measured 23 MB: most of it was in swap). One whose
# size cannot be read is still named.
MIN_RSS_MB = 256

_cache_lock = threading.Lock()
_cache: Optional[tuple[float, List[Dict[str, Any]]]] = None


def _get_json(url: str, headers: Optional[Dict[str, str]] = None) -> Any:
    import requests
    resp = requests.get(url, headers=headers or {}, timeout=_PROBE_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _audio_foundry_idle(base: str) -> bool:
    """No job queued or running and no inline request (GET /jobs)."""
    jobs = _get_json(f"{base}/jobs")
    if jobs.get("inline_active"):
        return False
    return not any(j.get("status") in ("queued", "running") for j in jobs.get("jobs") or [])


def _upscaling_idle(base: str) -> bool:
    """Not upscaling and nothing queued (GET /status, with the sidecar's
    internal token as gpu_resource_policy.evict_upscaler_model sends it)."""
    from backend.utils.sidecar_guard import read_internal_token
    token = read_internal_token("upscaling")
    status = _get_json(f"{base}/status", {"Authorization": f"Bearer {token}"} if token else None)
    return not status.get("busy") and not status.get("queued")


IDLE_PROBES: Dict[str, Callable[[str], bool]] = {
    "audio_foundry": _audio_foundry_idle,
    "upscaling": _upscaling_idle,
}


def _rss_mb(port: Optional[int]) -> Optional[int]:
    """Resident memory of the process listening on ``port`` and its children,
    in MB, or None when it cannot be read."""
    if not port:
        return None
    try:
        import psutil
        pid = next((c.pid for c in psutil.net_connections(kind="tcp")
                    if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port and c.pid),
                   None)
        if pid is None:
            return None
        proc = psutil.Process(pid)
        total = 0
        for p in [proc, *proc.children(recursive=True)]:
            try:
                total += p.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return int(total // (1024 * 1024))
    except Exception as e:  # noqa: BLE001 - the size is only for the message
        logger.debug("RSS of the service on port %s not read: %s", port, e)
        return None


def _scan() -> List[Dict[str, Any]]:
    from backend.plugins.plugin_base import PluginStatus
    from backend.plugins.plugin_manager import PluginManager, get_plugin_manager, plugin_is_external

    manager = get_plugin_manager()
    found = []
    for plugin_id, probe in IDLE_PROBES.items():
        metadata = manager.registry.get_plugin(plugin_id)
        if metadata is None or plugin_is_external(plugin_id):
            continue
        if manager.get_status(plugin_id) != PluginStatus.RUNNING:
            continue
        base = PluginManager._service_url(metadata)
        if not base:
            continue
        try:
            if not probe(base.rstrip("/")):
                continue
        except Exception as e:  # noqa: BLE001 - not answering is not idle
            logger.debug("idle probe for %s failed: %s", plugin_id, e)
            continue
        rss_mb = _rss_mb(getattr(metadata, "port", None))
        if rss_mb is not None and rss_mb < MIN_RSS_MB:
            continue
        found.append({"id": plugin_id, "name": metadata.name or plugin_id, "rss_mb": rss_mb})
    found.sort(key=lambda s: -(s["rss_mb"] or 0))
    return found


def idle_services(max_age_s: float = CACHE_S) -> List[Dict[str, Any]]:
    """``[{id, name, rss_mb}]``: services running with nothing to do, the one
    holding the most RAM first. ``rss_mb`` is None when it cannot be read."""
    global _cache
    with _cache_lock:
        if _cache and time.monotonic() - _cache[0] < max_age_s:
            return list(_cache[1])
    try:
        found = _scan()
    except Exception as e:  # noqa: BLE001 - the wait message must still be written
        logger.debug("idle service scan failed: %s", e)
        found = []
    with _cache_lock:
        _cache = (time.monotonic(), found)
    return list(found)


def describe(services: List[Dict[str, Any]]) -> str:
    """'Audio Foundry (2.6 GB)', joined, for a wait message."""
    parts = []
    for s in services:
        size = f" ({s['rss_mb'] / 1024:.1f} GB)" if s.get("rss_mb") else ""
        parts.append(f"{s['name']}{size}")
    return ", ".join(parts)
