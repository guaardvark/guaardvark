"""/api/settings/network_access, the kill switch and Trust local network's store."""

import pytest
from flask import Flask

from backend.api import settings_api
from backend.services import trust_local_network_service as trust
from backend.utils import agent_web_gate
from backend.utils import auth_guard
from backend.utils import network_access as na


@pytest.fixture
def state(monkeypatch):
    """A stand-in store: what the route reads and the order it writes."""
    values = {"mode": "off", "web_search": False, "model_code_network": False,
              "trust_local_network": False, "pinned": False}
    writes = []

    def snapshot():
        mode = values["mode"]
        return {"mode": mode, "web_search": values["web_search"],
                "model_code_network": values["model_code_network"],
                "trust_local_network": values["trust_local_network"],
                "effective": {"outbound": mode, "inbound": mode,
                              "web_search": mode == "internet" and values["web_search"],
                              "model_code_network": False,
                              "trust_local_network": mode != "off" and values["trust_local_network"]}}

    def setter(key):
        def write(value):
            if key == "mode" and values["pinned"]:
                raise na.NetworkAccessNotManageable(na.PINNED_NOTE)
            writes.append((key, value))
            values[key] = value
        return write

    monkeypatch.setattr(na, "snapshot", snapshot)
    monkeypatch.setattr(na, "get_mode", lambda: values["mode"])
    monkeypatch.setattr(na, "web_search_setting", lambda: values["web_search"])
    monkeypatch.setattr(na, "web_search_allowed",
                        lambda: values["mode"] == "internet" and values["web_search"])
    for key, name in (("mode", "set_mode"), ("web_search", "set_web_search"),
                      ("model_code_network", "set_model_code_network"),
                      ("trust_local_network", "set_trust_local_network")):
        monkeypatch.setattr(na, name, setter(key))
    monkeypatch.setattr(settings_api, "_screen_agent_running", lambda: False)
    enforced = []
    monkeypatch.setattr(agent_web_gate, "enforce", lambda allowed, reason="": enforced.append(allowed) or {})
    values["writes"], values["enforced"] = writes, enforced
    return values


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(settings_api.settings_bp)
    return app.test_client()


def _post(client, body):
    return client.post("/api/settings/network_access", json=body, environ_base={"REMOTE_ADDR": "127.0.0.1"})


def test_get_returns_the_snapshot(client, state):
    data = client.get("/api/settings/network_access").get_json()["data"]
    assert data["mode"] == "off" and data["effective"]["web_search"] is False


@pytest.mark.parametrize("body", [{}, {"mode": "everything"}, {"web_search": "yes"},
                                  {"trust_local_network": 1}])
def test_bad_requests_are_refused(client, state, body):
    assert _post(client, body).status_code == 400
    assert state["writes"] == []


def test_changes_are_stored_and_answered_with_the_new_snapshot(client, state):
    response = _post(client, {"mode": "internet", "web_search": True, "trust_local_network": True})
    assert response.status_code == 200
    assert state["writes"] == [("web_search", True), ("trust_local_network", True), ("mode", "internet")]
    data = response.get_json()["data"]
    assert data["effective"]["web_search"] is True
    # Web search came into effect, so the agent browser was told.
    assert state["enforced"] == [True]


def test_a_pinned_mode_answers_409(client, state):
    state["pinned"] = True
    response = _post(client, {"mode": "internet"})
    assert response.status_code == 409
    assert "GUAARDVARK_NETWORK_ACCESS_MODE" in response.get_json()["message"]


def test_web_search_waits_for_an_idle_screen_agent(client, state, monkeypatch):
    state["mode"] = "internet"
    monkeypatch.setattr(settings_api, "_screen_agent_running", lambda: True)
    assert _post(client, {"web_search": True}).status_code == 409
    assert state["writes"] == []


def test_code_it_runs_needs_web_search(client, state):
    assert _post(client, {"model_code_network": True}).status_code == 409
    assert _post(client, {"web_search": True, "model_code_network": True}).status_code == 200


