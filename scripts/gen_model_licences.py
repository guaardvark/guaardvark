#!/usr/bin/env python3
"""Write docs/MODEL_LICENCES.md from the license records in the model tables.

The page lists every model Guaardvark can install with its license and whether
that license allows commercial use. The rows are the records the
Commercial-safe models gates read (backend/services/model_license.py and each
table in its LICENSE_SOURCES), so the page says what the software enforces.

    python3 scripts/gen_model_licences.py            # rewrite docs/MODEL_LICENCES.md
    python3 scripts/gen_model_licences.py --check    # exit 1 when the page is stale
    python3 scripts/gen_model_licences.py --html-body FILE
                                                     # the same rows as an HTML fragment

Only what ships in the repository is listed: models a person added from
Hugging Face and models the local Ollama happens to hold are left out, so the
output is the same on every machine. Nothing here reads the network or starts
a service; the plugin manager is replaced with a stub before any table is
imported, and the upscaling plugin's table is read from its source.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import html
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "MODEL_LICENCES.md"
UPSCALER_TABLE = ROOT / "plugins" / "upscaling" / "service" / "model_manager.py"
PLUGIN_MANAGER = "backend.plugins.plugin_manager"

AREAS = (
    ("video", "Video"),
    ("image", "Image"),
    ("audio", "Audio and voice"),
    ("upscaling", "Upscaling"),
    ("chat", "Chat models"),
    ("training", "Training"),
    ("other", "Other"),
)

# Video registry ``type`` -> area, for an entry that generates something by
# itself. Encoders, VAEs, LoRAs and the like have no area of their own: they go
# where the first model that loads them goes.
VIDEO_REGISTRY_AREAS = {
    "wan": "video", "cogvideox": "video", "ltx": "video", "hunyuan": "video",
    "pan2": "video", "minimax": "video",
    "flux": "image", "flux-edit": "image", "flux3": "image", "qwen-image": "image",
    "qwen-edit": "image", "moss-image": "image", "moss-edit": "image", "pulid": "image",
    "editing": "image", "minimax-image": "image",
    "audio": "audio",
    "upscaler": "upscaling", "facerestore": "upscaling",
}

COMMERCIAL_LABEL = {
    "yes": "Yes",
    "conditional": "Yes, with conditions",
    "no": "No",
    "unknown": "Not confirmed",
}
MEANING = {
    "yes": "Paid and client work is allowed; the license's notice and credit terms still apply.",
    "conditional": "Paid and client work is allowed only while you meet the condition shown.",
    "no": "Not for paid or client work under this license.",
    "unknown": "The terms were not confirmed for commercial use; read the license before any paid work.",
}

INTRO = """\
Guaardvark's own code is MIT-licensed. The models it installs are not part of
that: each one comes under its publisher's license, and some of those rule out
paid work. This page lists the {models} models and model files Guaardvark can
install, the license each one is under ({licences} licenses in all) and whether
that license allows commercial use.

The rows are generated from the license records in the code, the same records
the **Commercial-safe models** switch in Settings reads. With the switch on,
Guaardvark installs and runs the "Yes" rows, refuses the "No" rows, and asks
you to confirm the others one license at a time. The switch is off by default,
and then nothing is refused.

This page is information, not legal advice; the linked license text is the authority.

A model you add yourself from Hugging Face is not listed here. Guaardvark reads
the license tag on its model card, and treats a missing or custom tag as "Not
confirmed".
"""


class _PluginManagerStub(types.ModuleType):
    """Stands in for the plugin manager, which would start looking for services."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


def _prepare_imports() -> None:
    os.environ.setdefault("GUAARDVARK_COMFYUI_URL", "http://localhost:8188")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    # A process that already runs the real manager (the app, a test run) keeps it.
    sys.modules.setdefault(PLUGIN_MANAGER, _PluginManagerStub(PLUGIN_MANAGER))


def _row(area: str, name, record: dict) -> dict:
    return {"area": area, "name": str(name), "record": record, "licence": record["name"]}


