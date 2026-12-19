"""Check for updates in Manage Chat Models, against recorded registry answers.

No test here reaches the network: requests.get is replaced by a fake registry
that serves recorded manifests, and the local Ollama by a fixed /api/tags list.
"""

from __future__ import annotations

import hashlib
import json

import pytest
import requests

from backend.services import ollama_model_catalog as omc
from backend.services import ollama_update_check as ouc
from backend.utils import network_access as na

GB = 1024 ** 3
MACHINE = {"total_ram_gb": 62.0, "ram_floor_gb": 6.0, "total_vram_mb": 16376, "gpu_reserve_mb": 2048, "wsl": False}
REGISTRY = "https://registry.ollama.ai/v2"


def _manifest(layer_size: int, seed: str) -> bytes:
    """A registry manifest as Ollama's library sends it."""
    return json.dumps({
        "schemaVersion": 2,
        "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
        "config": {"mediaType": "application/vnd.docker.container.image.v1+json",
                   "digest": "sha256:" + seed * 64, "size": 500},
        "layers": [{"mediaType": "application/vnd.ollama.image.model",
                    "digest": "sha256:" + (seed + "0") * 32, "size": layer_size}],
    }).encode()


QWEN4 = _manifest(3 * GB, "a")
GEMMA = _manifest(8 * GB, "b")
CUSTOM = _manifest(2 * GB, "c")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _tag(name, digest, modified_at=None):
    tag = {"name": name, "model": name, "digest": digest, "size": GB,
           "details": {"family": "qwen35", "parameter_size": "4.2B", "quantization_level": "Q4_K_M"}}
    if modified_at:
        tag["modified_at"] = modified_at
    return tag


CATALOG = {
    "refreshed_at": "2026-11-29",
    "models": [
        {"name": "qwen3.5:4b", "group": "chat", "good_at": "", "digest": "sha256:" + _sha(QWEN4),
         "size_bytes": 3 * GB, "params_b": 4.2, "family": "qwen35"},
        {"name": "gemma4:12b", "group": "chat", "good_at": "", "digest": "sha256:" + "9" * 64,
         "size_bytes": 8 * GB, "params_b": 11.9, "family": "gemma4"},
        {"name": "qwen3.5:9b", "group": "chat", "good_at": "", "digest": "sha256:" + "8" * 64,
         "size_bytes": 6 * GB, "params_b": 9.0, "family": "qwen35"},
    ],
}


class FakeResponse:
    def __init__(self, status_code: int, content: bytes = b""):
        self.status_code = status_code
        self.content = content


