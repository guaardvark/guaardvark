"""Shared clock helpers.

Stored timestamps are naive and follow one of three conventions, depending on
what wrote them:

- local wall time of the machine (``datetime.now()``, most columns);
- UTC (``utcnow()`` below, used by a few newer columns);
- the database session's zone (``db.func.now()`` and Postgres ``now()``):
  the machine's zone on a native install, UTC in the Docker and WSL images.

A naive value means nothing to a client, which reads it in its own zone (the
browser's, the phone's). Everything sent out of the backend therefore goes
through ``iso_local``, ``iso_utc`` or ``iso_db`` according to how the value
was stored, and carries an explicit offset. Use ``utcnow()`` from this module
instead of the deprecated ``datetime.utcnow()``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional


def utcnow() -> datetime:
    """Return the current UTC time as a naive datetime.

    Naive-UTC is a storage contract, not an oversight: do not return an
    aware datetime here without a dedicated migration of stored rows and
    the comparisons that read them.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value: Optional[datetime]) -> Optional[str]:
    """A stored naive-UTC datetime as ISO-8601 ending in ``Z``, which a browser reads as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_local(value: Optional[datetime]) -> Optional[str]:
    """A naive datetime written as local wall time (``datetime.now()``) as ISO-8601 with its offset.

    An aware value keeps its instant and is shown in local time.
    """
    if value is None:
        return None
    return value.astimezone().isoformat()


def now_iso() -> str:
    """The current time as ISO-8601 with the machine's offset."""
    return datetime.now().astimezone().isoformat()


_UTC_NAMES = {"utc", "etc/utc", "uct", "etc/uct", "gmt", "etc/gmt", "zulu", "etc/zulu", "z", "universal"}
_db_zone: Optional[tzinfo] = None


def set_db_zone(name: Optional[str]) -> None:
    """Record the database session's zone (``SHOW TimeZone``); an unknown name means local."""
    global _db_zone
    zone: Optional[tzinfo] = None
    text = (name or "").strip()
    if text.lower() in _UTC_NAMES:
        zone = timezone.utc
    elif text:
        try:
            from zoneinfo import ZoneInfo

            zone = ZoneInfo(text)
        except Exception:
            zone = None
    _db_zone = zone


def db_zone_known() -> bool:
    return _db_zone is not None


def iso_db(value: Optional[datetime]) -> Optional[str]:
    """A naive datetime written by the database's ``now()`` as ISO-8601 with its offset.

    Read in the session zone ``set_db_zone`` recorded; local wall time when none was.
    """
    if value is None:
        return None
    if value.tzinfo is None and _db_zone is not None:
        value = value.replace(tzinfo=_db_zone)
    return value.astimezone().isoformat()


def iso_any(value) -> Optional[str]:
    """A value of unknown origin: a datetime is read as local wall time when naive, a
    string with a time of day as by ``iso_text`` (a bare date or unreadable text is
    returned unchanged), anything else as is."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return iso_local(value)
    if isinstance(value, str):
        if len(value) <= 10:
            return value
        return iso_text(value) or value
    return value


def iso_epoch(value: Optional[float]) -> Optional[str]:
    """Seconds since the epoch (a file's mtime) as ISO-8601 UTC."""
    if value is None:
        return None
    return iso_utc(datetime.fromtimestamp(value, tz=timezone.utc))


def iso_text(value: Optional[str]) -> Optional[str]:
    """An ISO-8601 string with an explicit offset (``Z`` or ``±HH:MM``); None when unreadable.

    Accepts ``±HHMM`` offsets; a string with no offset is read as local wall time.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return iso_local(parsed)
    if parsed.utcoffset() == timedelta(0):
        return iso_utc(parsed)
    return parsed.isoformat(timespec="seconds")