def _video_registry_rows(ml) -> list:
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    shipped = {mid: e for mid, e in VIDEO_MODEL_REGISTRY.items() if not e.get("user")}
    area_of = {mid: VIDEO_REGISTRY_AREAS[e.get("type")] for mid, e in shipped.items()
               if e.get("type") in VIDEO_REGISTRY_AREAS and e.get("type") != "upscaler"}
    used_by: dict = {}
    for mid, entry in shipped.items():
        if mid not in area_of:
            continue
        for part in entry.get("requires") or []:
            used_by.setdefault(part, area_of[mid])
    for mid, entry in shipped.items():
        for target in entry.get("applies_to") or []:
            if target in area_of:
                used_by.setdefault(mid, area_of[target])
    rows = []
    for mid, entry in shipped.items():
        area = area_of.get(mid) or used_by.get(mid) \
            or VIDEO_REGISTRY_AREAS.get(entry.get("type")) or "other"
        rows.append(_row(area, entry.get("name") or mid, ml.entry_license(entry)))
    return rows


def _image_rows(ml) -> list:
    from backend.services.offline_image_generator import OfflineImageGenerator

    # The catalog and its license records are set at the top of __init__; the
    # rest probes the GPU and needs torch, which a docs check may not have.
    generator = OfflineImageGenerator.__new__(OfflineImageGenerator)
    try:
        generator.__init__()
    except Exception:
        if not hasattr(generator, "model_meta"):
            raise
    added = set(getattr(generator, "user_entries", None) or {})
    rows = []
    for key in generator.available_models:
        if key in added or "license" not in (generator.model_meta.get(key) or {}):
            # Added by a person, or a ComfyUI row whose weights are a video-registry entry.
            continue
        entry = generator.license_entry(key)
        rows.append(_row("image", entry["name"], ml.entry_license(entry)))
    return rows


def _lora_base_rows(ml) -> list:
    from backend.services.media_model_registry import MEDIA_MODEL_REGISTRY

    rows = []
    for profile in MEDIA_MODEL_REGISTRY.values():
        if "lora_train" not in (profile.get("roles") or []):
            continue
        rows.append(_row("training", f"{profile['name']} (LoRA training base)", ml.entry_license(profile)))
        adapter = profile.get("train_adapter")
        if adapter:
            rows.append(_row("training", f"{profile['name']}: {adapter.get('name')}", ml.entry_license(adapter)))
    return rows


def _pairs_rows(ml, module_name: str, area: str) -> list:
    import importlib

    module = importlib.import_module(module_name)
    return [_row(area, name, ml.entry_license(entry)) for entry, name in module.license_entries()]


def _chat_rows(ml) -> list:
    from backend.services import ollama_model_catalog as catalog

    # The tracked catalog only; license_entries() would add whatever the local Ollama holds.
    return [_row("chat", m["name"], ml.entry_license(catalog.license_entry(m["name"])))
            for m in catalog.load_catalog()["models"]]


def _reranker_rows(ml) -> list:
    from backend.utils import reranker

    return [_row("other", f"{name} (search reranker)", ml.license_record(licence))
            for name, licence in reranker.MODEL_LICENSES.items()]


def _pdf_rows(ml) -> list:
    from backend.utils import docling_loader

    return [_row("other", f"{name} (PDF reading)", ml.entry_license(entry))
            for entry, name in docling_loader.license_entries()]


