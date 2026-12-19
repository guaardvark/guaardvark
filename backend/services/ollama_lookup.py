"""Find models in Ollama's online library, on request only.

Runs when a person searches in Manage Chat Models, never on a timer or at page
load. ollama.com has no JSON API for this (``/api/search``, ``/api/library``
and the registry's ``tags/list`` all answer 404), so the search page, a model's
page and its tags page are read as HTML. Markup changes degrade to fewer
fields, never to an error. Exactly one registry manifest is read per lookup:
the one Install would pull, to confirm it exists and get its exact size.

Network Access is asked first ("model-lookup"); answers are kept in memory for
an hour. Fit uses the same memory figures as the picks' "Needs X GB" chips.
"""

from __future__ import annotations

import html as _html
import logging
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.services import ollama_model_catalog as omc
from backend.services import ollama_update_check as ouc
from backend.utils import network_access as na

logger = logging.getLogger(__name__)

SITE = "https://ollama.com"
PURPOSE = ouc.PURPOSE
TIMEOUT_S = ouc.TIMEOUT_S
CACHE_TTL_S = 3600
# A lookup read without its tags page is kept only briefly, so the full list comes back soon.
PARTIAL_TTL_S = 60
USER_AGENT = "guaardvark-model-lookup"
MAX_QUERY_LEN = 100

# fit_for's answer, in the words the dialog shows.
FIT_WORDS = {"gpu": "fits", "split": "tight", "cpu": "tight", "too_big": "too_big"}

_cache: Dict[Tuple, Tuple[float, float, Any]] = {}
_cache_lock = threading.Lock()


class LookupFailed(RuntimeError):
    """ollama.com did not answer in a way that can be read."""


class NotLookedUp(ValueError):
    """The name is not one Ollama pulls from its own library (hf.co/..., another host)."""


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _cached(key: Tuple) -> Any:
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < hit[1]:
            return hit[2]
        _cache.pop(key, None)
    return None


def _store(key: Tuple, value: Any, ttl: float = CACHE_TTL_S) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic(), ttl, value)


def _on_mac() -> bool:
    return sys.platform == "darwin"


def _get(url: str, params: Optional[Dict[str, str]] = None) -> requests.Response:
    try:
        return requests.get(url, params=params, headers={"User-Agent": USER_AGENT},
                            timeout=(TIMEOUT_S, TIMEOUT_S))
    except requests.exceptions.Timeout as exc:
        raise LookupFailed(f"ollama.com did not answer within {TIMEOUT_S} seconds.") from exc
    except requests.exceptions.ConnectionError as exc:
        blocked = na.blocked_from(exc)
        if blocked is not None:
            raise blocked from exc
        raise LookupFailed("Could not connect to ollama.com.") from exc
    except requests.exceptions.RequestException as exc:
        logger.info("ollama.com request failed: %s", exc.__class__.__name__)
        raise LookupFailed("ollama.com could not be read.") from exc


# --- HTML reading ------------------------------------------------------------

def _text(fragment: str) -> str:
    """Visible text of an HTML fragment, whitespace collapsed."""
    plain = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", _html.unescape(plain)).strip()


def _meta_description(page: str) -> Optional[str]:
    for pattern in (r'<meta\s+name="description"\s+content="([^"]*)"',
                    r'<meta\s+property="og:description"\s+content="([^"]*)"'):
        found = re.search(pattern, page or "", re.I)
        if found and found.group(1).strip():
            return _html.unescape(found.group(1)).strip()
    return None


def _capabilities(fragment: str) -> List[str]:
    """The indigo chips ollama.com shows for capabilities (vision, tools, thinking...)."""
    found = re.findall(r'<span[^>]*class="[^"]*\bbg-indigo-50\b[^"]*"[^>]*>([^<]{1,40})</span>', fragment or "")
    seen: List[str] = []
    for chip in (_text(c).lower() for c in found):
        if chip and chip not in seen:
            seen.append(chip)
    return seen


def _sizes(fragment: str) -> List[str]:
    """The blue size chips (8b, 27b...)."""
    found = re.findall(r'<span[^>]*class="[^"]*\btext-blue-600\b[^"]*"[^>]*>([^<]{1,20})</span>', fragment or "")
    return [_text(s) for s in found if _text(s)]


