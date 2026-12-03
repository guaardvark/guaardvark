"""`settings set` writes each setting under the field its route reads, and
reports the value the server stored."""

import json

from typer.testing import CliRunner

from llx.main import app

runner = CliRunner()


class _Client:
    server_url = "http://localhost:5002"

    def __init__(self):
        self.posts = []

    def get(self, endpoint, **params):
        return {"data": {"allow_web_search": True}}

    def post(self, endpoint, json=None, **kwargs):
        self.posts.append((endpoint, json))
        return {"data": dict(json or {})}


def _invoke(monkeypatch, *args):
    client = _Client()
    monkeypatch.setattr("llx.commands.settings.get_client", lambda server=None: client)
    return client, runner.invoke(app, ["settings", *args, "--json"])


def test_web_access_is_sent_under_the_field_the_route_reads(monkeypatch):
    client, result = _invoke(monkeypatch, "set", "web_access", "on")
    assert result.exit_code == 0, result.output
    assert client.posts == [("/api/settings/web_access", {"allow_web_search": True})]
    assert json.loads(result.stdout)["data"] == {"web_access": True}


def test_a_switch_takes_on_or_off_only(monkeypatch):
    client, result = _invoke(monkeypatch, "set", "web_access", "maybe")
    assert result.exit_code == 2
    assert client.posts == []


def test_get_reads_the_declared_field(monkeypatch):
    _client, result = _invoke(monkeypatch, "get", "web_access")
    assert json.loads(result.stdout)["data"] == {"web_access": True}


def test_network_access_takes_one_of_its_three_modes(monkeypatch):
    client, result = _invoke(monkeypatch, "set", "network_access", "Internet")
    assert result.exit_code == 0, result.output
    assert client.posts == [("/api/settings/network_access", {"mode": "internet"})]
    assert json.loads(result.stdout)["data"] == {"network_access": "internet"}

    client, result = _invoke(monkeypatch, "set", "network_access", "on")
    assert result.exit_code == 2
    assert client.posts == []


def test_web_search_is_a_switch_under_network_access(monkeypatch):
    client, result = _invoke(monkeypatch, "set", "web_search", "on")
    assert result.exit_code == 0, result.output
    assert client.posts == [("/api/settings/network_access", {"web_search": True})]
