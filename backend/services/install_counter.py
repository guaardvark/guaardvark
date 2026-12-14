"""The opt-in install counter: lets a person have this install counted.

Off unless a person turns it on (Settings → Data, or ``guaardvark settings``);
nothing here sends anything while it is off. When on, it sends one small
request a day to ``count.guaardvark.com`` with exactly four fields:

- ``id``: a random UUID made on this machine when counting is first turned on.
  It is not derived from the hardware, the user or anything else.
- ``version``: the Guaardvark version (the VERSION file).
- ``os``: ``linux``, ``macos``, ``windows`` or ``other``.
- ``kind``: ``native``, ``docker`` or ``wsl``.

Nothing about chats, files, models, prompts or generations is sent, and the
request carries a fixed user agent. :func:`payload` builds the body and is
what Settings shows as "What is sent".

Every send asks :func:`backend.utils.outbound_policy.check_outbound` first, so
it is refused while Network Access is below Internet (the kill switch sets it
to off) and whenever a registered network guard policy refuses the host. A
refusal sends nothing and is reported, not retried in a loop: the hourly beat
tick tries again only once the day's count is still missing.

Turning counting off stops it at once and keeps the id, so turning it on again
does not count the install twice. Forget asks the server to delete every row
for the id, then removes the id here and turns counting off.

The state lives in the ``settings`` table (``install_counter_*`` rows), read
and written on a connection of its own, so the Flask app, Celery workers and
the beat gate agree.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

from backend.utils.outbound_policy import OutboundDecision, check_outbound

logger = logging.getLogger(__name__)

ENABLED_KEY = "install_counter_enabled"
ID_KEY = "install_counter_id"
LAST_DAY_KEY = "install_counter_last_day"
LAST_OUTCOME_KEY = "install_counter_last_outcome"

HOST = "count.guaardvark.com"
BASE_URL = f"https://{HOST}"
COUNT_PATH = "/v1/count"
FORGET_PATH = "/v1/forget"
# A development endpoint (``wrangler dev`` on this machine). Only a loopback
# address is accepted, so the counts can never be sent anywhere but HOST.
URL_ENV = "GUAARDVARK_INSTALL_COUNTER_URL"
USER_AGENT = "guaardvark-install-counter"
PURPOSE = "install-count"
TIMEOUT_S = 10

# Outcome codes; the web UI words each from its locale, ``message`` is the English.
COUNTED = "counted"
ALREADY_COUNTED = "already_counted"
OFF = "off"
REFUSED = "refused"
NETWORK_ERROR = "network_error"
SERVER_ERROR = "server_error"
FORGOTTEN = "forgotten"
NOTHING_TO_FORGET = "nothing_to_forget"

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_LOOPBACK = ("127.0.0.1", "localhost", "::1")


# -- what this install is ----------------------------------------------------------------------

def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def installed_version(root: Optional[Path] = None) -> str:
    try:
        return ((root or _repo_root()) / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def os_family(platform: Optional[str] = None) -> str:
    platform = platform if platform is not None else sys.platform
    if platform.startswith("linux"):
        return "linux"
    if platform == "darwin":
        return "macos"
    if platform in ("win32", "cygwin"):
        return "windows"
    return "other"


def install_kind() -> str:
    from backend.utils import network_access as na

    if na.in_docker():
        return "docker"
    if na.in_wsl():
        return "wsl"
    return "native"


def payload(install_id: Optional[str] = None) -> Dict[str, str]:
    """The whole body of a count, as sent. Settings shows it before anything is sent."""
    return {
        "id": install_id or read(ID_KEY) or "",
        "version": installed_version(),
        "os": os_family(),
        "kind": install_kind(),
    }


# -- state ---------------------------------------------------------------------------------------

def _engine():
    from backend.utils import network_access as na

    return na._db_engine()


def read(key: str) -> Optional[str]:
    from backend.utils import network_access as na

    try:
        with _engine().connect() as conn:
            return na._select(conn, key)
    except Exception as exc:  # noqa: BLE001 - an unreadable row reads as missing, which is off
        logger.warning("install counter: could not read %s: %s", key, exc)
        return None


def _write(key: str, value: str) -> None:
    from backend.utils import network_access as na

    with _engine().begin() as conn:
        na._upsert(conn, key, value)


def _delete(*keys: str) -> None:
    from sqlalchemy import text

    with _engine().begin() as conn:
        for key in keys:
            conn.execute(text("DELETE FROM settings WHERE key = :k"), {"k": key})


def enabled() -> bool:
    """Whether a person turned counting on. No row, or an unreadable one, is off."""
    return (read(ENABLED_KEY) or "").strip().lower() == "true"


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _record(code: str, message: str) -> Dict[str, Any]:
    outcome = {"code": code, "message": message, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        _write(LAST_OUTCOME_KEY, json.dumps(outcome))
    except Exception as exc:  # noqa: BLE001 - the outcome is still returned to the caller
        logger.warning("install counter: could not record the outcome: %s", exc)
    return outcome


def _ensure_id() -> str:
    current = read(ID_KEY)
    if current and _UUID.fullmatch(current):
        return current
    new_id = str(uuid.uuid4())
    _write(ID_KEY, new_id)
    return new_id


def status() -> Dict[str, Any]:
    """What Settings and the CLI show: the switch, the last outcome and the exact body."""
    last_outcome = None
    raw = read(LAST_OUTCOME_KEY)
    if raw:
        try:
            last_outcome = json.loads(raw)
        except ValueError:
            last_outcome = None
    install_id = read(ID_KEY)
    return {
        "enabled": enabled(),
        "host": HOST,
        "has_id": bool(install_id),
        "counted_today": read(LAST_DAY_KEY) == _today(),
        "last_day": read(LAST_DAY_KEY),
        "last_outcome": last_outcome,
        # With no id yet, the body is shown with an empty id: the id is made when counting is turned on.
        "payload": payload(install_id or ""),
    }


# -- sending -------------------------------------------------------------------------------------

def base_url() -> str:
    """HOST, or a loopback development endpoint named in the environment."""
    override = (os.environ.get(URL_ENV) or "").strip().rstrip("/")
    if override:
        parts = urlsplit(override)
        if parts.scheme in ("http", "https") and parts.hostname in _LOOPBACK:
            return override
        logger.warning("install counter: %s is not a loopback address; using %s", URL_ENV, BASE_URL)
    return BASE_URL


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A count goes to one host; a redirect is an error, never followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirects are not followed", headers, fp)


def _post(url: str, body: Dict[str, str]) -> int:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(_NoRedirects)
    with opener.open(request, timeout=TIMEOUT_S) as response:
        response.read(4096)
        return response.status


def _refusal(policy: Callable[..., OutboundDecision]) -> Optional[str]:
    host = urlsplit(base_url()).hostname or HOST
    decision = policy(host, purpose=PURPOSE)
    if decision.allowed:
        return None
    return decision.reason or "the connection was refused"


def _send(path: str, body: Dict[str, str], post: Callable[[str, Dict[str, str]], int]) -> Optional[Dict[str, str]]:
    """POST one body. None when the server took it, else the failed outcome's code and message."""
    try:
        code = post(base_url() + path, body)
    except urllib.error.HTTPError as exc:
        return {"code": SERVER_ERROR, "message": f"{HOST} answered with an error ({exc.code})."}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.info("install counter: %s not reached: %s", HOST, exc)
        return {"code": NETWORK_ERROR, "message": f"Couldn't reach {HOST}. It tries again within the hour."}
    if not 200 <= code < 300:
        return {"code": SERVER_ERROR, "message": f"{HOST} answered with an error ({code})."}
    return None


