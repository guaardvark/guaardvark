"""backend/services/install_counter.py: off unless turned on, four fields, refused when not allowed."""

import json
import re
import urllib.error

import pytest

from backend.services import install_counter as ic
from backend.utils.outbound_policy import OutboundDecision

UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


@pytest.fixture
def store(monkeypatch):
    """The settings rows, kept in a dict instead of the database."""
    rows = {}
    monkeypatch.setattr(ic, "read", lambda key: rows.get(key))
    monkeypatch.setattr(ic, "_write", lambda key, value: rows.__setitem__(key, value))
    monkeypatch.setattr(ic, "_delete", lambda *keys: [rows.pop(k, None) for k in keys])
    monkeypatch.setattr(ic, "install_kind", lambda: "native")
    monkeypatch.delenv(ic.URL_ENV, raising=False)
    return rows


class Server:
    def __init__(self, answer=204):
        self.calls = []
        self.answer = answer

    def __call__(self, url, body):
        self.calls.append((url, body))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def allow(host, purpose=""):
    return OutboundDecision(True)


def refuse(host, purpose=""):
    return OutboundDecision(False, "network-access", "Network Access is off")


def test_off_by_default_and_nothing_is_sent(store):
    server = Server()
    assert ic.enabled() is False
    assert ic.count_now(policy=allow, post=server)["code"] == ic.OFF
    assert server.calls == []
    assert ic.ID_KEY not in store


def test_turning_on_sends_exactly_the_four_fields_once(store):
    server = Server()
    out = ic.set_enabled(True, policy=allow, post=server)
    assert out["enabled"] is True and out["result"]["code"] == ic.COUNTED
    (url, body), = server.calls
    assert url == ic.BASE_URL + ic.COUNT_PATH
    assert set(body) == {"id", "version", "os", "kind"}
    assert UUID4.fullmatch(body["id"]) and body["id"] == store[ic.ID_KEY]
    assert body["os"] in ("linux", "macos", "windows", "other") and body["kind"] == "native"
    assert ic.count_now(policy=allow, post=server)["code"] == ic.ALREADY_COUNTED
    assert len(server.calls) == 1


def test_turning_off_and_on_again_keeps_the_id_and_does_not_count_twice_a_day(store):
    server = Server()
    ic.set_enabled(True, policy=allow, post=server)
    first_id = store[ic.ID_KEY]
    assert ic.set_enabled(False, policy=allow, post=server)["enabled"] is False
    assert ic.count_now(policy=allow, post=server)["code"] == ic.OFF
    assert ic.set_enabled(True, policy=allow, post=server)["result"]["code"] == ic.ALREADY_COUNTED
    assert store[ic.ID_KEY] == first_id and len(server.calls) == 1


def test_a_refusal_sends_nothing_and_says_why(store):
    server = Server()
    out = ic.set_enabled(True, policy=refuse, post=server)
    assert out["result"]["code"] == ic.REFUSED and "Network Access is off" in out["result"]["message"]
    assert server.calls == [] and ic.LAST_DAY_KEY not in store


def test_the_policy_is_asked_about_the_counter_host_for_its_purpose(store):
    asked = []
    ic.set_enabled(True, policy=lambda host, purpose="": asked.append((host, purpose)) or OutboundDecision(True),
                   post=Server())
    assert asked == [(ic.HOST, ic.PURPOSE)]


@pytest.mark.parametrize("failure,code", [
    (urllib.error.URLError("no route"), ic.NETWORK_ERROR),
    (urllib.error.HTTPError(ic.BASE_URL, 500, "error", {}, None), ic.SERVER_ERROR),
])
def test_a_failed_send_is_not_marked_counted(store, failure, code):
    out = ic.set_enabled(True, policy=allow, post=Server(failure))
    assert out["result"]["code"] == code and ic.LAST_DAY_KEY not in store
    assert json.loads(store[ic.LAST_OUTCOME_KEY])["code"] == code


def test_forget_asks_the_server_then_drops_the_id(store):
    server = Server()
    ic.set_enabled(True, policy=allow, post=server)
    install_id = store[ic.ID_KEY]
    out = ic.forget(policy=allow, post=server)
    assert out["result"]["code"] == ic.FORGOTTEN and out["enabled"] is False
    assert server.calls[-1] == (ic.BASE_URL + ic.FORGET_PATH, {"id": install_id})
    assert ic.ID_KEY not in store and ic.LAST_DAY_KEY not in store


def test_forget_keeps_the_id_when_the_server_was_not_reached(store):
    ic.set_enabled(True, policy=allow, post=Server())
    install_id = store[ic.ID_KEY]
    out = ic.forget(policy=allow, post=Server(urllib.error.URLError("down")))
    assert out["result"]["code"] == ic.NETWORK_ERROR and out["enabled"] is False
    assert store[ic.ID_KEY] == install_id
    out = ic.forget(policy=refuse, post=Server())
    assert out["result"]["code"] == ic.REFUSED and store[ic.ID_KEY] == install_id


def test_forget_with_nothing_counted_sends_nothing(store):
    server = Server()
    assert ic.forget(policy=allow, post=server)["result"]["code"] == ic.NOTHING_TO_FORGET
    assert server.calls == []


@pytest.mark.parametrize("override,expected", [
    ("http://127.0.0.1:8799", "http://127.0.0.1:8799"),
    ("http://localhost:8799/", "http://localhost:8799"),
    ("https://elsewhere.example", ic.BASE_URL),
    ("http://10.0.0.5:8799", ic.BASE_URL),
])
def test_only_a_loopback_development_endpoint_replaces_the_host(store, monkeypatch, override, expected):
    monkeypatch.setenv(ic.URL_ENV, override)
    assert ic.base_url() == expected


@pytest.mark.parametrize("platform,family", [
    ("linux", "linux"), ("darwin", "macos"), ("win32", "windows"), ("freebsd13", "other"),
])
def test_the_os_family_is_one_of_four_words(platform, family):
    assert ic.os_family(platform) == family


def test_status_shows_the_body_before_anything_is_sent(store):
    status = ic.status()
    assert status["enabled"] is False and status["has_id"] is False
    assert status["payload"]["id"] == "" and set(status["payload"]) == {"id", "version", "os", "kind"}


def test_the_declaration_names_this_host_and_this_setting():
    egress = json.loads((ic._repo_root() / "scripts" / "inbound_guard" / "egress.json").read_text(encoding="utf-8"))
    path, = [p for p in egress["paths"] if p["id"] == "install-count"]
    assert path["hosts"] == [ic.HOST] and path["switch"] == {"setting": ic.ENABLED_KEY}


def test_the_beat_gate_reads_the_same_setting(monkeypatch):
    from backend import celery_beat_gates as gates

    seen = []
    monkeypatch.setattr(gates, "_flag", lambda key: seen.append(key) or False)
    assert gates.GATES["install_counter"]() is False and seen == [ic.ENABLED_KEY]


def test_changing_it_needs_the_key_from_another_device():
    from backend.utils.auth_guard import MUTATION_PROTECTED_PREFIXES

    assert "/api/settings/install_counter" in MUTATION_PROTECTED_PREFIXES
