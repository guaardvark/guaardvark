"""Model licences and the Commercial-safe models switch.

Every model table declares a ``license`` next to each entry: one of the
records below, or a record of its own for a licence only that model uses.
A record is::

    {"name": ..., "spdx": ... or None, "url": ... or None,
     "commercial": "yes" | "no" | "conditional" | "unknown",
     "condition": the terms, in a sentence, when not a plain "yes"}

``commercial`` is "conditional" when the licence allows commercial use only
under terms (a revenue cap, a signed form, excluded territories, a required
credit in the product) and "unknown" when the licence was not confirmed.

Commercial-safe models (Settings, off by default) refuses to install or run
anything whose record is not "yes". Every install route, model list and
generation path asks this module; none of them decides on its own. Nothing
here reads the network: the records are static data.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

SETTING_KEY = "commercial_safe_models"
ENV_VAR = "GUAARDVARK_COMMERCIAL_SAFE_MODELS"
SETTING_LABEL = "Commercial-safe models"

COMMERCIAL_VALUES = ("yes", "no", "conditional", "unknown")


def _record(name: str, spdx: Optional[str] = None, url: Optional[str] = None,
            commercial: str = "unknown", condition: Optional[str] = None) -> dict:
    if commercial not in COMMERCIAL_VALUES:
        raise ValueError(f"commercial must be one of {COMMERCIAL_VALUES}, got {commercial!r}")
    return {"name": name, "spdx": spdx, "url": url, "commercial": commercial, "condition": condition}


# ── Licences many entries share ───────────────────────────────────────────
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

# ── Licences with terms, used by more than one model table ────────────────
# Each was read from the licence text on the date in its comment.
# Read 2026-12-02 (github.com/black-forest-labs/flux, LICENSE-FLUX1-dev).
FLUX_DEV_NON_COMMERCIAL = _record(
    "FLUX.1 [dev] Non-Commercial License v1.1.1", None,
    "https://huggingface.co/black-forest-labs/FLUX.1-dev/blob/main/LICENSE.md", "no",
    "The model may be run for non-commercial purposes only; commercial use needs a licence "
    "from Black Forest Labs. Pictures already made with it may be used commercially.")
# Read 2026-12-02 (stabilityai/sdxl-turbo LICENSE.md; agreement dated 5 July 2024).
STABILITY_COMMUNITY = _record(
    "Stability AI Community License", None,
    "https://huggingface.co/stabilityai/sdxl-turbo/blob/main/LICENSE.md", "conditional",
    "commercial use requires registering with Stability AI and ends once annual revenue "
    "passes US$1,000,000, when an Enterprise licence is needed")
# Read 2026-12-02 (Krea 2 Community License Agreement v1, 22 June 2026).
KREA2_COMMUNITY = _record(
    "Krea 2 Community License v1", None, "https://huggingface.co/krea/Krea-2-Turbo", "conditional",
    "commercial use only while company-wide revenue over the last twelve months is under "
    "US$1,000,000; above that an Enterprise licence is needed")
# Read 2026-12-02 (github.com/deepinsight/insightface README, "License").
INSIGHTFACE_MODELS = _record(
    "InsightFace model licence", None, "https://github.com/deepinsight/insightface#license", "no",
    "The pretrained models are for non-commercial research only; commercial licences are "
    "sold by InsightFace.")
# Read 2026-12-02 (github.com/sczhou/CodeFormer LICENSE).
S_LAB_1 = _record(
    "S-Lab License 1.0", None, "https://github.com/sczhou/CodeFormer/blob/master/LICENSE", "no",
    "Redistribution and use for non-commercial purposes only.")

UNKNOWN = _record("Licence not recorded", None, None, "unknown")

# Short ids an entry (or a Hugging Face model card) may carry instead of a
# record, lower-cased. A card tag that is not here reads as "unknown": a
# custom licence ("other") has terms nobody here has read.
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
    missing licence, read as "unknown", never as usable.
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
    """The licence record of a model table entry (its ``license`` key)."""
    if isinstance(entry, dict) and "license" in entry:
        return license_record(entry.get("license"))
    return dict(UNKNOWN)


def is_commercially_usable(entry: Any) -> bool:
    """True only when the entry's licence is recorded as a plain "yes"."""
    return entry_license(entry)["commercial"] == "yes"


