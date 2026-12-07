"""The update routes under the auth guard: reading the status is open, checking
and installing answer this machine or the API key only."""

from importlib import util
from pathlib import Path

import pytest
from flask import Flask

_PATH = Path(__file__).resolve().parents[1] / "utils" / "auth_guard.py"
_SPEC = util.spec_from_file_location("auth_guard_for_update_routes", _PATH)
auth_guard = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(auth_guard)

OTHER_HOST = {"REMOTE_ADDR": "192.168.1.20"}
THIS_MACHINE = {"REMOTE_ADDR": "127.0.0.1"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv(auth_guard.API_KEY_ENV, raising=False)
    monkeypatch.delenv(auth_guard.NETWORK_ACCESS_ENV, raising=False)
    app = Flask(__name__)
    app.before_request(auth_guard.check_endpoint_auth)
    for rule, methods in (("/api/update/status", ["GET"]), ("/api/update/running", ["GET"]),
                          ("/api/update/check", ["POST"]), ("/api/update/apply", ["POST"])):
        app.add_url_rule(rule, rule, lambda: {"ok": True}, methods=methods)
    return app.test_client()


@pytest.mark.parametrize("path", ["/api/update/check", "/api/update/apply"])
def test_another_host_cannot_check_or_install(client, path):
    assert client.post(path, environ_base=OTHER_HOST).status_code in (401, 403)


@pytest.mark.parametrize("path", ["/api/update/check", "/api/update/apply"])
def test_this_machine_can(client, path):
    assert client.post(path, environ_base=THIS_MACHINE).status_code == 200


def test_the_status_stays_readable(client):
    assert client.get("/api/update/status", environ_base=OTHER_HOST).status_code == 200


@pytest.mark.parametrize("path", ["/api/update/check", "/api/update/apply"])
def test_with_a_key_set_every_caller_needs_it(client, monkeypatch, path):
    monkeypatch.setenv(auth_guard.API_KEY_ENV, "k" * 32)
    assert client.post(path, environ_base=THIS_MACHINE).status_code in (401, 403)
    assert client.post(path, environ_base=OTHER_HOST, headers={auth_guard.API_KEY_HEADER: "k" * 32}).status_code == 200


def test_the_routes_read_nothing_from_the_request():
    """No URL, ref or version can be supplied: the views never touch the request."""
    source = (Path(__file__).resolve().parents[1] / "api" / "update_api.py").read_text(encoding="utf-8")
    assert "request" not in source.split('"""', 2)[2]
