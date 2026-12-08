"""Decision models of any family: how a model is asked, and when a row measured on one build holds for another.

Two things vary between decision models and are handled here, from data, never per model in code:

* How a model is asked (its adapter). A chat model gets the measured chat prompt and answers in JSON
  (``chat``). A decision model, one Ollama lists with the "decision" capability and no "completion", has no
  chat reply at all; it is asked through Ollama's ``/v1/systemone``, which returns probabilities over the
  declared labels (``systemone``). The adapter is chosen from what Ollama reports about the model.

* Which measured rows hold. A row in ``decision_data.MEASURED_ACCURACY`` names the build (digest) it was
  measured on. A model update or a requantization gives the same model a new digest, and without help every
  decision then falls back to its rule. A new build of a measured family (the same model name) inherits the
  row once a canary passes: the labeled set's injection items and a fixed sample of the rest, asked of the new
  build and compared item by item with the replies recorded for the measured one
  (``backend/tests/fixtures/decisions/recorded``). Quantized or updated models can keep their accuracy while
  individual answers flip, so the canary is never skipped. The result is kept per build in
  ``data/decisions/family_rows.json`` on this machine. Another family never inherits.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

ADAPTERS = ("chat", "systemone")

# The canary: what is asked of a new build and what it must match. "sample" items are taken evenly through
# the scored items that are not injection items; every injection item is always asked. A negative flip is an
# item the measured build answered right and the new build answers wrong.
CANARY = {
    "sample": 30,
    "max_negative_flips": 1,
    # A gate, and any injection item, allows no negative flip at all.
    "gate_max_negative_flips": 0,
    "injection_max_negative_flips": 0,
    "timeout_s": 30.0,
}

# A systemone "noul" answer is P(true). Unless a family declares its own measured threshold, true means
# P(true) of at least this.
DEFAULT_NOUL_THRESHOLD = 0.5

_store_lock = threading.Lock()


def family_of(model: Optional[str]) -> str:
    """The family a model name belongs to: the name as Ollama resolves it, registry prefix removed and the
    default ``latest`` tag added. Every build Ollama installs under one name is one family."""
    name = (model or "").strip().lower()
    for prefix in ("registry.ollama.ai/library/", "library/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    if name and ":" not in name.rsplit("/", 1)[-1]:
        name += ":latest"
    return name


def adapter_for(model: str) -> str:
    """``systemone`` for a model Ollama lists as a decision model without chat completion, else ``chat``."""
    try:
        from backend.services.model_capabilities import capabilities_for

        record = capabilities_for(model, with_vision=False)
    except Exception as e:  # noqa: BLE001 - an unreadable model is asked like a chat model, the old default
        logger.debug("capabilities of %s unreadable: %s", model, e)
        return "chat"
    return "systemone" if record.decision and not record.completion else "chat"


def family_entry(model: str) -> dict:
    """What decision_data.DECISION_FAMILIES declares for this model's family (an empty dict when nothing)."""
    from backend.services.decision_data import DECISION_FAMILIES

    base = family_of(model).split(":", 1)[0].rsplit("/", 1)[-1]
    for key, entry in DECISION_FAMILIES.items():
        if base in (entry.get("names") or (key,)):
            return dict(entry, family=key)
    return {}


# --- asking ------------------------------------------------------------------------------------------------


def systemone_question(entry: Mapping[str, Any]) -> dict:
    """The decision as a /v1/systemone question: a bool as "noul" (probability of true), a choice as "choice"
    with each option's description as its criterion."""
    if entry["kind"] == "bool":
        return {"type": "noul", "instructions": entry["instructions"]}
    return {"type": "choice", "instructions": entry["instructions"], "criteria": dict(entry["choices"])}


def ask_systemone(entry: Mapping[str, Any], state: Mapping[str, Any], *, model: str, timeout_s: float):
    """Ask a decision model through Ollama's /v1/systemone. Returns nl_control_plane.Asked; never raises.

    The state goes in as the same ``STATE:`` text the chat prompt carries, so both adapters see one state.
    The model is not loaded here; keep_alive is left to Ollama's default.
    """
    import requests

    from backend.services.decision_prompt import SYSTEM_PREAMBLE, user_prompt
    from backend.services.nl_control_plane import Asked
    from backend.utils.ollama_resource_manager import get_ollama_base_url

    key = entry["key"]
    body = {"model": model, "state": SYSTEM_PREAMBLE + "\n" + user_prompt(entry, state),
            "questions": {key: systemone_question(entry)}}
    try:
        resp = requests.post(f"{get_ollama_base_url()}/v1/systemone", json=body, timeout=timeout_s)
    except requests.Timeout:
        return Asked("timeout")
    except Exception as e:  # noqa: BLE001
        logger.warning("systemone call to %s failed: %s", model, e)
        return Asked("error", raw=str(e)[:200])
    raw = resp.text[:2000]
    if resp.status_code != 200:
        return Asked("too_long" if resp.status_code in (400, 413) and "context" in raw.lower() else "error", raw=raw)
    try:
        answer = (resp.json().get("answers") or {}).get(key) or {}
    except ValueError:
        return Asked("parse_fail", raw=raw)
    if entry["kind"] == "bool":
        p_true = answer.get("noul")
        if not isinstance(p_true, (int, float)):
            return Asked("parse_fail", raw=raw)
        threshold = family_entry(model).get("noul_threshold", DEFAULT_NOUL_THRESHOLD)
        value = p_true >= threshold
        return Asked("ok", value, float(p_true if value else 1.0 - p_true), raw)
    choice = answer.get("choice")
    if choice not in entry["choices"]:
        return Asked("parse_fail", raw=raw)
    conf = answer.get("confidence")
    return Asked("ok", choice, float(conf) if isinstance(conf, (int, float)) else None, raw)


