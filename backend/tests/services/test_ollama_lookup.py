"""Ollama model search and lookup, against pages recorded from ollama.com.

No test here reaches the network: requests.get is replaced by a fake site that
serves the pages in backend/tests/fixtures/ollama_lookup/, recorded from
ollama.com and registry.ollama.ai on 2026-12-19 (scripts, styles and inline
SVG icons cut out; the markup the parser reads is as served).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from backend.services import ollama_lookup as ol
from backend.services import ollama_model_catalog as omc
from backend.utils import network_access as na

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ollama_lookup"
SITE = "https://ollama.com"
REGISTRY = "https://registry.ollama.ai/v2"

# A 16 GB card with 32 GB of RAM.
MACHINE_16 = {"total_ram_gb": 32.0, "ram_floor_gb": 3.2, "total_vram_mb": 16376, "gpu_reserve_mb": 2048, "wsl": False}
# A 48 GB card with 128 GB of RAM.
MACHINE_48 = {"total_ram_gb": 128.0, "ram_floor_gb": 6.0, "total_vram_mb": 49140, "gpu_reserve_mb": 2048, "wsl": False}


def _page(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeResponse:
    def __init__(self, status_code: int, content: bytes = b""):
        self.status_code = status_code
        self.content = content
        self.text = content.decode("utf-8")


class FakeSite:
    """Recorded answers by URL (search by query); anything else is a 404."""

    def __init__(self, answers=None, searches=None):
        self.answers = answers or {}
        self.searches = searches or {}
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None, **_kwargs):
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        if url == f"{SITE}/search":
            answer = self.searches.get((params or {}).get("q"), FakeResponse(200, b"<html></html>"))
        else:
            answer = self.answers.get(url, FakeResponse(404))
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """No hosts file or interface facts, a fixed machine, Linux, an empty cache."""
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE_16))
    monkeypatch.setattr(omc, "catalog_entry", lambda name: None)
    monkeypatch.setattr(ol, "_on_mac", lambda: False)
    na.invalidate_cache()
    ol.clear_cache()
    yield
    ol.clear_cache()
    na.invalidate_cache()


@pytest.fixture
def pin(monkeypatch):
    def _pin(mode):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
    return _pin


@pytest.fixture
def site(monkeypatch):
    fake = FakeSite()
    # ollama_update_check.fetch_manifest uses the same requests module.
    monkeypatch.setattr(requests, "get", fake.get)
    return fake


def test_lookup_unknown_name_reports_not_found(pin, site):
    pin(na.INTERNET)
    site.answers = {
        f"{SITE}/library/quartzwombat": FakeResponse(404, _page("library_quartzwombat.html")),
        f"{REGISTRY}/library/quartzwombat/manifests/latest": FakeResponse(404, _page("manifest_quartzwombat_latest.json")),
    }

    result = ol.lookup_model("quartzwombat")
    assert result["exists"] is False
    assert result["tags"] == [] and result["fits"] == {}
    assert result["suggested_tag"] is None and result["install_tag"] is None
    # A bare name: the model page's 404 is the answer, no manifest is asked for.
    assert [c["url"] for c in site.calls] == [f"{SITE}/library/quartzwombat"]

    # A typed tag is also looked up in the registry, which has no manifest either.
    ol.clear_cache()
    site.calls.clear()
    tagged = ol.lookup_model("quartzwombat:latest")
    assert tagged["exists"] is False
    assert tagged["install_tag_exists"] is False
    assert [c["url"] for c in site.calls] == [
        f"{SITE}/library/quartzwombat", f"{REGISTRY}/library/quartzwombat/manifests/latest",
    ]
    assert all(c["timeout"] == (10, 10) for c in site.calls)

    # ollama.com's search for it lists no model at all.
    site.searches = {"quartzwombat": FakeResponse(200, _page("search_quartzwombat.html"))}
    assert ol.search_models("quartzwombat") == []


def test_lookup_lists_tags_when_bare_name_has_no_latest(pin, site, monkeypatch):
    pin(na.INTERNET)
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE_48))
    # tags_qwen3.8_no_latest.html is tags_qwen3.8.html with its :latest row and
    # "latest" badges removed: a model whose tags page has no latest tag.
    # The registry manifest for 27b is built here, not recorded (18 GB of layers).
    manifest = json.dumps({
        "schemaVersion": 2,
        "config": {"digest": "sha256:" + "a" * 64, "size": 500},
        "layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + "b" * 64,
                    "size": 17_500_000_000},
                   {"mediaType": "application/vnd.ollama.image.projector", "digest": "sha256:" + "c" * 64,
                    "size": 900_000_000}],
    }).encode()
    site.answers = {
        f"{SITE}/library/qwen3.8": FakeResponse(200, _page("library_qwen3.8.html")),
        f"{SITE}/library/qwen3.8/tags": FakeResponse(200, _page("tags_qwen3.8_no_latest.html")),
        f"{REGISTRY}/library/qwen3.8/manifests/27b": FakeResponse(200, manifest),
    }

    result = ol.lookup_model("qwen3.8")
    assert result["exists"] is True
    assert result["requested_tag"] is None
    tags = {t["tag"]: t for t in result["tags"]}
    assert "latest" not in tags
    assert len(tags) == 12
    assert {"27b", "27b-q4_K_M", "27b-q8_0", "27b-bf16", "27b-mlx"} <= set(tags)
    assert result["capabilities"] == ["vision", "tools", "thinking"]
    assert result["description"].startswith("Qwen3.8 delivers")
    assert tags["27b-q8_0"]["size_gb"] == 30.0
    assert tags["27b-q8_0"]["context"] == "256K"
    assert tags["27b-q8_0"]["inputs"] == ["text", "image"]
    assert tags["27b-q8_0"]["quant"] == "q8_0"
    # Install would pull a tag that exists: never :latest, which this model lacks.
    assert result["suggested_tag"] == "27b"
    assert result["install_tag"] == "27b"
    assert result["install_tag_exists"] is True
    manifest_calls = [c["url"] for c in site.calls if c["url"].startswith(REGISTRY)]
    assert manifest_calls == [f"{REGISTRY}/library/qwen3.8/manifests/27b"]
    # Its size is the manifest's, to the byte.
    assert tags["27b"]["size_bytes"] == 17_500_000_000 + 900_000_000 + 500


def test_lookup_tries_latest_when_no_tag_rows_can_be_read(pin, site):
    pin(na.INTERNET)
    # A model page whose markup yields no tag rows, and no tags page.
    page = b'<html><head><meta name="description" content="A model page."></head><body>nothing to read</body></html>'
    site.answers = {
        f"{SITE}/library/qwen3.5": FakeResponse(200, page),
        f"{REGISTRY}/library/qwen3.5/manifests/latest": FakeResponse(200, _page("manifest_qwen3.5_latest.json")),
    }

    result = ol.lookup_model("qwen3.5")
    assert result["exists"] is True
    assert result["install_tag"] == "latest"
    assert result["install_tag_exists"] is True
    assert result["suggested_tag"] == "latest"
    assert [t["tag"] for t in result["tags"]] == ["latest"]
    assert result["tags"][0]["size_bytes"] > 0
    # Still one manifest for the lookup.
    manifest_calls = [c["url"] for c in site.calls if c["url"].startswith(REGISTRY)]
    assert manifest_calls == [f"{REGISTRY}/library/qwen3.5/manifests/latest"]


def test_fits_marks_too_big_for_vram(pin, site):
    pin(na.INTERNET)
    # The registry's qwen3.5:latest manifest, served for 9b: the tags page lists
    # both under one digest (fdf5fd4cd409), so it is the same build.
    site.answers = {
        f"{SITE}/library/qwen3.5": FakeResponse(200, _page("library_qwen3.5.html")),
        f"{SITE}/library/qwen3.5/tags": FakeResponse(200, _page("tags_qwen3.5.html")),
        f"{REGISTRY}/library/qwen3.5/manifests/9b": FakeResponse(200, _page("manifest_qwen3.5_latest.json")),
    }

    result = ol.lookup_model("qwen3.5")
    fits = result["fits"]
    assert len(result["tags"]) == 72
    assert fits["4b"] == "fits"
    assert fits["9b"] == "fits"
    # Bigger than the 16 GB card, held with system RAM.
    assert fits["27b"] == "tight"
    # Bigger than the card and RAM together.
    assert fits["122b"] == "too_big"
    # MLX builds run only on a Mac.
    assert fits["9b-mlx"] == "not_here"
    assert fits["9b-nvfp4"] == "not_here"
    # The largest size that fits, by its own name rather than "latest".
    assert result["suggested_tag"] == "9b"
    nine = next(t for t in result["tags"] if t["tag"] == "9b")
    assert nine["size_bytes"] == 921704832 + 5629109120 + 13 + 11343 + 65 + 177
    assert nine["need_gb"] > nine["size_gb"]
    big = next(t for t in result["tags"] if t["tag"] == "122b")
    assert big["size_gb"] == 81.0


def test_search_reads_names_counts_and_capabilities(pin, site):
    pin(na.INTERNET)
    site.searches = {"qwen": FakeResponse(200, _page("search_qwen.html"))}

    results = ol.search_models("qwen")
    assert len(results) == 20
    qwen35 = next(r for r in results if r["name"] == "qwen3.5")
    assert qwen35["capabilities"] == ["vision", "tools", "thinking"]
    assert qwen35["pulls"] == 30_310_965
    assert qwen35["tags_count"] == 72
    assert qwen35["updated"] == "October 13, 2026"
    assert qwen35["description"].startswith("Qwen 3.5 is a family")
    assert site.calls[0]["params"] == {"q": "qwen"}

    # A second search within the hour is answered from memory.
    ol.search_models("qwen")
    assert len(site.calls) == 1


def test_unreadable_markup_gives_fewer_fields_not_an_error(pin, site):
    pin(na.INTERNET)
    site.answers = {
        f"{SITE}/library/qwen3.5": FakeResponse(200, b"<html><body><a href=\"/library/qwen3.5:9b\">x</a></body></html>"),
        f"{SITE}/library/qwen3.5/tags": FakeResponse(200, b"<html><p>changed</p></html>"),
    }
    result = ol.lookup_model("qwen3.5")
    assert result["exists"] is True
    assert [t["tag"] for t in result["tags"]] == ["9b"]
    assert result["tags"][0]["size_bytes"] is None
    assert result["suggested_tag"] is None
    # Read without its tags page: kept a minute, not an hour.
    assert ol._cache[("site", "library/qwen3.5")][1] == ol.PARTIAL_TTL_S


def test_invalid_name_refused_before_any_request(pin, site):
    pin(na.INTERNET)
    with pytest.raises(omc.ModelRefError):
        ol.lookup_model("https://evil.example/model")
    with pytest.raises(ol.NotLookedUp):
        ol.lookup_model("hf.co/unsloth/Qwen3-8B-GGUF:Q4_K_M")
    assert site.calls == []

    from flask import Flask
    from backend.api.ollama_models_api import ollama_models_bp

    app = Flask(__name__)
    app.register_blueprint(ollama_models_bp)
    resp = app.test_client().post("/api/ollama-models/lookup", json={"ref": "a b"})
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "INVALID_MODEL"
    assert site.calls == []


def test_blocked_when_network_access_off(pin, site):
    pin(na.OFF)

    with pytest.raises(na.NetworkAccessBlocked) as blocked:
        ol.lookup_model("qwen3.5")
    assert blocked.value.purpose == "model-lookup"
    assert blocked.value.host == "ollama.com"
    with pytest.raises(na.NetworkAccessBlocked):
        ol.search_models("qwen")
    assert site.calls == []

    from flask import Flask
    from backend.api.ollama_models_api import ollama_models_bp

    app = Flask(__name__)
    app.register_blueprint(ollama_models_bp)
    app.register_error_handler(na.NetworkAccessBlocked, na.error_response)
    client = app.test_client()
    for resp in (client.post("/api/ollama-models/lookup", json={"ref": "qwen3.5"}),
                 client.post("/api/ollama-models/search", json={"q": "qwen"})):
        assert resp.status_code == 409
        body = resp.get_json()
        assert body["code"] == "network_access_off"
        assert body["purpose"] == "model-lookup"
    assert site.calls == []
