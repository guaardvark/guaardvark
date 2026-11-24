"""Every manifest that publishes the version carries the one in VERSION.

Grok's marketplace entry is left out: it names the plugin commit it pins, which
moves when the plugin repository is synced (CONTRIBUTING.md, Releasing).
"""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _json(rel):
    return json.loads((REPO / rel).read_text(encoding="utf-8"))


def test_release_manifests_match_version():
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    server = _json("server.json")
    found = {
        "server.json": server["version"],
        "server.json packages": [p["version"] for p in server["packages"]],
        ".claude-plugin/plugin.json": _json(".claude-plugin/plugin.json")["version"],
        ".claude-plugin/marketplace.json": _json(".claude-plugin/marketplace.json")["metadata"]["version"],
        ".agents/plugins/guaardvark/plugin.json": _json(".agents/plugins/guaardvark/plugin.json")["version"],
    }
    expected = {key: [version] * len(value) if isinstance(value, list) else version for key, value in found.items()}
    assert found == expected


def test_the_grok_pin_names_a_version_and_a_full_commit():
    (entry,) = _json(".grok-plugin/marketplace.json")["plugins"]
    assert entry["version"].count(".") == 2
    assert len(entry["source"]["sha"]) == 40