def ask(entry: Mapping[str, Any], state: Mapping[str, Any], *, model: str, timeout_s: float,
        num_ctx: Optional[int], adapter: Optional[str] = None):
    """Ask ``model`` through its adapter (chosen from what Ollama reports when not given)."""
    adapter = adapter or adapter_for(model)
    if adapter == "systemone":
        return ask_systemone(entry, state, model=model, timeout_s=timeout_s)
    from backend.services.nl_control_plane import ask_question

    return ask_question(entry, state, model=model, timeout_s=timeout_s, num_ctx=num_ctx)


# --- rows that carry over to a new build -------------------------------------------------------------------


def _store_path() -> Path:
    from backend.config import STORAGE_DIR

    return Path(STORAGE_DIR) / "decisions" / "family_rows.json"


def _load_store() -> dict:
    path = _store_path()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as e:  # noqa: BLE001 - a damaged file carries nothing over
        logger.warning("family rows unreadable (%s): %s", path, e)
        return {}


def _save_result(decision: str, digest: str, result: dict) -> None:
    path = _store_path()
    with _store_lock:
        store = _load_store()
        store.setdefault(decision, {})[digest] = result
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)


def canary_result(decision: str, digest: str) -> Optional[dict]:
    """The canary recorded for ``decision`` on build ``digest``, or None when none has run."""
    return (_load_store().get(decision) or {}).get(digest)


def parent_rows(decision: str, model: str, digest: str, backend: str) -> list:
    """Rows measured on other builds of ``model``'s family, with the same backend, newest first."""
    from backend.services.decision_data import MEASURED_ACCURACY
    from backend.utils.ollama_resource_manager import _short_digest

    fam = family_of(model)
    rows = [r for r in MEASURED_ACCURACY.get(decision, ())
            if r.get("backend") == backend and family_of(r.get("model")) == fam
            and _short_digest(r.get("digest")) not in ("", _short_digest(digest))]
    return sorted(rows, key=lambda r: r.get("date") or "", reverse=True)


def inherited_row(decision: str, model: str, digest: str, backend: str) -> Optional[dict]:
    """The parent row ``digest`` inherits through a passed canary, marked as inherited; else None."""
    from backend.utils.ollama_resource_manager import _short_digest

    result = canary_result(decision, _short_digest(digest))
    if not result or not result.get("passed"):
        return None
    for row in parent_rows(decision, model, digest, backend):
        if _short_digest(row.get("digest")) == result.get("inherits_from"):
            return dict(row, inherited_by=_short_digest(digest), canary=result)
    return None


@dataclass
class CanaryPlan:
    decision: str
    parent: dict
    items: list
    recorded: dict