# ── The switch ────────────────────────────────────────────────────────────
# Render workers and download threads read the switch without an app context,
# so the value is kept per process for a few seconds; a change made in
# Settings reaches this process at once and the others within the window.
CACHE_S = 5.0
_TRUTHY = {"true", "1", "yes", "on"}
_seen: dict = {"value": None, "at": 0.0}


def _read_enabled() -> bool:
    raw = None
    try:
        from flask import has_app_context

        if has_app_context():
            from backend.utils.settings_utils import get_setting

            raw = get_setting(SETTING_KEY, default=None)
        else:
            from backend.celery_beat_gates import _read_setting

            raw = _read_setting(SETTING_KEY, None)
    except Exception as e:
        logger.warning("%s unreadable (%s); falling back to the environment", SETTING_KEY, e)
    if raw is None:
        raw = os.environ.get(ENV_VAR, "")
    return str(raw).strip().lower() in _TRUTHY


def commercial_safe_enabled() -> bool:
    """Whether Commercial-safe models is on (Settings, then the environment; off unless set)."""
    now = time.monotonic()
    if _seen["value"] is not None and now - _seen["at"] < CACHE_S:
        return _seen["value"]
    try:
        value = _read_enabled()
    except Exception as e:
        logger.warning("%s unreadable (%s); treating it as off", SETTING_KEY, e)
        value = False
    _seen.update(value=bool(value), at=now)
    return _seen["value"]


def set_commercial_safe_enabled(enabled: bool) -> bool:
    """Store the switch. Needs an app context (a route). Returns what was stored."""
    from backend.utils.settings_utils import get_setting, save_setting

    save_setting(SETTING_KEY, "true" if enabled else "false")
    # Read back: save_setting logs a failed write instead of raising.
    stored = bool(get_setting(SETTING_KEY, default=False, cast=bool))
    _seen.update(value=stored, at=time.monotonic())
    return stored


def forget_cached_setting() -> None:
    _seen.update(value=None, at=0.0)


# ── What every gate asks ──────────────────────────────────────────────────
def license_reason(record: dict, name: str) -> Optional[str]:
    """Why ``name`` is not commercially usable under ``record``; None when it is."""
    commercial = record.get("commercial")
    if commercial == "yes":
        return None
    licence = record.get("name") or UNKNOWN["name"]
    condition = (record.get("condition") or "").strip().rstrip(".")
    if commercial == "no":
        return f"{name} uses a non-commercial licence ({licence})"
    if commercial == "conditional":
        terms = f": {condition}" if condition else ""
        return f"{name} allows commercial use only under conditions ({licence}{terms})"
    if licence == UNKNOWN["name"]:
        return f"{name} has no licence on record, so commercial use is not confirmed"
    return f"{name} is under a licence not confirmed for commercial use ({licence})"


def refusal_message(reason: str) -> str:
    return f"{reason}; {SETTING_LABEL} is on in Settings."


def commercial_block_reason(entry: Any, name: Optional[str] = None) -> Optional[str]:
    """The refusal for installing or running ``entry``; None when it may be used.

    None whenever Commercial-safe models is off. ``entry`` is a model table
    entry; ``name`` is what the person knows the model as.
    """
    if not commercial_safe_enabled():
        return None
    label = name or (entry.get("name") if isinstance(entry, dict) else None) or "This model"
    reason = license_reason(entry_license(entry), label)
    return refusal_message(reason) if reason else None


def first_block_reason(entries) -> Optional[str]:
    """commercial_block_reason for the first blocked of ``(entry, name)`` pairs.

    For a model that loads companions (encoders, VAEs, speed LoRAs): each is
    its own download with its own licence.
    """
    if not commercial_safe_enabled():
        return None
    for entry, name in entries:
        reason = commercial_block_reason(entry, name)
        if reason:
            return reason
    return None


def license_fields(entry: Any, name: Optional[str] = None) -> dict:
    """What a model list row carries about the licence, for the pickers.

    ``commercial_blocked`` is true only while the switch is on; the reason is
    the same sentence the install and generation gates return.
    """
    record = entry_license(entry)
    reason = commercial_block_reason(entry, name)
    return {
        "license_info": record,
        "commercial_blocked": bool(reason),
        "commercial_block_reason": reason,
    }


def card_license_fields(card_license: Any, repo: str) -> dict:
    """license_fields for a Hugging Face repo about to be added, judged by the
    ``license`` tag of its model card (None when the card has none)."""
    return license_fields({"license": card_license}, repo)


class CommercialLicenseBlocked(RuntimeError):
    """Raised by a loader that has no refusal value to return."""
