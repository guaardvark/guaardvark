"""Model licenses and the Commercial-safe models switch.

Every model table declares a ``license`` next to each entry: one of the
records below, or a record of its own for a license only that model uses.
A record is::

    {"name": ..., "spdx": ... or None, "url": ... or None,
     "commercial": "yes" | "no" | "conditional" | "unknown",
     "condition": the terms, in a sentence, when not a plain "yes"}

``commercial`` is "conditional" when the license allows commercial use only
under terms (a revenue cap, a signed form, excluded territories, a required
credit in the product) and "unknown" when the license was not confirmed.

Commercial-safe models (Settings, off by default) installs and runs a "yes"
record freely and refuses a "no" record. A "conditional" or "unknown" record
is refused until the person acknowledges that license ("I meet these
conditions", "I've checked this license"); the acknowledgement is kept with
the setting, covers every model under the same license and can be withdrawn
in Settings. Every install route, model list and generation path asks this
module; none of them decides on its own. Nothing here reads the network: the
records are static data.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

SETTING_KEY = "commercial_safe_models"
# A JSON object, license key -> {name, kind, at}: the licenses a person acknowledged.
ACK_SETTING_KEY = "commercial_safe_acknowledged"
ENV_VAR = "GUAARDVARK_COMMERCIAL_SAFE_MODELS"
SETTING_LABEL = "Commercial-safe models"

COMMERCIAL_VALUES = ("yes", "no", "conditional", "unknown")


def _record(name: str, spdx: Optional[str] = None, url: Optional[str] = None,
            commercial: str = "unknown", condition: Optional[str] = None) -> dict:
    if commercial not in COMMERCIAL_VALUES:
        raise ValueError(f"commercial must be one of {COMMERCIAL_VALUES}, got {commercial!r}")
    return {"name": name, "spdx": spdx, "url": url, "commercial": commercial, "condition": condition}


# ── Licenses many entries share ───────────────────────────────────────────
APACHE_2 = _record("Apache License 2.0", "Apache-2.0",
                   "https://www.apache.org/licenses/LICENSE-2.0", "yes")
MIT = _record("MIT License", "MIT", "https://opensource.org/license/mit", "yes")
BSD_3 = _record("BSD 3-Clause License", "BSD-3-Clause",
                "https://opensource.org/license/bsd-3-clause", "yes")
CC_BY_4 = _record("Creative Commons Attribution 4.0", "CC-BY-4.0",
                  "https://creativecommons.org/licenses/by/4.0/", "yes")
CC0_1 = _record("Creative Commons Zero 1.0", "CC0-1.0",
                "https://creativecommons.org/publicdomain/zero/1.0/", "yes")
CREATIVEML_OPENRAIL_M = _record(
    "CreativeML Open RAIL-M", "CreativeML-OpenRAIL-M",
    "https://huggingface.co/spaces/CompVis/stable-diffusion-license", "yes")
OPENRAIL_PP_M = _record(
    "CreativeML Open RAIL++-M", "OpenRAIL++",
    "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md", "yes")
CC_BY_NC_4 = _record("Creative Commons Attribution-NonCommercial 4.0", "CC-BY-NC-4.0",
                     "https://creativecommons.org/licenses/by-nc/4.0/", "no")
CC_BY_NC_SA_4 = _record("Creative Commons Attribution-NonCommercial-ShareAlike 4.0",
                        "CC-BY-NC-SA-4.0",
                        "https://creativecommons.org/licenses/by-nc-sa/4.0/", "no")
WTFPL = _record("WTFPL", "WTFPL", "http://www.wtfpl.net/", "yes")
PUBLIC_DOMAIN = _record("Public domain", None, None, "yes")

# ── Licenses with terms, used by more than one model table ────────────────
# Each was read from the license text on the date in its comment.
# Read 2026-12-02 (github.com/black-forest-labs/flux, LICENSE-FLUX1-dev).
FLUX_DEV_NON_COMMERCIAL = _record(
    "FLUX.1 [dev] Non-Commercial License v1.1.1", None,
    "https://huggingface.co/black-forest-labs/FLUX.1-dev/blob/main/LICENSE.md", "no",
    "The model may be run for non-commercial purposes only; commercial use needs a license "
    "from Black Forest Labs. Pictures already made with it may be used commercially.")
# Read 2026-12-02 (stabilityai/sdxl-turbo LICENSE.md; agreement dated 5 July 2024).
STABILITY_COMMUNITY = _record(
    "Stability AI Community License", None,
    "https://huggingface.co/stabilityai/sdxl-turbo/blob/main/LICENSE.md", "conditional",
    "commercial use requires registering with Stability AI and ends once annual revenue "
    "passes US$1,000,000, when an Enterprise license is needed")
# Read 2026-12-02 (Krea 2 Community License Agreement v1, 22 June 2026).
KREA2_COMMUNITY = _record(
    "Krea 2 Community License v1", None, "https://huggingface.co/krea/Krea-2-Turbo", "conditional",
    "commercial use only while company-wide revenue over the last twelve months is under "
    "US$1,000,000; above that an Enterprise license is needed")
# The license named on the model card (license_name
# ideogram-non-commercial-model-agreement); its text was not read in full here.
IDEOGRAM_NON_COMMERCIAL = _record(
    "Ideogram Non-Commercial Model Agreement", None,
    "https://huggingface.co/ideogram-ai/ideogram-4-fp8/blob/main/LICENSE.md", "no",
    "Non-commercial use only; Ideogram sells commercial licenses for the weights.")
# Read 2026-12-02 (github.com/deepinsight/insightface README, "License").
INSIGHTFACE_MODELS = _record(
    "InsightFace model license", None, "https://github.com/deepinsight/insightface#license", "no",
    "The pretrained models are for non-commercial research only; commercial licenses are "
    "sold by InsightFace.")
# Read 2026-12-02 (github.com/sczhou/CodeFormer LICENSE).
S_LAB_1 = _record(
    "S-Lab License 1.0", None, "https://github.com/sczhou/CodeFormer/blob/master/LICENSE", "no",
    "Redistribution and use for non-commercial purposes only.")
# Read 2026-12-02 (github.com/TencentARC/GFPGAN LICENSE): the repository is
# Apache 2.0 "except for the third-party components" (StyleGAN2 code under
# NVIDIA's non-commercial license, DFDNet under CC BY-NC-SA), and nothing
# published says which terms cover the weights.
GFPGAN = _record(
    "Apache License 2.0 with non-commercial third-party components", None,
    "https://github.com/TencentARC/GFPGAN/blob/master/LICENSE", "unknown",
    "the license excepts third-party components that are non-commercial")

# Read 2026-12-03 (huggingface.co/facebook/dinov3-vitl16-pretrain-lvd1689m LICENSE.md,
# "DINOv3 License", last updated 19 August 2025). Section 1.a grants a worldwide,
# royalty-free license to use, copy, modify and distribute, with no
# non-commercial clause; 1.b.i asks for a copy of the agreement with any
# redistribution; 1.b.ii asks published research to acknowledge DINO; 1.b.v
# excludes ITAR, trade-control, military, nuclear, espionage and weapons uses.
# Recorded as "yes" with its terms shown; the product credits it as "Built with
# DINOv3" wherever the encoder is installed.
DINOV3_LICENSE = {
    **_record(
        "DINOv3 License", None,
        "https://huggingface.co/facebook/dinov3-vitl16-pretrain-lvd1689m/blob/main/LICENSE.md",
        "yes",
        "Commercial use is allowed. Redistributing the weights requires a copy of the DINOv3 "
        "License; research publications must acknowledge DINO; uses under ITAR or trade "
        "controls, and military, nuclear, espionage or weapons uses are excluded."),
    "attribution": "Built with DINOv3",
}

UNKNOWN = _record("License not recorded", None, None, "unknown")

# Short ids an entry (or a Hugging Face model card) may carry instead of a
# record, lower-cased. A card tag that is not here reads as "unknown": a
# custom license ("other") has terms nobody here has read.
_BY_ID = {
    "apache-2.0": APACHE_2,
    "mit": MIT,
    "bsd-3-clause": BSD_3,
    "bsd-3-clause-clear": _record("BSD 3-Clause Clear License", "BSD-3-Clause-Clear", None, "yes"),
    "bsd-2-clause": _record("BSD 2-Clause License", "BSD-2-Clause", None, "yes"),
    "bsd": _record("BSD License", None, None, "yes"),
    "isc": _record("ISC License", "ISC", None, "yes"),
    "unlicense": _record("The Unlicense", "Unlicense", None, "yes"),
    "cc0-1.0": CC0_1,
    "wtfpl": WTFPL,
    "cc-by-4.0": CC_BY_4,
    "cc-by-3.0": _record("Creative Commons Attribution 3.0", "CC-BY-3.0", None, "yes"),
    "cc-by-2.0": _record("Creative Commons Attribution 2.0", "CC-BY-2.0", None, "yes"),
    "cc-by-sa-4.0": _record("Creative Commons Attribution-ShareAlike 4.0", "CC-BY-SA-4.0", None, "yes"),
    "cc-by-sa-3.0": _record("Creative Commons Attribution-ShareAlike 3.0", "CC-BY-SA-3.0", None, "yes"),
    "openmdw-1.1": _record("OpenMDW License Agreement 1.1", None, None, "yes"),
    "openmdw-1.0": _record("OpenMDW License Agreement 1.0", "OpenMDW-1.0", None, "yes"),
    "cdla-permissive-2.0": _record("CDLA Permissive 2.0", "CDLA-Permissive-2.0", None, "yes"),
    "creativeml-openrail-m": CREATIVEML_OPENRAIL_M,
    "openrail++": OPENRAIL_PP_M,
    "openrail": _record("OpenRAIL", None, None, "yes"),
    "bigscience-openrail-m": _record("BigScience OpenRAIL-M", None, None, "yes"),
    "bigscience-bloom-rail-1.0": _record("BigScience BLOOM RAIL 1.0", None, None, "yes"),
    "cc-by-nc-4.0": CC_BY_NC_4,
    "cc-by-nc-sa-4.0": CC_BY_NC_SA_4,
    "cc-by-nc-nd-4.0": _record("Creative Commons Attribution-NonCommercial-NoDerivatives 4.0",
                               "CC-BY-NC-ND-4.0", None, "no"),
    "cc-by-nc-3.0": _record("Creative Commons Attribution-NonCommercial 3.0", "CC-BY-NC-3.0", None, "no"),
    "cc-by-nc-2.0": _record("Creative Commons Attribution-NonCommercial 2.0", "CC-BY-NC-2.0", None, "no"),
    "cc-by-nc-sa-3.0": _record("Creative Commons Attribution-NonCommercial-ShareAlike 3.0",
                               "CC-BY-NC-SA-3.0", None, "no"),
    "cc-by-nc-sa-2.0": _record("Creative Commons Attribution-NonCommercial-ShareAlike 2.0",
                               "CC-BY-NC-SA-2.0", None, "no"),
    "cc-by-nc-nd-3.0": _record("Creative Commons Attribution-NonCommercial-NoDerivatives 3.0",
                               "CC-BY-NC-ND-3.0", None, "no"),
}


def license_record(value: Any) -> dict:
    """The record for an entry's ``license`` value.

    ``value`` is a record, a short id ("Apache-2.0", a model card's
    ``license`` tag) or nothing. An id this module does not know, and a
    missing license, read as "unknown", never as usable.
    """
    if isinstance(value, dict):
        name = value.get("name") or value.get("spdx")
        commercial = value.get("commercial")
        if commercial not in COMMERCIAL_VALUES:
            known = _BY_ID.get(str(value.get("spdx") or name or "").strip().lower())
            commercial = known["commercial"] if known else "unknown"
        return {
            "name": name or UNKNOWN["name"],
            "spdx": value.get("spdx"),
            "url": value.get("url"),
            "commercial": commercial,
            "condition": value.get("condition") or value.get("note"),
        }
    text = str(value or "").strip()
    if not text:
        return dict(UNKNOWN)
    known = _BY_ID.get(text.lower())
    if known:
        return dict(known)
    return _record(text, None, None, "unknown")


def entry_license(entry: Any) -> dict:
    """The license record of a model table entry (its ``license`` key)."""
    if isinstance(entry, dict) and "license" in entry:
        return license_record(entry.get("license"))
    return dict(UNKNOWN)


def is_commercially_usable(entry: Any) -> bool:
    """True only when the entry's license is recorded as a plain "yes"."""
    return entry_license(entry)["commercial"] == "yes"


