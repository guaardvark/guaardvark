"""A job's saved request as it is safe to show in a browser.

``mask_and_trim`` walks a request (dicts and lists, any depth) and returns a
copy where the value of any key that names a credential is replaced by a mask,
and any string longer than ``max_str`` (a pasted image as base64, a whole file)
is replaced by a note of its size. Everything else is kept as it was saved.
"""

from __future__ import annotations

import math
import re
from typing import Any

MASK = "••••"

# A key is a credential when one of its words is one of these. Words are split
# on anything not a letter or digit and on camelCase, so "apiKey", "hf_token"
# and "DB_PASSWORD" are masked while "keyframes", "monkey" and "keyscale" are not.
_SECRET_WORDS = frozenset({"key", "token", "secret", "password", "apikey"})
_SECRET_KEYS = frozenset({"api_key", "apikey"})
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def is_secret_key(name: Any) -> bool:
    """True when ``name`` names a credential (see _SECRET_WORDS)."""
    text = str(name)
    if text.lower() in _SECRET_KEYS:
        return True
    return any(word.lower() in _SECRET_WORDS for word in _WORD.findall(text))


def _omitted(text: str) -> str:
    return f"<{math.ceil(len(text) / 1024)} KB omitted>"


def mask_and_trim(obj: Any, max_str: int = 2048) -> Any:
    """``obj`` with credential values masked and long strings left out."""
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            if is_secret_key(key) and value not in (None, ""):
                out[key] = MASK
            else:
                out[key] = mask_and_trim(value, max_str)
        return out
    if isinstance(obj, (list, tuple)):
        return [mask_and_trim(item, max_str) for item in obj]
    if isinstance(obj, str) and len(obj) > max_str:
        return _omitted(obj)
    return obj