def count_now(
    *,
    policy: Callable[..., OutboundDecision] = check_outbound,
    post: Callable[[str, Dict[str, str]], int] = _post,
) -> Dict[str, Any]:
    """Send today's count if counting is on and today's has not been accepted yet."""
    if not enabled():
        return {"code": OFF, "message": "Counting is off; nothing was sent."}
    if read(LAST_DAY_KEY) == _today():
        return {"code": ALREADY_COUNTED, "message": "This install was already counted today."}
    refused = _refusal(policy)
    if refused:
        return _record(REFUSED, f"Nothing was sent: {refused}")
    failed = _send(COUNT_PATH, payload(_ensure_id()), post)
    if failed:
        return _record(failed["code"], failed["message"])
    _write(LAST_DAY_KEY, _today())
    return _record(COUNTED, "Counted for today.")


def set_enabled(
    on: bool,
    *,
    policy: Callable[..., OutboundDecision] = check_outbound,
    post: Callable[[str, Dict[str, str]], int] = _post,
) -> Dict[str, Any]:
    """Turn counting on (and count today at once) or off. Returns the status and what turning on did."""
    if on:
        _ensure_id()
        _write(ENABLED_KEY, "true")
        result = count_now(policy=policy, post=post)
    else:
        _write(ENABLED_KEY, "false")
        result = {"code": OFF, "message": "Counting is off; nothing more is sent."}
    return {**status(), "result": result}


def forget(
    *,
    policy: Callable[..., OutboundDecision] = check_outbound,
    post: Callable[[str, Dict[str, str]], int] = _post,
) -> Dict[str, Any]:
    """Turn counting off, ask the server to delete this install's rows, then drop the id here.

    The id is kept when the server could not be asked, so Forget can be pressed again.
    """
    _write(ENABLED_KEY, "false")
    install_id = read(ID_KEY)
    if not install_id:
        return {**status(), "result": {"code": NOTHING_TO_FORGET, "message": "This install was never counted."}}
    refused = _refusal(policy)
    if refused:
        result = _record(REFUSED, f"Counting is off. The server was not asked to forget this install: {refused}")
        return {**status(), "result": result}
    failed = _send(FORGET_PATH, {"id": install_id}, post)
    if failed:
        result = _record(failed["code"], f"Counting is off. {failed['message']} Press Forget again later.")
        return {**status(), "result": result}
    _delete(ID_KEY, LAST_DAY_KEY, LAST_OUTCOME_KEY)
    return {**status(), "result": {"code": FORGOTTEN, "message": "Forgotten: the server deleted this install's counts."}}