# ── The switch and the acknowledgements ───────────────────────────────────
# Render workers and download threads read these without an app context, so
# the values are kept per process for a few seconds; a change made in
# Settings reaches this process at once and the others within the window.
CACHE_S = 5.0
_TRUTHY = {"true", "1", "yes", "on"}
_seen: dict = {"value": None, "at": 0.0, "acks": {}}


def _read_row(key: str) -> Optional[str]:
    try:
        try:
            from flask import has_app_context
            in_app = has_app_context()
        except ImportError:
            in_app = False
        if in_app:
            from backend.utils.settings_utils import get_setting

            return get_setting(key, default=None)
        from backend.celery_beat_gates import _read_setting

        return _read_setting(key, None)
    except Exception as e:
        logger.warning("%s unreadable (%s)", key, e)
        return None


def _read_enabled() -> bool:
    raw = _read_row(SETTING_KEY)
    if raw is None:
        raw = os.environ.get(ENV_VAR, "")
    return str(raw).strip().lower() in _TRUTHY


def _read_acks() -> dict:
    raw = _read_row(ACK_SETTING_KEY)
    try:
        data = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        data = {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _refresh() -> None:
    now = time.monotonic()
    if _seen.get("value") is not None and now - _seen.get("at", 0.0) < CACHE_S:
        return
    try:
        value = _read_enabled()
    except Exception as e:
        logger.warning("%s unreadable (%s); treating it as off", SETTING_KEY, e)
        value = False
    # Nothing reads the acknowledgements while the switch is off.
    acks = _read_acks() if value else {}
    _seen.update(value=bool(value), at=now, acks=acks)


def commercial_safe_enabled() -> bool:
    """Whether Commercial-safe models is on (Settings, then the environment; off unless set)."""
    _refresh()
    return bool(_seen.get("value"))


def set_commercial_safe_enabled(enabled: bool) -> bool:
    """Store the switch. Needs an app context (a route). Returns what was stored."""
    from backend.utils.settings_utils import get_setting, save_setting

    save_setting(SETTING_KEY, "true" if enabled else "false")
    # Read back: save_setting logs a failed write instead of raising.
    stored = bool(get_setting(SETTING_KEY, default=False, cast=bool))
    _seen.update(value=stored, at=time.monotonic(), acks=_read_acks() if stored else {})
    return stored


def forget_cached_setting() -> None:
    _seen.update(value=None, at=0.0, acks={})


def _slug(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def license_key(record: dict, subject: Any = None) -> str:
    """What an acknowledgement is filed under.

    A named license has one key however many models carry it, so one
    acknowledgement of the MiniMax H3 license covers every H3 entry. A model
    with no confirmed license is acknowledged on its own: "unknown" says
    nothing about which license it is, so the key names the model too.
    """
    if record.get("commercial") == "unknown":
        name = record.get("name")
        named = "" if not name or name == UNKNOWN["name"] else _slug(name) + ":"
        return f"unknown:{named}{_slug(subject) or 'model'}"
    return _slug(record.get("spdx") or record.get("name")) or "licence"


# ── Which licenses can be acknowledged ────────────────────────────────────
# Every model table the gates read, each through the iterator its own gate
# uses (``license_entries()``: the ``(entry, name)`` pairs handed to
# commercial_block_reason), so the index cannot name a license no gate asks
# about or miss one a gate does.
LICENSE_SOURCES = (
    "backend.services.video_model_registry",
    "backend.services.offline_image_generator",
    "backend.services.media_model_registry",
    "backend.services.audio_foundry_models",
    "backend.api.voice_api",
    "backend.services.upscaling_license",
    "backend.services.training_base_models",
    "backend.services.ollama_model_catalog",
    "backend.services.identity_encoder",
    "backend.services.face_restoration_service",
    "backend.utils.reranker",
    "backend.utils.docling_loader",
)
_index: dict = {"keys": None, "at": 0.0, "complete": False}


def _source_entries(module_name: str):
    import importlib

    return importlib.import_module(module_name).license_entries()


def _build_index() -> dict:
    """{licence key: {name, kind, condition, url, models}} for every license on
    this install that a person may acknowledge ("conditional" or "unknown").

    A table that cannot be read now (a stopped plugin, an engine this process
    has not built) contributes nothing, so its licenses cannot be
    acknowledged until it can.
    """
    keys: dict = {}
    _index["complete"] = True
    for module_name in LICENSE_SOURCES:
        try:
            pairs = list(_source_entries(module_name))
        except Exception as e:  # noqa: BLE001 - one unreadable table must not hide the rest
            logger.debug("license entries of %s not read: %s", module_name, e)
            _index["complete"] = False
            continue
        for entry, name in pairs:
            record = entry_license(entry)
            kind = record["commercial"]
            if kind not in ("conditional", "unknown"):
                continue
            label = str(name or (entry.get("name") if isinstance(entry, dict) else "") or "")
            key = license_key(record, _subject(entry, name))
            known = keys.setdefault(key, {
                # An unknown license has no name worth showing; the model has.
                "name": label if kind == "unknown" else record.get("name"),
                "kind": kind,
                "condition": record.get("condition"),
                "url": record.get("url"),
                "models": [],
            })
            if label and label not in known["models"]:
                known["models"].append(label)
    return keys


def acknowledgeable(fresh: bool = False) -> dict:
    """_build_index(), kept for CACHE_S like the setting. ``fresh`` rebuilds it."""
    now = time.monotonic()
    if fresh or _index["keys"] is None or now - _index["at"] >= CACHE_S:
        _index.update(keys=_build_index(), at=now)
    return _index["keys"]


def forget_license_index() -> None:
    """Call when a model table changes (a model added from Hugging Face, or removed)."""
    _index.update(keys=None, at=0.0)


def acknowledged() -> dict:
    """{licence key: {name, kind, condition, url, at}} of the acknowledgements
    in force, described from this install's own license records.

    A stored key that no model here carries any more, or whose license is no
    longer one that can be acknowledged, is left out; the gates never look
    such a key up, since they ask by the key of the record in front of them.
    """
    stored = _read_acks()
    if not stored:
        return {}
    known = acknowledgeable()
    return {
        key: {**{f: known[key][f] for f in ("name", "kind", "condition", "url")},
              "at": value.get("at")}
        for key, value in stored.items() if key in known
    }


def is_acknowledged(key: str) -> bool:
    _refresh()
    return key in (_seen.get("acks") or {})


def _store_acks(acks: dict) -> dict:
    from backend.utils.settings_utils import save_setting

    save_setting(ACK_SETTING_KEY, json.dumps(acks, sort_keys=True))
    stored = _read_acks()
    _seen["acks"] = stored if _seen.get("value") else {}
    return stored


class NotAcknowledgeable(ValueError):
    """The key names no license on this install that a person may acknowledge."""


def _non_commercial_keys() -> set:
    keys = set()
    for module_name in LICENSE_SOURCES:
        try:
            for entry, name in _source_entries(module_name):
                record = entry_license(entry)
                if record["commercial"] == "no":
                    keys.add(license_key(record, _subject(entry, name)))
        except Exception:  # noqa: BLE001 - only the wording of a refusal depends on it
            continue
    return keys


def acknowledge(key: Any) -> dict:
    """Record that the person meets (or has checked) the license filed under
    ``key``. Needs an app context (a route). Returns acknowledged().

    Only the key is taken from the caller, and only a key that a model on
    this install carries with a "conditional" or "unknown" license. What is
    stored (name, kind, condition, url) is this install's own record.
    """
    key = key.strip() if isinstance(key, str) else ""
    known = acknowledgeable(fresh=True).get(key) if key else None
    if not known:
        if key and key in _non_commercial_keys():
            raise NotAcknowledgeable(
                "That license does not allow commercial use and cannot be acknowledged.")
        raise NotAcknowledgeable("No model on this install carries that license.")
    acks = _read_acks()
    if _index.get("complete"):
        # Every table was read, so a stored key none of them carries is stale.
        # With a table unreadable (a stopped plugin) its keys are kept.
        acks = {k: v for k, v in acks.items() if k in acknowledgeable()}
    acks[key] = {
        **{f: known[f] for f in ("name", "kind", "condition", "url")},
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _store_acks(acks)
    return acknowledged()


def revoke(key: Any) -> dict:
    """Withdraw one acknowledgement. Needs an app context. Returns acknowledged()."""
    acks = _read_acks()
    acks.pop(key.strip() if isinstance(key, str) else "", None)
    _store_acks(acks)
    return acknowledged()


# ── What every gate asks ──────────────────────────────────────────────────
class LicenseRefusal(str):
    """A refusal sentence that carries what the UI needs to offer the way
    through: ``ack`` is {key, kind, name, condition, url} for a license a
    person may acknowledge, None for a non-commercial one."""

    ack: Optional[dict]

    def __new__(cls, message: str, ack: Optional[dict] = None):
        obj = super().__new__(cls, message)
        obj.ack = ack
        return obj

    def __reduce__(self):
        return (LicenseRefusal, (str(self), self.ack))


def refusal_details(reason: Any) -> Optional[dict]:
    """The acknowledgement a refusal offers, for a response body; None when it offers none."""
    return getattr(reason, "ack", None)


def render_failure(reason: Any):
    """``reason`` as the RenderFailure a generation path returns, keeping its ``ack``."""
    from backend.services.job_types import RenderErrorKind, RenderFailure

    failure = RenderFailure(RenderErrorKind.LICENSE_NOT_COMMERCIAL, str(reason))
    failure.ack = refusal_details(reason)
    return failure


def license_reason(record: dict, name: str) -> Optional[str]:
    """Why ``name`` is not commercially usable under ``record``; None when it is."""
    commercial = record.get("commercial")
    if commercial == "yes":
        return None
    licence = record.get("name") or UNKNOWN["name"]
    condition = (record.get("condition") or "").strip().rstrip(".")
    if commercial == "no":
        return f"{name} uses a non-commercial license ({licence})"
    if commercial == "conditional":
        terms = f": {condition}" if condition else ""
        return f"{name} allows commercial use only under conditions ({licence}{terms})"
    if licence == UNKNOWN["name"]:
        return f"{name} has no license on record, so commercial use is not confirmed"
    return f"{name} is under a license not confirmed for commercial use ({licence})"


ACK_HINT = {
    "conditional": "Confirm you meet the conditions on the model's row to use it.",
    "unknown": "Confirm you have checked its license on the model's row to use it.",
}


def refusal_message(reason: str, kind: Optional[str] = None) -> str:
    hint = ACK_HINT.get(kind or "")
    return f"{reason}; {SETTING_LABEL} is on in Settings." + (f" {hint}" if hint else "")


def _subject(entry: Any, name: Optional[str]) -> Any:
    if isinstance(entry, dict):
        for field in ("id", "hf_repo", "repo", "repo_id", "name"):
            if entry.get(field):
                return entry[field]
    return name


def commercial_block_reason(entry: Any, name: Optional[str] = None) -> Optional[str]:
    """The refusal for installing or running ``entry``; None when it may be used.

    None whenever Commercial-safe models is off, for a "yes" license, and for
    a "conditional" or "unknown" one the person has acknowledged. ``entry``
    is a model table entry; ``name`` is what the person knows the model as.
    The refusal is a LicenseRefusal: for a license that can be acknowledged
    it carries the key and terms to offer that in place.
    """
    if not commercial_safe_enabled():
        return None
    label = name or (entry.get("name") if isinstance(entry, dict) else None) or "This model"
    record = entry_license(entry)
    reason = license_reason(record, label)
    if not reason:
        return None
    kind = record["commercial"]
    if kind == "no":
        return LicenseRefusal(refusal_message(reason), None)
    key = license_key(record, _subject(entry, name))
    if is_acknowledged(key):
        return None
    return LicenseRefusal(refusal_message(reason, kind), {
        "key": key,
        "kind": kind,
        "name": record.get("name"),
        "condition": record.get("condition"),
        "url": record.get("url"),
    })


def first_block_reason(entries) -> Optional[str]:
    """commercial_block_reason for the first blocked of ``(entry, name)`` pairs.

    For a model that loads companions (encoders, VAEs, speed LoRAs): each is
    its own download with its own license.
    """
    if not commercial_safe_enabled():
        return None
    for entry, name in entries:
        reason = commercial_block_reason(entry, name)
        if reason:
            return reason
    return None


def block_fields(reason: Any) -> dict:
    """The three row fields for a refusal (or for None)."""
    return {
        "commercial_blocked": bool(reason),
        "commercial_block_reason": str(reason) if reason else None,
        # What "I meet these conditions" would record; None when the license
        # is non-commercial, the row is not blocked or the switch is off.
        "commercial_ack": refusal_details(reason),
    }


def license_fields(entry: Any, name: Optional[str] = None) -> dict:
    """What a model list row carries about the license, for the pickers.

    ``commercial_blocked`` is true only while the switch is on; the reason is
    the same sentence the install and generation gates return.
    """
    return {"license_info": entry_license(entry), **block_fields(commercial_block_reason(entry, name))}


def card_license_fields(card_license: Any, repo: str) -> dict:
    """license_fields for a Hugging Face repo about to be added, judged by the
    ``license`` tag of its model card (None when the card has none)."""
    return license_fields({"license": card_license, "hf_repo": repo}, repo)


class CommercialLicenseBlocked(RuntimeError):
    """Raised by a loader that has no refusal value to return."""
