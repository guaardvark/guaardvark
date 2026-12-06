"""Pairing codes and per-phone tokens.

A pairing code is shown once, in the QR, lives five minutes and is spent by the
first phone that redeems it. Redeeming yields a long-lived token for that phone.
Only SHA-256 digests of tokens are written to disk; codes are kept in memory, so
a restart of the service cancels a QR that was on screen.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

CODE_TTL_SECONDS = 300
TOKEN_PREFIX = "gvp_"
# How long a spent or expired code is remembered, so its refusal can say which it was.
_REMEMBER_SECONDS = 900
# Wrong codes allowed per address, and from everyone together, inside the window.
ATTEMPTS_PER_ADDRESS = 5
ATTEMPTS_TOTAL = 30
ATTEMPT_WINDOW_SECONDS = 300
_NAME_MAX = 60


class PairingError(Exception):
    """A redemption that was refused. `code` is stable; `message` is what the phone shows."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


USED = "This code has already been used. Show a new QR code on your machine and scan that one."
EXPIRED = "This code has expired. Show a new QR code on your machine and scan that one."
WRONG = "This code is not recognised. Show a new QR code on your machine and scan that one."
TOO_MANY = "Too many wrong codes. Wait a few minutes, then show a new QR code on your machine."


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def proof_id_of(token_sha256: str) -> str:
    """How a phone names itself when it asks an address to prove it is the machine (proxy.prove):
    a value both sides can make from the token, that is neither the token nor its stored digest."""
    return _digest("gvremote-phone:" + token_sha256)