def _int(text: Optional[str]) -> Optional[int]:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([KMGT]?B)\b", re.I)
_UNITS = {"B": 1, "KB": 10 ** 3, "MB": 10 ** 6, "GB": 10 ** 9, "TB": 10 ** 12}
_PARAMS_RE = re.compile(r"(?:^|[-_])(\d+(?:\.\d+)?)b(?=$|[-_])", re.I)
_QUANT_RE = re.compile(r"(?:^|[-_])((?:i?q\d[a-z0-9_]*)|bf16|fp16|f16|fp8|nvfp4|mxfp4|mxfp8)$", re.I)


def _size_bytes(segment: str) -> Optional[int]:
    """'6.6GB - 7.6GB' -> 6.6e9: the first figure is the download."""
    found = _SIZE_RE.match(segment.strip())
    if not found:
        return None
    return int(float(found.group(1)) * _UNITS[found.group(2).upper()])


def _row_fields(text: str) -> Dict[str, Any]:
    """Fields of one tag row's text after its name, e.g.
    'MLX fdf5fd4cd409 • 6.6GB - 7.6GB • 256K context window • Text, Image input • 2 months ago'.
    The model page writes '·' where the tags page writes '•'."""
    parts = [p.strip() for p in re.split(r"[•·]", text) if p.strip()]
    if not parts:
        return {}
    fields: Dict[str, Any] = {}
    head = parts[0]
    digest = re.search(r"\b([0-9a-f]{12})\b", head)
    if digest:
        fields["digest"] = digest.group(1)
        badge_text, rest = head[:digest.start()], parts[1:]
    else:
        # The model page has no digest: badges run straight into the size.
        size_at = re.search(r"\d+(?:\.\d+)?\s*[KMGT]?B\b", head)
        badge_text = head[:size_at.start()] if size_at else ""
        rest = ([head[size_at.start():]] if size_at else [head]) + parts[1:]
    fields["badges"] = sorted({w.lower() for w in badge_text.split()})
    for part in rest:
        if "size_bytes" not in fields and _SIZE_RE.match(part):
            fields["size_bytes"] = _size_bytes(part)
        elif "context" not in fields and re.search(r"\bcontext\b", part, re.I):
            fields["context"] = part.split()[0]
        elif "inputs" not in fields and re.fullmatch(r"(?:(?:Text|Image|Audio|Video)(?:,\s*)?)+(?:\s+input)?", part, re.I):
            fields["inputs"] = [w.strip().lower() for w in re.sub(r"\s+input$", "", part, flags=re.I).split(",") if w.strip()]
        elif "updated" not in fields:
            ago = re.match(r"^(.+?\bago)\b", part)
            if ago:
                fields["updated"] = ago.group(1)
    return fields


def _tag_rows(page: str, path: str) -> Dict[str, Dict[str, Any]]:
    """{tag: fields} from every link to ``/<path>:<tag>`` that carries a row's text."""
    rows: Dict[str, Dict[str, Any]] = {}
    pattern = re.compile(r'<a\s+href="/' + re.escape(path) + r':([A-Za-z0-9_][A-Za-z0-9._-]{0,127})"[^>]*>(.*?)</a>',
                         re.S | re.I)
    for found in pattern.finditer(page or ""):
        tag = found.group(1)
        text = _text(found.group(2))
        for prefix in (f"{path}:{tag}", f"{path.rsplit('/', 1)[-1]}:{tag}"):
            if text.lower().startswith(prefix.lower()):
                text = text[len(prefix):].strip()
                break
        if not re.search(r"[•·]", text) and tag in rows:
            continue
        try:
            fields = _row_fields(text)
        except Exception as exc:  # noqa: BLE001 - one odd row is skipped, not fatal
            logger.debug("Unreadable tag row %s: %s", tag, exc)
            fields = {}
        if len(fields) > len(rows.get(tag, {})):
            rows[tag] = fields
        else:
            rows.setdefault(tag, fields)
    return rows


