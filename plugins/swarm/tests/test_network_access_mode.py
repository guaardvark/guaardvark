"""The swarm asks Guaardvark's Network Access before it treats itself as online:
its hosted agents (the claude CLI) are processes the backend's switch cannot reach."""
import io
import json
import urllib.error

import pytest


@pytest.fixture
def config(monkeypatch):
    from service import config as cfg

    monkeypatch.delenv("GUAARDVARK_NETWORK_ACCESS_MODE", raising=False)
    monkeypatch.setitem(cfg._network_access, "at", float("-inf"))
    monkeypatch.setitem(cfg._network_access, "mode", None)
    return cfg


def _answer(monkeypatch, body=None, error=None):
    import urllib.request

    def urlopen(url, timeout=None):
        assert url.endswith("/api/settings/network_access")
        if error is not None:
            raise error
        return io.BytesIO(json.dumps(body).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


@pytest.mark.parametrize("mode,online", [("off", False), ("local", False), ("internet", True)])
def test_online_only_in_internet(config, monkeypatch, mode, online):
    _answer(monkeypatch, {"success": True, "data": {"mode": mode}})
    assert config.network_access_mode() == mode
    assert config.check_internet() is online


def test_a_backend_without_the_setting_counts_as_internet(config, monkeypatch):
    _answer(monkeypatch, error=urllib.error.HTTPError("u", 404, "Not Found", {}, None))
    assert config.network_access_mode() == "internet"


def test_an_unreadable_backend_keeps_the_swarm_offline(config, monkeypatch):
    _answer(monkeypatch, error=urllib.error.URLError("connection refused"))
    assert config.network_access_mode() == "off"
    assert config.check_internet() is False


def test_the_pin_wins(config, monkeypatch):
    _answer(monkeypatch, error=AssertionError("the backend must not be asked"))
    monkeypatch.setenv("GUAARDVARK_NETWORK_ACCESS_MODE", "internet")
    assert config.network_access_mode() == "internet"
