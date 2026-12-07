"""Tell open pages that something they show has changed, so they fetch it once
when it changes instead of asking on a timer.

announce(topic) publishes {"topic": ...} on the Redis channel CHANNEL from any
process (the web process, a Celery worker, a script). The web process relays
it (relay_forever, started in app.py) as the Socket.IO event SOCKET_EVENT to
ROOM, which a page joins by sending "subscribe_changes". An event says only
which kind of data changed, never the data: the page fetches it through the
usual routes and their access checks.

watch_model(Model, topic) announces after every commit that adds, changes or
deletes a row of Model, in whatever process commits it, so no write path has
to remember to.

An event sent while a page is disconnected is not repeated; pages fetch once
when they reconnect. Without Redis nothing is announced.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Dict, Iterable, Type

logger = logging.getLogger(__name__)

CHANNEL = "guaardvark:changed"
SOCKET_EVENT = "data:changed"
ROOM = "data_changes"

# After Redis fails, announcing skips it for this long instead of waiting on a
# connect timeout each time.
_RETRY_AFTER_S = 10.0
_client = None
_down_until = 0.0

_watched: Dict[type, str] = {}
_installed = False
_PENDING_KEY = "live_changes_pending"


def _redis():
    global _client
    if time.monotonic() < _down_until:
        return None
    if _client is None:
        import redis

        _client = redis.Redis.from_url(
            os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
        )
    return _client


def announce(*topics: str) -> None:
    """Say that data of these kinds changed. Never raises."""
    global _down_until
    try:
        client = _redis()
        if client is None:
            return
        for topic in dict.fromkeys(t for t in topics if t):
            client.publish(CHANNEL, json.dumps({"topic": topic}))
    except Exception as e:  # noqa: BLE001 - a change must not fail on its announcement
        _down_until = time.monotonic() + _RETRY_AFTER_S
        logger.debug("live changes: redis unavailable: %s", e)


def watch_model(model: Type, topic: str) -> None:
    """Announce `topic` after each commit that writes a row of `model`."""
    _watched[model] = topic
    _install()


def _topics_for(objects: Iterable) -> set:
    found = set()
    for obj in objects:
        topic = _watched.get(type(obj))
        if topic:
            found.add(topic)
    return found


def _after_flush(session, _flush_context) -> None:
    topics = _topics_for(session.new) | _topics_for(session.dirty) | _topics_for(session.deleted)
    if topics:
        session.info.setdefault(_PENDING_KEY, set()).update(topics)


def _after_commit(session) -> None:
    topics = session.info.pop(_PENDING_KEY, None)
    if topics:
        announce(*sorted(topics))


def _after_rollback(session) -> None:
    session.info.pop(_PENDING_KEY, None)


def _install() -> None:
    global _installed
    if _installed:
        return
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    event.listen(Session, "after_flush", _after_flush)
    event.listen(Session, "after_commit", _after_commit)
    event.listen(Session, "after_rollback", _after_rollback)
    _installed = True


def relay_forever(socketio, log=logger) -> None:
    """Re-emit announcements to subscribed pages; reconnects when Redis drops.
    Runs in a daemon thread of the web process."""
    import redis

    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    reconnect_delay = 5
    while True:
        try:
            r = redis.Redis.from_url(redis_url)
            r.ping()
            pubsub = r.pubsub()
            pubsub.subscribe(CHANNEL)
            log.info("Redis change relay subscribed to %s", CHANNEL)
            reconnect_delay = 5
            for msg in pubsub.listen():
                if msg["type"] != "message":
                    continue
                try:
                    topic = json.loads(msg["data"]).get("topic")
                except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
                    continue
                if isinstance(topic, str) and topic:
                    socketio.emit(SOCKET_EVENT, {"topic": topic}, to=ROOM, namespace="/")
        except Exception as e:  # noqa: BLE001
            log.warning("Redis change relay lost (will reconnect): %s", e)
            time.sleep(reconnect_delay)
            reconnect_delay = min(30, reconnect_delay * 2)