def parse_search(page: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Results of ollama.com/search: one link per model with an h2 title."""
    results: List[Dict[str, Any]] = []
    seen = set()
    for found in re.finditer(r'<a\s+href="/([^"?#]+)"[^>]*>(.*?)</a>', page or "", re.S | re.I):
        body = found.group(2)
        if "<h2" not in body:
            continue
        href = found.group(1)
        name = href[len("library/"):] if href.startswith("library/") else href
        if not omc.OLLAMA_NAME.match(name) or ":" in name or name in seen:
            continue
        seen.add(name)
        try:
            description = re.search(r"<p[^>]*>(.*?)</p>", body, re.S)
            pulls = re.search(r'title="([\d,]+)\s+downloads?"', body, re.I)
            tags_count = re.search(r"(\d[\d,]*)\s+tags?\b", _text(body), re.I)
            updated = re.search(r'title="Updated\s+([^"]+)"', body, re.I)
            results.append({
                "name": name,
                "description": _text(description.group(1)) if description else None,
                "capabilities": _capabilities(body),
                "sizes": _sizes(body),
                "pulls": _int(pulls.group(1)) if pulls else None,
                "tags_count": _int(tags_count.group(1)) if tags_count else None,
                "updated": updated.group(1).strip() if updated else None,
            })
        except Exception as exc:  # noqa: BLE001 - the name alone is still a result
            logger.debug("Unreadable search result %s: %s", name, exc)
            results.append({"name": name, "description": None, "capabilities": [], "sizes": [],
                             "pulls": None, "tags_count": None, "updated": None})
        if len(results) >= limit:
            break
    return results


# --- search ------------------------------------------------------------------

def search_models(q: str, limit: int = 20) -> List[Dict[str, Any]]:
    """[{name, description, pulls, tags_count, capabilities, sizes, updated}] from
    ollama.com/search. Raises ValueError for an empty or overlong query,
    NetworkAccessBlocked before anything is sent, LookupFailed when the site
    does not answer."""
    query = re.sub(r"\s+", " ", q or "").strip()
    if not query or len(query) > MAX_QUERY_LEN or "\x00" in query:
        raise ValueError("Enter a few words or a model name to search for.")
    na.require(SITE, PURPOSE)
    limit = max(1, min(int(limit or 20), 50))
    key = ("search", query.lower(), limit)
    hit = _cached(key)
    if hit is not None:
        return hit
    resp = _get(f"{SITE}/search", params={"q": query})
    if resp.status_code >= 400:
        raise LookupFailed(f"ollama.com answered {resp.status_code}.")
    results = parse_search(resp.text, limit)
    _store(key, results)
    return results


# --- lookup ------------------------------------------------------------------

def _split_ref(ref: str) -> Tuple[str, Optional[str]]:
    """(normalized name, tag the person typed or None).

    Raises ModelRefError for text that is not a name, NotLookedUp for a
    name Ollama does not pull from its own library."""
    name = omc.normalize_model_ref(ref)
    if omc.pull_registry(name) != ouc.REGISTRY_HOST:
        raise NotLookedUp("Hugging Face names are not looked up first; Ollama says at Install if one does not exist.")
    named = omc.OLLAMA_NAME.match(name)
    if not named:
        raise omc.ModelRefError("That is not a model name Ollama accepts.")
    tag = named.group("tag")
    # normalize_model_ref adds :latest to a bare name; only a typed tag counts.
    typed = tag if tag != "latest" or re.search(r":latest\b", ref or "", re.I) else None
    return name, typed


def _fetch_site(path: str) -> Dict[str, Any]:
    """{found, description, capabilities, page_tags, tags} for one model, from its
    page and its tags page. ``found`` is False when the model page is a 404."""
    page = _get(f"{SITE}/{path}")
    if page.status_code == 404:
        return {"found": False, "description": None, "capabilities": [], "page_tags": [], "tags": {},
                "complete": True}
    if page.status_code >= 400:
        raise LookupFailed(f"ollama.com answered {page.status_code}.")
    library_rows = _tag_rows(page.text, path)
    tags: Dict[str, Dict[str, Any]] = {}
    try:
        tags_page = _get(f"{SITE}/{path}/tags")
        if tags_page.status_code < 400:
            tags = _tag_rows(tags_page.text, path)
    except LookupFailed as exc:
        logger.info("Tags page of %s unreadable, using the model page: %s", path, exc)
    return {
        "found": True,
        "description": _meta_description(page.text),
        "capabilities": _capabilities(page.text),
        # The sizes the model page lists first, without the per-quant variants.
        "page_tags": list(library_rows),
        "tags": tags or library_rows,
        # False when the tags page failed and only the model page's rows are here.
        "complete": bool(tags),
    }


def _params_b(tag: str, digest: Optional[str], rows: Dict[str, Dict[str, Any]]) -> Optional[float]:
    found = _PARAMS_RE.search(tag)
    if found:
        return float(found.group(1))
    # "latest" is another name for one of the sized tags: same digest.
    for other, fields in rows.items():
        if other != tag and digest and fields.get("digest") == digest:
            sibling = _PARAMS_RE.search(other)
            if sibling:
                return float(sibling.group(1))
    return None


def _apple_only(tag: str, fields: Dict[str, Any]) -> bool:
    return "mlx" in tag.lower() or "mlx" in (fields.get("badges") or [])


def _cloud(tag: str, fields: Dict[str, Any]) -> bool:
    """Ollama Cloud tags run on ollama.com's servers, not this machine."""
    return "cloud" in tag.lower() or "cloud" in (fields.get("badges") or [])


def _tag_entry(model_name: str, tag: str, fields: Dict[str, Any], rows: Dict[str, Dict[str, Any]],
               machine: Dict[str, Any], main: bool) -> Dict[str, Any]:
    size = fields.get("size_bytes")
    quant = _QUANT_RE.search(tag)
    entry = {
        "tag": tag,
        "name": f"{model_name}:{tag}",
        "size_bytes": size,
        "size_gb": round(size / 1e9, 1) if size else None,
        "need_gb": None,
        "fit": None,
        "quant": quant.group(1) if quant else None,
        "context": fields.get("context"),
        "inputs": fields.get("inputs") or [],
        "updated": fields.get("updated"),
        "digest": fields.get("digest"),
        "latest": tag == "latest" or "latest" in (fields.get("badges") or []),
        "main": main,
    }
    if _cloud(tag, fields) or (_apple_only(tag, fields) and not _on_mac()):
        entry["fit"] = "not_here"
        entry["not_here"] = "cloud" if _cloud(tag, fields) else "mac_only"
        return entry
    if size:
        try:
            need = omc.memory_need_mb(int(size), _params_b(tag, fields.get("digest"), rows), model_name)
            entry["need_gb"] = round(need * omc.MIB / 1e9, 1)
            entry["fit"] = omc.fit_for(need, machine)["fit"]
        except Exception as exc:  # noqa: BLE001 - no fit is shown rather than a wrong one
            logger.debug("No fit for %s:%s: %s", model_name, tag, exc)
    return entry


def _fits_word(entry: Dict[str, Any]) -> Optional[str]:
    if entry["fit"] == "not_here":
        return "not_here"
    return FIT_WORDS.get(entry["fit"])


def _suggest(tags: List[Dict[str, Any]]) -> Optional[str]:
    """The largest tag that fits; else the largest that runs partly from RAM.
    Among the sizes the model page lists when there are any, so a bf16 or
    q8 variant is not picked over the size people use."""
    main = [t for t in tags if t["main"]] or tags
    for word in ("fits", "tight"):
        candidates = [t for t in main if _fits_word(t) == word and t["size_bytes"]]
        if candidates:
            # Same size: the named size (9b) over its alias (latest).
            best = max(candidates, key=lambda t: (t["size_bytes"], t["tag"] != "latest"))
            return best["tag"]
    return None


def _confirm(model_name: str, tag: str) -> Tuple[Optional[bool], Optional[int]]:
    """(exists, exact size) of the manifest Install would pull; (None, None)
    when the registry could not be read."""
    url = ouc.manifest_url(f"{model_name}:{tag}")
    if url is None:
        return None, None
    try:
        manifest = ouc.fetch_manifest(url)
    except LookupError:
        return False, None
    except Exception as exc:  # noqa: BLE001 - the listing still stands without it
        blocked = na.blocked_from(exc)
        if blocked is not None:
            raise blocked from exc
        logger.info("Manifest of %s:%s unreadable: %s", model_name, tag, exc)
        return None, None
    return True, manifest["size_bytes"]


def lookup_model(ref: str) -> Dict[str, Any]:
    """What ollama.com has for a typed name or link.

    {name, ref, exists, requested_tag, description, capabilities, license, url,
    tags: [{tag, name, size_bytes, size_gb, need_gb, fit, quant, context, inputs,
    updated, latest, main}], fits: {tag: fits|tight|too_big|not_here},
    suggested_tag, install_tag, install_tag_exists, machine}.

    Not found means the model page is a 404 and, when a tag was typed, the
    registry has no manifest for it either. Raises ModelRefError (before any
    request) for text that is not a name, NotLookedUp for hf.co names,
    NetworkAccessBlocked before anything is sent, LookupFailed when
    ollama.com does not answer.
    """
    name, typed_tag = _split_ref(ref)
    na.require(SITE, PURPOSE)
    na.require(ouc.REGISTRY_HOST, PURPOSE)
    # normalize_model_ref already lower-cased the name and dropped "library/".
    # ollama.com redirects a lower-cased user path to the model's real case
    # (/zoecohn4/ouro -> /zoecohn4/Ouro), so _get must keep following redirects.
    model_name = name.rsplit(":", 1)[0]
    path = model_name if "/" in model_name else f"library/{model_name}"

    key = ("site", path)
    site = _cached(key)
    if site is None:
        site = _fetch_site(path)
        _store(key, site, CACHE_TTL_S if site.get("complete", True) else PARTIAL_TTL_S)

    machine = omc.machine_info()
    page_tags = set(site["page_tags"])
    tag_rows: Dict[str, Dict[str, Any]] = dict(site["tags"])

    install_tag = typed_tag
    tags = [_tag_entry(model_name, tag, fields, tag_rows, machine, tag in page_tags)
            for tag, fields in tag_rows.items()]
    suggested = _suggest(tags)
    if install_tag is None:
        install_tag = suggested
    # No tag rows could be read at all: ask the registry for latest, so Install
    # is still offered for a model that exists.
    guessed_latest = False
    if install_tag is None and site["found"] and not tag_rows:
        install_tag = "latest"
        guessed_latest = True

    install_exists: Optional[bool] = None
    if install_tag and (site["found"] or typed_tag):
        mkey = ("manifest", model_name, install_tag)
        confirmed = _cached(mkey)
        if confirmed is None:
            confirmed = _confirm(model_name, install_tag)
            if confirmed[0] is not None:
                _store(mkey, confirmed)
        install_exists, exact = confirmed
        if install_exists:
            fields = dict(tag_rows.get(install_tag) or {})
            if exact:
                fields["size_bytes"] = exact
            tag_rows[install_tag] = fields
            entry = _tag_entry(model_name, install_tag, fields, tag_rows, machine, install_tag in page_tags)
            tags = [t for t in tags if t["tag"] != install_tag] + [entry]

    exists = bool(site["found"] or install_exists)
    if not exists:
        tags = []
    elif suggested is None and (typed_tag or guessed_latest) and install_exists:
        suggested = _suggest(tags)
    tags.sort(key=lambda t: (not t["main"], t["size_bytes"] or 0, t["tag"]))

    try:
        entry = omc.catalog_entry(f"{model_name}:{install_tag or 'latest'}") or {}
    except Exception:  # noqa: BLE001 - the license is optional
        entry = {}
    return {
        "name": model_name,
        "ref": name,
        "exists": exists,
        "requested_tag": typed_tag,
        "description": site["description"],
        "capabilities": site["capabilities"],
        # Only the curated catalog knows a license; the site's pages do not say it.
        "license": entry.get("license"),
        "url": f"{SITE}/{path}",
        "tags": tags,
        "fits": {t["tag"]: _fits_word(t) for t in tags if _fits_word(t)},
        "suggested_tag": suggested if exists else None,
        "install_tag": install_tag if exists else None,
        "install_tag_exists": install_exists,
        "machine": {k: machine.get(k) for k in ("total_vram_mb", "total_ram_gb", "wsl")},
    }