def test_turning_the_mode_off_closes_the_agent_browser(client, state):
    state.update(mode="internet", web_search=True)
    assert _post(client, {"mode": "off"}).status_code == 200
    assert state["enforced"] == [False]
    assert state["web_search"] is True


# -- the kill switch --------------------------------------------------------

def test_the_kill_switch_sets_network_access_off(monkeypatch):
    from backend.api import voice_api

    calls = []
    monkeypatch.setattr(na, "set_mode", lambda mode: calls.append(("mode", mode)) or mode)
    monkeypatch.setattr(na, "set_web_search", lambda on: calls.append(("web_search", on)))
    monkeypatch.setattr(agent_web_gate, "enforce", lambda allowed, reason="": calls.append(("agent", allowed)) or {})
    out = voice_api._kill_switch_web_access_off()
    assert calls == [("mode", "off"), ("web_search", False), ("agent", False)]
    assert out["network_access_mode"] == "off" and out["allow_web_search"] is False


def test_the_kill_switch_carries_on_when_the_mode_cannot_be_written(monkeypatch):
    from backend.api import voice_api

    def broken(_mode):
        raise RuntimeError("database down")

    monkeypatch.setattr(na, "set_mode", broken)
    monkeypatch.setattr(na, "set_web_search", lambda on: None)
    monkeypatch.setattr(agent_web_gate, "enforce", lambda allowed, reason="": {"closed": True})
    out = voice_api._kill_switch_web_access_off()
    assert "network_access_error" in out and out["agent_browser"] == {"closed": True}


@pytest.fixture
def pinned(monkeypatch):
    def pin(mode):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
    yield pin
    na.invalidate_cache()


# -- trust local network follows the mode ----------------------------------

def test_trust_counts_only_in_local_and_internet(pinned, monkeypatch):
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "1")
    pinned("off")
    assert auth_guard.trust_local_network_setting() and not auth_guard.trust_local_network_open()
    pinned("local")
    assert auth_guard.trust_local_network_open() and auth_guard.network_access_open()


def test_trust_reads_the_older_variable_when_the_new_one_is_empty(pinned, monkeypatch):
    pinned("internet")
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "")
    monkeypatch.setenv(auth_guard.LEGACY_TRUST_LOCAL_NETWORK_ENV, "1")
    assert auth_guard.trust_local_network_open()
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "0")
    assert not auth_guard.trust_local_network_open()


# -- Trust local network's store --------------------------------------------

@pytest.fixture
def env_root(tmp_path, monkeypatch):
    monkeypatch.setattr(trust, "in_docker", lambda: False)
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "")
    monkeypatch.setenv(auth_guard.LEGACY_TRUST_LOCAL_NETWORK_ENV, "")
    return tmp_path


def test_saving_trust_writes_the_new_name_and_drops_the_old(env_root, monkeypatch):
    (env_root / ".env").write_text("A=1\nGUAARDVARK_NETWORK_ACCESS=1\n")
    monkeypatch.setenv(auth_guard.LEGACY_TRUST_LOCAL_NETWORK_ENV, "1")
    assert trust.trust_local_network_state(env_root).manageable
    trust.set_trust_local_network(True, env_root)
    text = (env_root / ".env").read_text()
    assert "GUAARDVARK_TRUST_LOCAL_NETWORK=1" in text and "GUAARDVARK_NETWORK_ACCESS=" not in text
    assert auth_guard.trust_local_network_setting()
    trust.set_trust_local_network(False, env_root)
    assert "GUAARDVARK_TRUST_LOCAL_NETWORK" not in (env_root / ".env").read_text()
    assert not auth_guard.trust_local_network_setting()


def test_trust_set_in_the_launch_environment_is_not_manageable(env_root, monkeypatch):
    (env_root / ".env").write_text("A=1\n")
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "1")
    state = trust.trust_local_network_state(env_root)
    assert not state.manageable and state.manage_note == trust.ENVIRONMENT_NOTE
    with pytest.raises(trust.TrustLocalNetworkRefused):
        trust.set_trust_local_network(False, env_root)