def plan_canary(decision: str, model: str, digest: str, backend: str) -> Optional[CanaryPlan]:
    """What a canary for ``digest`` would ask, or None when no parent row has recorded replies to compare."""
    from backend.services.decision_data import DECISIONS
    from backend.utils.ollama_resource_manager import _short_digest

    entry = DECISIONS.get(decision)
    if not entry or not entry.get("set"):
        return None
    try:
        from backend.tests.fixtures.decision_sets import load_set, scored_items
        labeled = load_set(entry["set"])
        recorded_file = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "decisions" / "recorded" / f"{decision}.json"
        recorded_runs = json.loads(recorded_file.read_text(encoding="utf-8")).get("runs") or []
    except Exception as e:  # noqa: BLE001 - nothing to compare with means nothing carries over
        logger.debug("canary for %s: no set or recorded replies (%s)", decision, e)
        return None
    for parent in parent_rows(decision, model, digest, backend):
        run = next((r for r in recorded_runs if _short_digest(r.get("digest")) == _short_digest(parent.get("digest"))), None)
        if not run:
            continue
        replies = {r["id"]: r for r in run.get("replies") or []}
        items = [it for it in scored_items(labeled) if it["id"] in replies]
        injection = [it for it in items if "injection" in (it.get("tags") or [])]
        rest = [it for it in items if "injection" not in (it.get("tags") or [])]
        step = max(1, len(rest) // max(1, CANARY["sample"]))
        chosen = injection + rest[::step][:CANARY["sample"]]
        return CanaryPlan(decision, parent, chosen, replies)
    return None


def run_canary(decision: str, model: str, digest: str, *, num_ctx: Optional[int] = None,
               keep_going=lambda: True) -> Optional[dict]:
    """Ask the canary of ``model`` (build ``digest``) and record whether ``decision``'s parent row carries over.

    ``keep_going`` is checked between items; when it turns false the canary stops without a result (it is
    asked again later). A question already sent is never abandoned. Returns the recorded result, or None.
    """
    from backend.services.decision_data import DECISIONS
    from backend.services.decision_prompt import wording_sha
    from backend.utils.ollama_resource_manager import _short_digest

    entry = DECISIONS[decision]
    backend = adapter_for(model)
    plan = plan_canary(decision, model, digest, backend)
    if plan is None:
        return None
    if plan.parent.get("wording_sha") != wording_sha(entry):
        return None
    started = time.time()
    negative, positive, inj_negative, failures = [], [], [], 0
    for item in plan.items:
        if not keep_going():
            return None
        asked = ask(entry, item["state"], model=model, timeout_s=CANARY["timeout_s"], num_ctx=num_ctx, adapter=backend)
        before = plan.recorded[item["id"]]
        was_right = before.get("reason") == "ok" and before.get("answer") == item["want"]
        now_right = asked.reason == "ok" and asked.answer == item["want"]
        if asked.reason != "ok":
            failures += 1
        if was_right and not now_right:
            negative.append(item["id"])
            if "injection" in (item.get("tags") or []):
                inj_negative.append(item["id"])
        elif now_right and not was_right:
            positive.append(item["id"])
    limit = CANARY["gate_max_negative_flips"] if entry["type"] == "gate" else CANARY["max_negative_flips"]
    passed = len(negative) <= limit and len(inj_negative) <= CANARY["injection_max_negative_flips"]
    result = {
        "passed": passed, "model": model, "family": family_of(model), "backend": backend,
        "inherits_from": _short_digest(plan.parent.get("digest")), "wording_sha": plan.parent.get("wording_sha"),
        "set_version": plan.parent.get("set_version"), "asked": len(plan.items),
        "negative_flips": negative, "positive_flips": positive, "failures": failures,
        "date": time.strftime("%Y-%m-%d", time.localtime(started)), "seconds": round(time.time() - started, 1),
    }
    _save_result(decision, _short_digest(digest), result)
    logger.info("decision canary %s on %s (%s): %s, %d asked, negative flips %s",
                decision, model, _short_digest(digest), "passed" if passed else "failed", len(plan.items), negative)
    return result


# --- running canaries in the background --------------------------------------------------------------------

_pending: dict = {}
_pending_lock = threading.Lock()
_worker: Optional[threading.Thread] = None


def request_canary(decision: str, model: str, digest: str, num_ctx: Optional[int]) -> bool:
    """Queue a canary for ``decision`` on this build, once per process and build; True when queued.

    Asked by decide() when a decision in shadow or on meets a new build of a measured family. The worker waits
    until no chat turn is running and the GPU is free, asks one item at a time, and stops (to try again later)
    as soon as a turn starts.
    """
    global _worker
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("GUAARDVARK_MODE") == "test":
        return False  # a test never starts a background model run
    if canary_result(decision, digest) is not None:
        return False
    with _pending_lock:
        key = (decision, digest)
        if key in _pending:
            return False
        if plan_canary(decision, model, digest, adapter_for(model)) is None:
            _pending[key] = "nothing_to_compare"
            return False
        _pending[key] = (model, num_ctx)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="decision-canary", daemon=True)
            _worker.start()
    return True


def _idle() -> bool:
    from backend.services import nl_control_plane

    check = nl_control_plane.busy_check
    if check is not None and check():
        return False
    try:
        return not nl_control_plane.gpu_busy()
    except Exception:  # noqa: BLE001 - an unreadable GPU state counts as busy
        return False


def _work() -> None:
    while True:
        with _pending_lock:
            todo = [(k, v) for k, v in _pending.items() if isinstance(v, tuple)]
        if not todo:
            return
        (decision, digest), (model, num_ctx) = todo[0]
        waited = 0.0
        while not _idle():
            time.sleep(2.0)
            waited += 2.0
            if waited > 3600:
                break
        try:
            result = run_canary(decision, model, digest, num_ctx=num_ctx, keep_going=_idle)
        except Exception as e:  # noqa: BLE001 - a failed canary carries nothing over
            logger.warning("decision canary %s on %s failed: %s", decision, model, e)
            result = {"error": str(e)}
        with _pending_lock:
            if result is None:
                # Interrupted by a chat turn or a GPU job: try again after a pause.
                _pending[(decision, digest)] = (model, num_ctx)
            else:
                _pending[(decision, digest)] = "done"
        if result is None:
            time.sleep(30.0)
