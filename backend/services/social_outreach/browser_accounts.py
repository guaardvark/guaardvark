"""Accounts the agent browser posts from, as the Accounts dialog lists them.

Reddit and Facebook drafts post through the agent's own Firefox
(``platforms.WATCHED``), so connecting one of them is signing that browser in.
Which platforms take part, their sign-in page and the cookies that mark a
session are declared in ``platforms.POLICIES`` (``sign_in``).

Whether the browser is signed in is read from its profile's cookie store, a
file on this machine; nothing is fetched. A session the platform has since
ended on its side still reads as signed in until something reads the platform
with it: a reader that sees the platform refuse the session calls
``mark_session_refused``, and the account then reads as ``refused`` until the
session cookies change (a new sign-in) or a read with them succeeds.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Optional

from backend.services.social_outreach import platforms
from backend.utils.hosts import host_matches

logger = logging.getLogger(__name__)

# Firefox has written cookie expiry in seconds and, in newer releases, in
# milliseconds; a value past this is milliseconds.
_MS_EXPIRY_FLOOR = 100_000_000_000


class SignInRefused(Exception):
    """The agent browser was not opened; ``str()`` says why, for the person."""


def _cookie_store() -> Optional[str]:
    try:
        from backend.utils.agent_display_utils import get_firefox_profile_path
        path = os.path.join(get_firefox_profile_path(), "cookies.sqlite")
    except Exception:  # noqa: BLE001 - no profile yet reads as signed out
        return None
    return path if os.path.isfile(path) else None


def _session_rows(names: set[str]) -> Optional[list[tuple[str, str, int, str]]]:
    """(host, name, expiry, value) of the cookies called ``names``, or None when
    the store cannot be read. Read from a copy: a running Firefox locks the file."""
    store = _cookie_store()
    if store is None:
        return []
    tmp_dir = tempfile.mkdtemp(prefix="agent_cookies_")
    try:
        copy = os.path.join(tmp_dir, "cookies.sqlite")
        shutil.copy2(store, copy)
        for suffix in ("-wal", "-shm"):
            if os.path.isfile(store + suffix):
                shutil.copy2(store + suffix, copy + suffix)
        conn = sqlite3.connect(copy)
        try:
            marks = ",".join("?" for _ in names)
            return conn.execute(
                f"SELECT host, name, expiry, value FROM moz_cookies WHERE name IN ({marks})",
                sorted(names),
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as e:
        logger.warning("agent browser cookie store unreadable: %s", e)
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _expiry_seconds(expiry) -> float:
    value = float(expiry or 0)
    return value / 1000 if value > _MS_EXPIRY_FLOOR else value


def _sign_in_platforms() -> dict[str, platforms.PlatformPolicy]:
    return {
        name: policy
        for name, policy in platforms.POLICIES.items()
        if policy.mode == platforms.WATCHED and policy.sign_in is not None
    }


# Sessions a platform refused, by platform: {"fingerprint", "at"}. Written by
# the reader process (the Celery worker), read by the Accounts dialog.
_REFUSED_RELPATH = Path("data") / "social_outreach" / "refused_sessions.json"


def _refused_path() -> Path:
    root = os.environ.get("GUAARDVARK_ROOT") or Path(__file__).resolve().parents[3]
    return Path(root) / _REFUSED_RELPATH


def _read_refused() -> dict:
    try:
        data = json.loads(_refused_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_refused(data: dict) -> None:
    path = _refused_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        logger.warning("could not record refused sessions: %s", e)


def _fingerprint(policy: platforms.PlatformPolicy, rows) -> Optional[str]:
    """A hash of the platform's session cookie values, or None without them.
    Only the hash is stored, never the cookies."""
    sign_in = policy.sign_in
    values = sorted(
        f"{name}={value}"
        for host, name, _expiry, value in rows or []
        if name in sign_in.session_cookies and host_matches(host.lstrip("."), sign_in.cookie_host)
    )
    if not values:
        return None
    return hashlib.sha256("\n".join(values).encode("utf-8")).hexdigest()


def _current_fingerprint(platform: str) -> Optional[str]:
    policy = _sign_in_platforms().get(platform)
    if policy is None:
        return None
    return _fingerprint(policy, _session_rows(set(policy.sign_in.session_cookies)))


def mark_session_refused(platform: str) -> None:
    """The platform refused the session the agent browser holds now."""
    fingerprint = _current_fingerprint(platform)
    if fingerprint is None:
        return
    data = _read_refused()
    if (data.get(platform) or {}).get("fingerprint") == fingerprint:
        return
    data[platform] = {"fingerprint": fingerprint, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write_refused(data)
    logger.warning("%s refused the agent browser's sign-in; the Accounts dialog now says so", platform)


def mark_session_accepted(platform: str) -> None:
    """A read with the browser's session succeeded: forget an earlier refusal."""
    data = _read_refused()
    if platform in data:
        data.pop(platform)
        _write_refused(data)


def _posts_as(name: str) -> Optional[dict]:
    """The account a platform's posts are held to, and the setting naming it."""
    if name != "facebook":
        return None
    from backend.services.social_outreach.facebook_outreach import POST_AS_ENV
    value = (os.environ.get(POST_AS_ENV) or "").strip()
    return {"name": value, "setting": POST_AS_ENV} if value else None


def accounts() -> list[dict]:
    """One entry per platform the agent browser signs in to."""
    listed = _sign_in_platforms()
    names = {cookie for p in listed.values() for cookie in p.sign_in.session_cookies}
    rows = _session_rows(names)
    refused = _read_refused()
    now = time.time()
    out = []
    for name, policy in listed.items():
        sign_in = policy.sign_in
        if rows is None:
            state, expires = "unknown", None
        else:
            live = {
                cookie: _expiry_seconds(expiry)
                for host, cookie, expiry, _value in rows
                if cookie in sign_in.session_cookies
                and host_matches(host.lstrip("."), sign_in.cookie_host)
                and (not expiry or _expiry_seconds(expiry) > now)
            }
            signed_in = all(cookie in live for cookie in sign_in.session_cookies)
            state = "signed_in" if signed_in else "signed_out"
            mark = refused.get(name) or {}
            if signed_in and mark.get("fingerprint") and mark["fingerprint"] == _fingerprint(policy, rows):
                state = "refused"
            ends = [v for v in live.values() if v] if signed_in else []
            expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(ends))) if ends else None
        out.append({
            "platform": name,
            "label": policy.label,
            "actions": list(policy.actions),
            "sign_in_url": sign_in.url,
            "state": state,
            "session_expires_at": expires,
            "posts_as": _posts_as(name),
        })
    return sorted(out, key=lambda a: a["label"].lower())


def open_sign_in(platform: str) -> dict:
    """Open ``platform``'s sign-in page in the agent browser, where the person
    signs in on the Agent Screen. Raises KeyError for a platform not listed and
    SignInRefused when the browser was left alone."""
    policy = _sign_in_platforms().get((platform or "").strip().lower())
    if policy is None:
        raise KeyError(platform)
    url = policy.sign_in.url

    from backend.utils import network_access as na
    blocked = na.check(url, "browser", f"open the {policy.label} sign-in page")
    if blocked is not None:
        raise SignInRefused(str(blocked))

    from backend.utils.agent_browser_control import open_for_person
    why = open_for_person(url)
    if why:
        raise SignInRefused(f"The agent browser was not opened: {why}. Try again when it is free.")
    return {"platform": platform, "label": policy.label, "url": url}
