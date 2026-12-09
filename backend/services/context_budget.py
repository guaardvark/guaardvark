"""How a chat turn spends its model's context window.

Three things live here:

* A token estimate that learns. Prompts are estimated at 3 characters a token
  plus a per-message cost, then scaled by a ratio learned per model from
  Ollama's own count of every prompt it is sent (``prompt_eval_count``, which
  counts the whole prompt even when it comes from Ollama's cache). The first
  call of a model uses a cautious starting ratio; after it the estimate tracks
  that model's tokenizer, template and tool list on this machine.
* The reply reserve. Room for the answer, and the reasoning of a thinking
  turn, is set aside before the prompt is fitted, so a full prompt can no
  longer leave a reply a few dozen tokens (qwen4:35b-a3b at a 4,096 window,
  2026-12-08: 4,060 prompt tokens, 35 written).
* A ledger of chat calls (``logs/context_ledger.jsonl``): model, window, real
  prompt and reply sizes, speeds and why the call stopped, for tuning the
  window rule from real use instead of guesses.
"""

import json
import logging
import os
import threading
import time
from typing import Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.0
MESSAGE_OVERHEAD_TOKENS = 4
# Ollama counts an attached picture by the model's vision encoder; 768 sits
# inside the 256-1,100 range of the vision models installed here, and the
# learned ratio absorbs the rest.
IMAGE_TOKENS = 768

# Before a model's first counted call. //3 undercounted qwen4:35b-a3b's prompt
# by 17% (3,481 estimated, 4,060 counted, 2026-12-08); dense text such as
# tables runs to 2.25 characters a token (enhanced_chat_api, 2026-11-03).
STARTING_RATIO = 1.3
RATIO_BOUNDS = (0.5, 3.0)
# Weight of the newest count in the running ratio.
RATIO_LEARNING_RATE = 0.4

# Of the window, at most this share is held back for the reply; at least
# MIN_REPLY_TOKENS when the window allows. An answer budget of 4,096 plus 4,096
# for reasoning would otherwise leave an 8,192 window nothing for the prompt.
MAX_REPLY_SHARE = 0.35
MIN_REPLY_TOKENS = 1024

_lock = threading.Lock()
_ratios: Dict[str, float] = {}
_loaded = False
_last_saved = 0.0
_SAVE_EVERY_SECS = 30.0


def _calibration_path() -> str:
    from backend.config import STORAGE_DIR
    return os.path.join(STORAGE_DIR, "context", "token_calibration.json")


def _ledger_path() -> str:
    from backend.config import LOG_DIR
    return os.path.join(LOG_DIR, "context_ledger.jsonl")


def _live() -> bool:
    """False under pytest and in test mode: no learning, no files, no ledger,
    so tests neither depend on nor write this machine's calibration."""
    return not (os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("GUAARDVARK_MODE") == "test")


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    if not _live():
        return
    try:
        with open(_calibration_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        for model, ratio in (data.get("ratios") or {}).items():
            if isinstance(ratio, (int, float)):
                _ratios[model] = min(max(float(ratio), RATIO_BOUNDS[0]), RATIO_BOUNDS[1])
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001 - a bad file only costs the learned ratios
        logger.debug(f"Token calibration not read: {exc}")


def _save(force: bool = False) -> None:
    global _last_saved
    now = time.time()
    if not force and now - _last_saved < _SAVE_EVERY_SECS:
        return
    _last_saved = now
    path = _calibration_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"ratios": dict(_ratios), "updated": int(now)}, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Token calibration not saved: {exc}")


def raw_tokens(messages: Iterable[dict]) -> int:
    """The uncalibrated estimate: characters / 3, a per-message cost, pictures."""
    total = 0
    for message in messages or ():
        content = message.get("content", "") if isinstance(message, dict) else ""
        total += len(content if isinstance(content, str) else str(content)) / CHARS_PER_TOKEN
        total += MESSAGE_OVERHEAD_TOKENS
        images = message.get("images") if isinstance(message, dict) else None
        if images:
            total += IMAGE_TOKENS * len(images)
    return int(total)


def ratio(model: Optional[str]) -> float:
    with _lock:
        _load()
        return _ratios.get(model or "", STARTING_RATIO)


def estimate(model: Optional[str], messages: Iterable[dict], extra_chars: int = 0) -> int:
    """Tokens ``messages`` (plus ``extra_chars`` of tool schema) will count as for ``model``."""
    raw = raw_tokens(messages) + extra_chars / CHARS_PER_TOKEN
    return int(raw * ratio(model)) + 1


def observe(model: Optional[str], raw_estimate: int, counted: int) -> None:
    """Learn ``model``'s ratio from a prompt Ollama counted at ``counted`` tokens."""
    if not model or raw_estimate <= 0 or counted <= 0 or not _live():
        return
    seen = min(max(counted / raw_estimate, RATIO_BOUNDS[0]), RATIO_BOUNDS[1])
    with _lock:
        _load()
        old = _ratios.get(model)
        _ratios[model] = seen if old is None else old + RATIO_LEARNING_RATE * (seen - old)
        _save(force=old is None)


def reply_reserve(window: int, answer_tokens: int, thinking_tokens: int = 0) -> int:
    """Tokens held back for the reply in a ``window``-token call."""
    wanted = max(1, int(answer_tokens) + max(0, int(thinking_tokens)))
    cap = max(MIN_REPLY_TOKENS, int(window * MAX_REPLY_SHARE))
    return min(wanted, cap, max(1, int(window) // 2))


def reply_budget(window: int, estimated: int, wanted: int, reserve: int) -> int:
    """num_predict for a call: what is ``wanted``, cut to the room the prompt
    leaves, but never below the ``reserve`` set aside for the reply.

    The estimate is a guess and runs high before a model's first counted call
    (STARTING_RATIO): qwen3.5:4b in a 4,096 window was estimated at 4,272 and
    counted at 2,330, and the room left (none) became a one-token reply. A prompt
    that really fills the window is refitted on Ollama's own count afterwards."""
    room = int(window) - int(estimated)
    return max(1, min(int(wanted), max(int(reserve), room)))


def record(**row) -> None:
    """Append one chat call to the ledger; never raises."""
    if not _live():
        return
    row.setdefault("ts", round(time.time(), 3))
    path = _ledger_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Context ledger write skipped: {exc}")


def filled_window(window: int, prompt_tokens: int, output_tokens: int) -> bool:
    """True when a call that stopped for length stopped because the window was full."""
    return window > 0 and prompt_tokens + output_tokens >= window - 32


def _set_ratio_for_tests(model: str, value: float) -> None:
    with _lock:
        _ratios[model] = value


def _reset_for_tests() -> None:
    global _loaded
    with _lock:
        _ratios.clear()
        _loaded = True


__all__: List[str] = [
    "raw_tokens", "ratio", "estimate", "observe", "reply_reserve", "reply_budget", "record", "filled_window",
]