def _upscaler_rows(ml) -> list:
    """The upscaling plugin's table, read from its source: the plugin is its
    own process with its own dependencies and is not importable here."""
    tree = ast.parse(UPSCALER_TABLE.read_text(encoding="utf-8"))
    known: dict = {}
    tables: dict = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id in ("MODEL_REGISTRY", "FACE_ENHANCE_FILES"):
                tables[target.id] = value
                continue
            try:
                known[target.id] = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                pass

    def field(element: ast.Dict, key: str):
        for k, v in zip(element.keys, element.values):
            if isinstance(k, ast.Constant) and k.value == key:
                return known[v.id] if isinstance(v, ast.Name) else ast.literal_eval(v)
        return None

    for name in ("MODEL_REGISTRY", "FACE_ENHANCE_FILES"):
        if not isinstance(tables.get(name), ast.List):
            raise SystemExit(f"{UPSCALER_TABLE.relative_to(ROOT)}: {name} is no longer a list literal")
    rows = []
    for element in tables["MODEL_REGISTRY"].elts:
        rows.append(_row("upscaling", field(element, "name"), ml.license_record(field(element, "license"))))
    label = known.get("FACE_ENHANCE_MODEL") or "GFPGAN"
    for element in tables["FACE_ENHANCE_FILES"].elts:
        rows.append(_row("upscaling", f"Face Enhancement ({label}): {field(element, 'file')}",
                         ml.license_record(field(element, "license"))))
    return rows


def collect() -> list:
    """Every row of the page, in page order."""
    _prepare_imports()
    stubbed = isinstance(sys.modules[PLUGIN_MANAGER], _PluginManagerStub)
    from backend.services import model_license as ml

    rows = (
        _video_registry_rows(ml)
        + _image_rows(ml)
        + _pairs_rows(ml, "backend.services.identity_encoder", "image")
        + _pairs_rows(ml, "backend.services.face_restoration_service", "image")
        + _pairs_rows(ml, "backend.services.audio_foundry_models", "audio")
        + _pairs_rows(ml, "backend.api.voice_api", "audio")
        + _upscaler_rows(ml)
        + _chat_rows(ml)
        + _lora_base_rows(ml)
        + _pairs_rows(ml, "backend.services.training_base_models", "training")
        + _reranker_rows(ml)
        + _pdf_rows(ml)
    )
    covered = {
        "backend.services.video_model_registry", "backend.services.offline_image_generator",
        "backend.services.media_model_registry", "backend.services.audio_foundry_models",
        "backend.api.voice_api", "backend.services.upscaling_license",
        "backend.services.training_base_models", "backend.services.ollama_model_catalog",
        "backend.services.identity_encoder", "backend.services.face_restoration_service",
        "backend.utils.reranker", "backend.utils.docling_loader",
    }
    missing = [m for m in ml.LICENSE_SOURCES if m not in covered]
    if missing:
        raise SystemExit("model_license.LICENSE_SOURCES names a table this page does not read: "
                         + ", ".join(missing) + ". Add it to collect() in scripts/gen_model_licences.py.")
    if stubbed and not isinstance(sys.modules.get(PLUGIN_MANAGER), _PluginManagerStub):
        raise SystemExit("the real plugin manager was imported while reading the model tables")
    seen = set()
    unique = []
    for row in rows:
        # "Apache-2.0" and "Apache License 2.0" are one license when counted.
        row["licence"] = ml.license_record(row["record"]["name"])["name"]
        key = (row["area"], row["name"], row["record"]["name"])
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def counts(rows: list) -> dict:
    by_kind = {kind: 0 for kind in COMMERCIAL_LABEL}
    for row in rows:
        by_kind[row["record"]["commercial"]] += 1
    return {
        "models": len(rows),
        "licences": len({row["licence"] for row in rows}),
        "by_kind": by_kind,
        "by_area": {key: sum(1 for r in rows if r["area"] == key) for key, _ in AREAS},
    }


def _commercial_text(record: dict) -> str:
    label = COMMERCIAL_LABEL[record["commercial"]]
    condition = (record.get("condition") or "").strip().rstrip(".")
    if not condition:
        return label
    return f"{label}: {condition}." if record["commercial"] == "conditional" else f"{label}. {condition[0].upper()}{condition[1:]}."


def _md(text: str) -> str:
    out = str(text).replace("\\", "\\\\")
    for ch in "|[]*_`<>":
        out = out.replace(ch, "\\" + ch)
    return out