def clean_name(name: object, fallback: str = "Phone") -> str:
    text = " ".join(str(name or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    return text[:_NAME_MAX] or fallback


@dataclass
class Phone:
    id: str
    name: str
    token_sha256: str
    created_at: float
    last_seen_at: Optional[float] = None
    last_address: Optional[str] = None
    # Whether this phone may use the routes that run code on the machine (code_routes.py). Off unless
    # the person at the machine turns it on for this phone.
    allow_code: bool = False
    # Fingerprint of the home-network certificate in the QR this phone scanned (tls.py). The app
    # accepts only that certificate at home, so a different one now means the phone must scan again.
    fingerprint: Optional[str] = None

    def public(self) -> dict:
        d = asdict(self)
        d.pop("token_sha256")
        return d


@dataclass
class _Code:
    digest: str
    expires_at: float
    state: str = "open"  # open | used | replaced
    phone_name: Optional[str] = None


@dataclass
class Store:
    path: Path
    clock: Callable[[], float] = time.time
    _phones: dict[str, Phone] = field(default_factory=dict)
    _by_digest: dict[str, str] = field(default_factory=dict)
    _codes: dict[str, _Code] = field(default_factory=dict)
    _failures: list[tuple[float, str]] = field(default_factory=list)
    _dirty_seen: bool = False
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def __post_init__(self) -> None:
        self._load()

    # ── persistence ──────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for item in raw.get("phones", []):
            try:
                phone = Phone(**item)
            except TypeError:
                continue
            self._phones[phone.id] = phone
            self._by_digest[phone.token_sha256] = phone.id

    def save(self) -> None:
        with self._lock:
            body = json.dumps({"version": 1, "phones": [asdict(p) for p in self._phones.values()]}, indent=2)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
            os.replace(tmp, self.path)
            self._dirty_seen = False

    def flush_seen(self) -> None:
        """Writes last-seen times gathered since the last save; called on a timer."""
        if self._dirty_seen:
            self.save()

    # ── pairing codes ────────────────────────────────────────────────────────

    def new_code(self) -> tuple[str, float]:
        """A fresh code and when it expires. Any earlier unused code stops working."""
        with self._lock:
            now = self.clock()
            self._prune(now)
            self.cancel_codes()
            code = secrets.token_urlsafe(16)
            expires = now + CODE_TTL_SECONDS
            self._codes[_digest(code)] = _Code(_digest(code), expires)
            return code, expires

    def cancel_codes(self) -> None:
        """Stops every unused code, when the QR is taken off the screen."""
        with self._lock:
            for c in self._codes.values():
                if c.state == "open":
                    c.state = "replaced"

    def code_status(self, code: str) -> dict:
        """For the page that shows the QR: open, used (and by which phone), expired or replaced."""
        with self._lock:
            c = self._codes.get(_digest(code))
            if c is None:
                return {"state": "unknown"}
            if c.state == "open" and self.clock() >= c.expires_at:
                return {"state": "expired"}
            return {"state": c.state, "phone_name": c.phone_name, "expires_at": c.expires_at}

    def redeem(self, code: object, device_name: object, address: str,
               fingerprint: Optional[str] = None) -> tuple[Phone, str]:
        """Spends `code` and returns the new phone with its token (the only time it exists in clear)."""
        with self._lock:
            now = self.clock()
            self._prune(now)
            recent = [a for t, a in self._failures if now - t < ATTEMPT_WINDOW_SECONDS]
            if recent.count(address) >= ATTEMPTS_PER_ADDRESS or len(recent) >= ATTEMPTS_TOTAL:
                raise PairingError("too_many_attempts", TOO_MANY, 429)
            c = self._codes.get(_digest(code)) if isinstance(code, str) and code else None
            if c is None:
                self._failures.append((now, address))
                raise PairingError("code_unknown", WRONG)
            if c.state == "used":
                raise PairingError("code_used", USED)
            if c.state == "replaced" or now >= c.expires_at:
                raise PairingError("code_expired", EXPIRED)
            token = TOKEN_PREFIX + secrets.token_urlsafe(32)
            phone = Phone(
                id=secrets.token_hex(6),
                name=clean_name(device_name),
                token_sha256=_digest(token),
                created_at=now,
                last_seen_at=now,
                last_address=address,
                fingerprint=fingerprint,
            )
            c.state = "used"
            c.phone_name = phone.name
            self._phones[phone.id] = phone
            self._by_digest[phone.token_sha256] = phone.id
            self.save()
            return phone, token

    def _prune(self, now: float) -> None:
        self._codes = {d: c for d, c in self._codes.items() if now - c.expires_at < _REMEMBER_SECONDS}
        self._failures = [(t, a) for t, a in self._failures if now - t < ATTEMPT_WINDOW_SECONDS]

    # ── tokens ───────────────────────────────────────────────────────────────

    def phone_for(self, token: object, address: Optional[str] = None) -> Optional[Phone]:
        """The phone a token belongs to, or None. Notes when and from where it was seen."""
        if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
            return None
        with self._lock:
            phone_id = self._by_digest.get(_digest(token))
            phone = self._phones.get(phone_id) if phone_id else None
            if phone is None:
                return None
            if address is not None:
                phone.last_seen_at = self.clock()
                phone.last_address = address
                self._dirty_seen = True
            return phone

    def seen(self, phone: Phone) -> None:
        """Notes that a phone is in use now: a message on a connection it already has open."""
        phone.last_seen_at = self.clock()
        self._dirty_seen = True

    def adopt_fingerprint(self, fingerprint: Optional[str]) -> int:
        """Gives phones paired before fingerprints were kept the certificate in use now, the one
        their QR carried unless it was replaced since. Returns how many were filled in."""
        if not fingerprint:
            return 0
        with self._lock:
            missing = [p for p in self._phones.values() if not p.fingerprint]
            for phone in missing:
                phone.fingerprint = fingerprint
            if missing:
                self.save()
            return len(missing)

    def token_digest_for(self, proof_id: object) -> Optional[str]:
        """The token digest of the phone whose proof_id() this is, or None."""
        if not isinstance(proof_id, str):
            return None
        with self._lock:
            for phone in self._phones.values():
                if proof_id == proof_id_of(phone.token_sha256):
                    return phone.token_sha256
        return None

    def phones(self) -> list[Phone]:
        with self._lock:
            return sorted(self._phones.values(), key=lambda p: p.created_at)

    def revoke(self, phone_id: str) -> bool:
        with self._lock:
            phone = self._phones.pop(phone_id, None)
            if phone is None:
                return False
            self._by_digest.pop(phone.token_sha256, None)
            self.save()
            return True

    def set_allow_code(self, phone_id: str, allow: bool) -> bool:
        with self._lock:
            phone = self._phones.get(phone_id)
            if phone is None:
                return False
            phone.allow_code = bool(allow)
            self.save()
            return True

    def rename(self, phone_id: str, name: object) -> bool:
        with self._lock:
            phone = self._phones.get(phone_id)
            if phone is None:
                return False
            phone.name = clean_name(name, phone.name)
            self.save()
            return True