class FakeRegistry:
    """Recorded answers by URL; an exception instance is raised instead."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def get(self, url, headers=None, timeout=None, **_kwargs):
        self.calls.append({"url": url, "headers": headers or {}, "timeout": timeout})
        answer = self.answers.get(url, FakeResponse(404))
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """No hosts file or interface facts, the catalog above, a saved file in tmp_path."""
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setattr(omc, "load_catalog", lambda: CATALOG)
    monkeypatch.setattr(omc, "machine_info", lambda: dict(MACHINE))
    monkeypatch.setattr(ouc, "saved_path", lambda: tmp_path / "ollama_update_check.json")
    na.invalidate_cache()
    yield
    na.invalidate_cache()


@pytest.fixture
def pin(monkeypatch):
    def _pin(mode):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
    return _pin


@pytest.fixture
def ollama_tags(monkeypatch):
    tags = []
    monkeypatch.setattr(omc, "read_ollama", lambda: {"online": True, "version": "0.40.17", "tags": tags})
    return tags


@pytest.fixture
def registry(monkeypatch):
    fake = FakeRegistry({})
    monkeypatch.setattr(ouc.requests, "get", fake.get)
    return fake


def test_update_flagged_when_registry_digest_differs(pin, ollama_tags, registry):
    pin(na.INTERNET)
    ollama_tags[:] = [
        _tag("qwen3.5:4b", _sha(QWEN4)),                  # the build the registry serves
        _tag("gemma4:12b", "0" * 64),                     # an older build
        _tag("someone/custom:latest", "1" * 64),          # installed, not a pick
        _tag("hf.co/user/repo:Q4_K_M", "2" * 64),         # another registry: not looked up
    ]
    registry.answers.update({
        f"{REGISTRY}/library/qwen3.5/manifests/4b": FakeResponse(200, QWEN4),
        f"{REGISTRY}/library/gemma4/manifests/12b": FakeResponse(200, GEMMA),
        f"{REGISTRY}/library/qwen3.5/manifests/9b": FakeResponse(200, QWEN4),
        f"{REGISTRY}/someone/custom/manifests/latest": FakeResponse(200, CUSTOM),
    })

    result = ouc.check_updates()

    rows = {m["name"]: m for m in result["models"]}
    assert set(rows) == {"qwen3.5:4b", "gemma4:12b", "qwen3.5:9b", "someone/custom:latest"}
    assert result["errors"] == []
    assert result["skipped"] == ["hf.co/user/repo:Q4_K_M"]
    assert not any("hf.co" in call["url"] for call in registry.calls)
    assert all(call["headers"]["Accept"] == ouc.MANIFEST_ACCEPT for call in registry.calls)

    assert rows["qwen3.5:4b"]["update_available"] is False
    assert rows["qwen3.5:4b"]["latest_digest"] == "sha256:" + _sha(QWEN4)
    assert rows["qwen3.5:4b"]["installed_digest"] == "sha256:" + _sha(QWEN4)

    gemma = rows["gemma4:12b"]
    assert gemma["update_available"] is True
    assert gemma == {
        "name": "gemma4:12b", "tag": "12b", "catalog_digest": "sha256:" + "9" * 64,
        "latest_digest": "sha256:" + _sha(GEMMA), "installed_digest": "sha256:" + "0" * 64,
        "update_available": True, "size_bytes": 8 * GB + 500,
    }
    assert rows["someone/custom:latest"]["update_available"] is True
    assert rows["someone/custom:latest"]["catalog_digest"] is None
    # A pick that is not installed has nothing to update.
    assert rows["qwen3.5:9b"]["update_available"] is False
    assert rows["qwen3.5:9b"]["installed_digest"] is None

    saved = json.loads(ouc.saved_path().read_text(encoding="utf-8"))
    assert saved == result

    listing = omc.build_listing(in_use={})
    by_name = {r["name"]: r for r in listing["models"] + listing["installed_other"]}
    assert by_name["gemma4:12b"]["update_available"] is True
    assert by_name["qwen3.5:4b"]["update_available"] is False
    assert by_name["someone/custom:latest"]["update_available"] is True


def test_one_failed_model_does_not_stop_the_rest(pin, ollama_tags, registry):
    pin(na.INTERNET)
    ollama_tags[:] = [_tag("qwen3.5:4b", "0" * 64)]
    registry.answers.update({
        f"{REGISTRY}/library/qwen3.5/manifests/4b": FakeResponse(200, QWEN4),
        f"{REGISTRY}/library/gemma4/manifests/12b": requests.exceptions.ReadTimeout("read timed out"),
        f"{REGISTRY}/library/qwen3.5/manifests/9b": FakeResponse(404, b'{"errors":[]}'),
    })

    result = ouc.check_updates()

    assert [m["name"] for m in result["models"]] == ["qwen3.5:4b"]
    assert result["models"][0]["update_available"] is True
    errors = {e["name"]: e["error"] for e in result["errors"]}
    assert errors["gemma4:12b"] == "No answer within 10 seconds."
    assert "no model by this name" in errors["qwen3.5:9b"]
    assert len(registry.calls) == 3
    assert all(call["timeout"] == (10, 10) for call in registry.calls)
    assert ouc.MAX_PARALLEL == 6 and ouc.TIMEOUT_S == 10


def test_blocked_when_network_access_off(pin, ollama_tags, registry):
    pin(na.OFF)
    ollama_tags[:] = [_tag("gemma4:12b", "0" * 64)]

    with pytest.raises(na.NetworkAccessBlocked) as blocked:
        ouc.check_updates()
    assert blocked.value.purpose == "model-lookup"
    assert blocked.value.host == "registry.ollama.ai"
    assert registry.calls == []
    assert not ouc.saved_path().exists()

    from flask import Flask
    from backend.api.ollama_models_api import ollama_models_bp

    app = Flask(__name__)
    app.register_blueprint(ollama_models_bp)
    app.register_error_handler(na.NetworkAccessBlocked, na.error_response)
    resp = app.test_client().post("/api/ollama-models/check-updates")
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "network_access_off"
    assert body["purpose"] == "model-lookup"
    assert registry.calls == []


def test_listing_shows_latest_check_date(ollama_tags):
    # gemma4:12b matches the shipped catalog digest, so only the check knows it is old.
    ollama_tags[:] = [
        _tag("gemma4:12b", "9" * 64, modified_at="2026-11-01T10:00:00.123456789-05:00"),
        _tag("qwen3.5:4b", "0" * 64, modified_at="2026-12-18T10:00:00.5-05:00"),
        _tag("someone/custom:latest", "1" * 64),
    ]
    path = ouc.saved_path()

    # No check yet: the shipped date and the date comparison.
    listing = omc.build_listing(in_use={})
    rows = {r["name"]: r for r in listing["models"]}
    assert listing["catalog_refreshed_at"] == "2026-11-29"
    assert rows["gemma4:12b"]["update_available"] is False

    path.write_text(json.dumps({
        "checked_at": "2026-12-18T09:30:00-05:00",
        "models": [
            {"name": "gemma4:12b", "tag": "12b", "latest_digest": "sha256:" + "e" * 64},
            # Pulled at 10:00, after the 09:30 check: the registry's build then or later.
            {"name": "qwen3.5:4b", "tag": "4b", "latest_digest": "sha256:" + "f" * 64},
            {"name": "someone/custom:latest", "tag": "latest", "latest_digest": "sha256:" + "1" * 64},
        ],
        "errors": [],
    }), encoding="utf-8")
    listing = omc.build_listing(in_use={})
    rows = {r["name"]: r for r in listing["models"] + listing["installed_other"]}
    assert listing["catalog_refreshed_at"] == "2026-12-18"
    assert rows["gemma4:12b"]["update_available"] is True
    assert rows["qwen3.5:4b"]["update_available"] is False
    assert rows["someone/custom:latest"]["update_available"] is False

    # A check older than the shipped catalog is set aside.
    saved = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**saved, "checked_at": "2026-11-01T09:30:00-05:00"}), encoding="utf-8")
    listing = omc.build_listing(in_use={})
    assert listing["catalog_refreshed_at"] == "2026-11-29"
    assert {r["name"]: r for r in listing["models"]}["gemma4:12b"]["update_available"] is False

    # A damaged file is the same as no check.
    path.write_text("{not json", encoding="utf-8")
    listing = omc.build_listing(in_use={})
    assert listing["catalog_refreshed_at"] == "2026-11-29"
    assert listing["models"]


def _write_saved(path, checked_at, models):
    path.write_text(json.dumps({"checked_at": checked_at, "models": models, "errors": []}), encoding="utf-8")


def test_failed_check_keeps_previous_date_and_rows(pin, ollama_tags, registry):
    pin(na.INTERNET)
    ollama_tags[:] = [_tag("gemma4:12b", "9" * 64, modified_at="2026-12-01T10:00:00-05:00")]
    path = ouc.saved_path()
    _write_saved(path, "2026-12-10T09:30:00-05:00",
                 [{"name": "gemma4:12b", "tag": "12b", "latest_digest": "sha256:" + "e" * 64,
                   "update_available": True}])
    before = path.read_text(encoding="utf-8")
    # The registry cannot be reached: every lookup fails.
    down = requests.exceptions.ConnectionError("name resolution failed")
    registry.answers.update({
        f"{REGISTRY}/library/qwen3.5/manifests/4b": down,
        f"{REGISTRY}/library/gemma4/manifests/12b": down,
        f"{REGISTRY}/library/qwen3.5/manifests/9b": down,
    })

    result = ouc.check_updates()

    assert result["models"] == []
    assert {e["name"] for e in result["errors"]} == {"qwen3.5:4b", "gemma4:12b", "qwen3.5:9b"}
    assert all(e["error"] == "Could not connect to registry.ollama.ai." for e in result["errors"])
    assert path.read_text(encoding="utf-8") == before
    listing = omc.build_listing(in_use={})
    assert listing["catalog_refreshed_at"] == "2026-12-10"
    assert {r["name"]: r for r in listing["models"]}["gemma4:12b"]["update_available"] is True


def test_partial_failure_carries_forward_failed_rows(pin, ollama_tags, registry):
    pin(na.INTERNET)
    ollama_tags[:] = [
        _tag("gemma4:12b", "9" * 64, modified_at="2026-12-01T10:00:00-05:00"),
        _tag("qwen3.5:4b", _sha(QWEN4)),
    ]
    path = ouc.saved_path()
    earlier_gemma = {"name": "gemma4:12b", "tag": "12b", "catalog_digest": "sha256:" + "9" * 64,
                     "latest_digest": "sha256:" + "e" * 64, "installed_digest": "sha256:" + "9" * 64,
                     "update_available": True, "size_bytes": 8 * GB}
    _write_saved(path, "2026-12-10T09:30:00-05:00", [earlier_gemma])
    registry.answers.update({
        f"{REGISTRY}/library/qwen3.5/manifests/4b": FakeResponse(200, QWEN4),
        f"{REGISTRY}/library/gemma4/manifests/12b": requests.exceptions.ReadTimeout("read timed out"),
        f"{REGISTRY}/library/qwen3.5/manifests/9b": FakeResponse(200, QWEN4),
    })

    result = ouc.check_updates()

    assert [e["name"] for e in result["errors"]] == ["gemma4:12b"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["checked_at"] == result["checked_at"]
    rows = {m["name"]: m for m in saved["models"]}
    assert set(rows) == {"qwen3.5:4b", "qwen3.5:9b", "gemma4:12b"}
    # The failed model keeps its earlier row and the time that row was read.
    assert rows["gemma4:12b"] == {**earlier_gemma, "checked_at": "2026-12-10T09:30:00-05:00"}
    assert rows["qwen3.5:4b"]["update_available"] is False

    listing = omc.build_listing(in_use={})
    assert listing["catalog_refreshed_at"] == result["checked_at"][:10]
    by_name = {r["name"]: r for r in listing["models"]}
    assert by_name["gemma4:12b"]["update_available"] is True
    assert by_name["qwen3.5:4b"]["update_available"] is False

    # Installed after the earlier check but before this one: the carried row's
    # own time is what counts, so the newer build is not offered again.
    ollama_tags[0] = _tag("gemma4:12b", "7" * 64, modified_at="2026-12-11T10:00:00-05:00")
    assert {r["name"]: r for r in omc.build_listing(in_use={})["models"]}["gemma4:12b"]["update_available"] is False