def _summary(c: dict) -> str:
    k = c["by_kind"]
    return (f"Of the {c['models']} rows, {k['yes']} allow commercial use, {k['conditional']} allow it "
            f"with conditions, {k['no']} do not, and {k['unknown']} are not confirmed.")


def render_markdown(rows: list) -> str:
    c = counts(rows)
    out = [
        "<!-- Generated by scripts/gen_model_licences.py from the model tables. Do not edit by hand; "
        "CI fails when this file and the tables disagree. -->",
        "",
        "# Model licenses",
        "",
        INTRO.format(models=c["models"], licences=c["licences"]).rstrip(),
        "",
        _summary(c),
        "",
    ]
    for key, title in AREAS:
        area_rows = [r for r in rows if r["area"] == key]
        if not area_rows:
            continue
        out += [f"## {title}", "", "| Model | License | Commercial use | What that means |", "|---|---|---|---|"]
        for row in area_rows:
            record = row["record"]
            licence = _md(record["name"])
            if record.get("url"):
                licence = f"[{licence}]({record['url']})"
            out.append(f"| {_md(row['name'])} | {licence} | {_md(_commercial_text(record))} "
                       f"| {MEANING[record['commercial']]} |")
        out.append("")
    return "\n".join(out)


def render_html_body(rows: list) -> str:
    """The tables as an HTML fragment (one <section> per area) for a website
    page. The site supplies the page around it and its own stylesheet."""
    esc = html.escape
    c = counts(rows)
    out = [f'<p class="model-licences__summary">{esc(_summary(c))}</p>']
    for key, title in AREAS:
        area_rows = [r for r in rows if r["area"] == key]
        if not area_rows:
            continue
        out.append(f'<section class="model-licences__area" id="{key}">')
        out.append(f"  <h2>{esc(title)}</h2>")
        out.append('  <table class="comparison-table model-licences__table">')
        out.append("    <thead><tr><th>Model</th><th>License</th><th>Commercial use</th>"
                   "<th>What that means</th></tr></thead>")
        out.append("    <tbody>")
        for row in area_rows:
            record = row["record"]
            licence = esc(record["name"])
            if record.get("url"):
                licence = f'<a href="{esc(record["url"], quote=True)}" rel="noopener">{licence}</a>'
            out.append(f'      <tr data-commercial="{record["commercial"]}"><td>{esc(row["name"])}</td>'
                       f"<td>{licence}</td><td>{esc(_commercial_text(record))}</td>"
                       f"<td>{esc(MEANING[record['commercial']])}</td></tr>")
        out += ["    </tbody>", "  </table>", "</section>"]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true",
                        help="exit 1 when docs/MODEL_LICENCES.md differs from what the tables say")
    parser.add_argument("--html-body", metavar="FILE", help="also write the tables as an HTML fragment")
    parser.add_argument("--counts", action="store_true", help="print the row counts")
    args = parser.parse_args(argv)

    rows = collect()
    page = render_markdown(rows)
    if args.counts:
        c = counts(rows)
        print(f"{c['models']} rows, {c['licences']} licenses; {c['by_kind']}; {c['by_area']}")
    if args.html_body:
        Path(args.html_body).write_text(render_html_body(rows), encoding="utf-8")
        print(f"wrote {args.html_body}")
    if args.check:
        current = PAGE.read_text(encoding="utf-8") if PAGE.exists() else ""
        if current == page:
            print(f"{PAGE.relative_to(ROOT)} matches the model tables")
            return 0
        diff = difflib.unified_diff(current.splitlines(), page.splitlines(),
                                    "docs/MODEL_LICENCES.md (committed)", "docs/MODEL_LICENCES.md (tables)",
                                    lineterm="", n=1)
        print("\n".join(list(diff)[:60]))
        print(f"\n{PAGE.relative_to(ROOT)} is out of date with the model tables. "
              "Run: python3 scripts/gen_model_licences.py")
        return 1
    PAGE.write_text(page, encoding="utf-8")
    print(f"wrote {PAGE.relative_to(ROOT)} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
