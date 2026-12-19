#!/usr/bin/env python3
"""Refresh the chat-model catalog that Manage Chat Models offers.

Maintainer tool, run before a release; the product never runs it and never
fetches a model list at runtime. It reads ``backend/services/ollama_catalog.json``,
keeps the curated fields of each entry (name, group, good_at, license_override),
and rewrites the fields that come from the registry:

* registry.ollama.ai manifest: ``digest`` (sha256 of the manifest, the value a
  local ``/api/tags`` reports once the model is pulled), ``size_bytes`` (layers
  plus config, the size ``/api/tags`` reports), ``runner`` and ``format``;
* the manifest's config blob: ``family``, ``parameter_size``, ``params_b``,
  ``quantization`` and ``requires_ollama`` (the oldest Ollama that loads it);
* the license blob: ``license`` (``license_override`` wins when set);
* the model's ollama.com tags page: ``context_length``, ``inputs`` and the
  family's ``capabilities``.

Adding a pick: add ``{"name": "family:tag", "group": "chat", "good_at": "..."}``
to ``models`` and run this script. Standard library only.

    python3 scripts/refresh_ollama_catalog.py            # rewrite the catalog
    python3 scripts/refresh_ollama_catalog.py --check    # exit 1 if it is stale
    python3 scripts/refresh_ollama_catalog.py --check --stamp  # date a clean check
    python3 scripts/refresh_ollama_catalog.py --only qwen3.5:4b
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CATALOG = REPO / "backend" / "services" / "ollama_catalog.json"

REGISTRY = "https://registry.ollama.ai/v2"
SITE = "https://ollama.com"
MANIFEST_ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"
USER_AGENT = "guaardvark-catalog-refresh"

# Same shape the backend accepts (ollama_model_catalog.OLLAMA_NAME): an optional
# namespace, a model and a tag, all from Ollama's own name alphabet.
NAME_RE = re.compile(
    r"^(?:(?P<ns>[a-z0-9][a-z0-9._-]{0,79})/)?(?P<model>[a-z0-9][a-z0-9._-]{0,79})"
    r":(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127})$"
)

GROUPS = ("chat", "vision", "coding", "embedding")

# First matching pattern in the license text names it.
LICENSE_PATTERNS = (
    (r"Apache License\s*,?\s*Version 2\.0", "Apache-2.0"),
    (r"\bMIT License\b|Permission is hereby granted, free of charge|^\s*MIT\b", "MIT"),
    (r"OpenMDW License Agreement, version 1\.1", "OpenMDW-1.1"),
    (r"Gemma Terms of Use", "Gemma Terms"),
    (r"LLAMA \d(?:\.\d)? COMMUNITY LICENSE", "Llama Community"),
    (r"Creative Commons Attribution[- ]NonCommercial", "CC BY-NC"),
    (r"NVIDIA Open Model License", "NVIDIA Open Model"),
    (r"LFM Open License", "LFM Open License"),
    (r"OpenRAIL", "OpenRAIL"),
)


def _get(url: str, accept: str | None = None, timeout: float = 30.0, limit: int | None = None) -> bytes:
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(limit) if limit else resp.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def params_in_billions(model_type: str) -> float | None:
    """'4.2B' -> 4.2, '891.14M' -> 0.89114, '' -> None."""
    m = re.match(r"^\s*([0-9.]+)\s*([KMBT])\s*$", model_type or "", re.I)
    if not m:
        return None
    scale = {"K": 1e-6, "M": 1e-3, "B": 1.0, "T": 1e3}[m.group(2).upper()]
    return round(float(m.group(1)) * scale, 4)


def license_name(text: str) -> str | None:
    for pattern, name in LICENSE_PATTERNS:
        if re.search(pattern, text or "", re.I):
            return name
    return None


def _context_tokens(label: str) -> int | None:
    """'256K' -> 262144, '1M' -> 1048576, '2K' -> 2048, '512' -> 512."""
    m = re.match(r"^\s*([0-9.]+)\s*([KM]?)\s*$", label or "", re.I)
    if not m:
        return None
    mult = {"": 1, "K": 1024, "M": 1024 * 1024}[m.group(2).upper()]
    return int(float(m.group(1)) * mult)


def read_tags_page(ns: str, model: str, timeout: float) -> dict:
    """{'capabilities': [...], 'tags': {tag: {'context_length', 'inputs'}}} from ollama.com."""
    path = f"/library/{model}" if ns == "library" else f"/{ns}/{model}"
    page = _get(f"{SITE}{path}/tags", timeout=timeout).decode("utf-8", "replace")
    caps = sorted(set(re.findall(r'bg-indigo-50[^>]*>\s*([a-z]+)\s*<', page)))
    tags = {}
    row = re.compile(
        r'<a href="' + re.escape(path) + r':([^"]+)" class="md:hidden[^>]*>.*?'
        r'<span class="font-mono">\s*[0-9a-f]+</span>\s*•\s*[^•]*?•\s*([0-9.]+[KM]?) context window\s*•\s*'
        r'<span class="hidden sm:inline">\s*([^•<]+?)\s*•',
        re.S,
    )
    for m in row.finditer(page):
        inputs = [w.strip().lower() for w in html.unescape(m.group(3)).replace(" input", "").split(",")]
        tags[m.group(1)] = {"context_length": _context_tokens(m.group(2)), "inputs": [i for i in inputs if i]}
    return {"capabilities": caps, "tags": tags}


def refresh_entry(entry: dict, timeout: float) -> dict:
    name = entry["name"]
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"{name!r} is not a namespace/model:tag name")
    if entry.get("group") not in GROUPS:
        raise ValueError(f"{name}: group must be one of {GROUPS}")
    ns, model, tag = m.group("ns") or "library", m.group("model"), m.group("tag")

    raw = _get(f"{REGISTRY}/{ns}/{model}/manifests/{tag}", accept=MANIFEST_ACCEPT, timeout=timeout)
    manifest = json.loads(raw)
    layers = manifest.get("layers") or []
    config_ref = manifest.get("config") or {}
    config = json.loads(_get(f"{REGISTRY}/{ns}/{model}/blobs/{config_ref['digest']}", timeout=timeout))

    license_text = ""
    for layer in layers:
        if layer.get("mediaType") == "application/vnd.ollama.image.license":
            license_text = _get(f"{REGISTRY}/{ns}/{model}/blobs/{layer['digest']}", timeout=timeout,
                                limit=65536).decode("utf-8", "replace")
            break

    page = read_tags_page(ns, model, timeout)
    tag_info = page["tags"].get(tag, {})

    out = {k: entry[k] for k in ("name", "group", "good_at", "license_override") if k in entry}
    out.update({
        "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "size_bytes": sum(int(layer.get("size") or 0) for layer in layers) + int(config_ref.get("size") or 0),
        "family": config.get("model_family") or "",
        "parameter_size": config.get("model_type") or "",
        "params_b": params_in_billions(config.get("model_type") or ""),
        "quantization": config.get("file_type") or "",
        "requires_ollama": config.get("requires") or None,
        "runner": manifest.get("runner") or None,
        "format": manifest.get("format") or config.get("model_format") or None,
        "has_projector": any(layer.get("mediaType") == "application/vnd.ollama.image.projector" for layer in layers),
        "context_length": tag_info.get("context_length"),
        "inputs": tag_info.get("inputs") or ["text"],
        "capabilities": page["capabilities"],
        "license": entry.get("license_override") or license_name(license_text) or ("see license" if license_text else None),
    })
    # Curated like license_override: whether the license allows commercial use,
    # read by a person from the license text (backend/services/model_license.py).
    if "license_terms" in entry:
        out["license_terms"] = entry["license_terms"]
    return out


def _stamp(path: Path, catalog: dict) -> None:
    """Date the catalog today after a check that found every entry current."""
    catalog["refreshed_at"] = _dt.date.today().isoformat()
    path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"refreshed_at set to {catalog['refreshed_at']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--catalog", type=Path, default=CATALOG)
    ap.add_argument("--check", action="store_true", help="report changes, write nothing but --stamp, exit 1 when stale")
    ap.add_argument("--only", action="append", default=[], help="refresh just this name (repeatable)")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--stamp", action="store_true",
                    help="when every entry was read and none changed, set refreshed_at to today (not with --only)")
    args = ap.parse_args(argv)

    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    models = catalog.get("models") or []
    seen = set()
    changed, failed = [], []
    for i, entry in enumerate(models):
        name = entry.get("name", "")
        if name in seen:
            print(f"duplicate entry {name}", file=sys.stderr)
            return 2
        seen.add(name)
        if args.only and name not in args.only:
            continue
        try:
            fresh = refresh_entry(entry, args.timeout)
        except Exception as exc:  # noqa: BLE001 - report every failure, keep the old entry
            failed.append(f"{name}: {exc}")
            print(f"FAIL {name}: {exc}", file=sys.stderr)
            continue
        if fresh != entry:
            changed.append(name)
            models[i] = fresh
        print(f"ok   {name:40s} {fresh['size_bytes'] / 1e9:6.2f} GB  {fresh['parameter_size']:>8s} "
              f"{fresh['quantization']:>8s}  ctx {fresh['context_length']}  {fresh['license']}")
        time.sleep(0.2)

    if args.check:
        print(f"{len(changed)} stale: {', '.join(changed) or '-'}")
        if args.stamp and not args.only and not changed and not failed:
            _stamp(args.catalog, catalog)
        return 1 if changed or failed else 0
    if changed:
        catalog["refreshed_at"] = _dt.date.today().isoformat()
        catalog["models"] = models
        args.catalog.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    elif args.stamp and not args.only and not failed:
        _stamp(args.catalog, catalog)
    print(f"{len(changed)} updated, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
