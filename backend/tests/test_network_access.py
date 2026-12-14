"""backend/utils/network_access.py: host classification, the stored mode, the
first-start rule, the refusal and the built-in outbound policy."""

import errno
import pickle

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.utils import network_access as na
from backend.utils import outbound_policy as op


@pytest.fixture(autouse=True)
def _no_host_facts(monkeypatch):
    # Classification must not depend on the test machine's own interfaces.
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setitem(na._infra, "names", frozenset({"db.example"}))
    monkeypatch.setitem(na._infra, "ips", set())
    na.invalidate_cache()
    yield
    na.invalidate_cache()


@pytest.fixture
def pinned(monkeypatch):
    def pin(mode):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
    return pin


@pytest.fixture
def store(monkeypatch):
    """An in-memory settings table the module reads and writes."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP)"))
        for table in ("folders", "llm_sessions", "documents"):
            conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
    monkeypatch.delenv(na.PIN_ENV, raising=False)
    monkeypatch.setattr(na, "_db_engine", lambda: engine)
    na.invalidate_cache()
    return engine


def _rows(engine):
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT key, value FROM settings")).fetchall())


# -- classification ---------------------------------------------------------

@pytest.mark.parametrize("target", [
    "127.0.0.1", "127.8.9.10", "::1", "localhost", "LOCALHOST", "api.localhost", "0.0.0.0",
    "::ffff:127.0.0.1", "http://localhost:5000/api", "[::1]:8188", ("127.0.0.1", 6379),
    "db.example",
])
def test_this_machine_needs_nothing(target):
    assert na.needed_mode(target) == na.OFF


@pytest.mark.parametrize("target", [
    "192.168.1.20", "10.0.0.5", "172.16.4.4", "172.31.255.1", "169.254.10.10", "fe80::1",
    "fd12:3456::1", "printer.local", "nas.home.arpa", "router.lan", "http://192.168.1.50:11434/",
    "224.0.0.251", "ff02::fb", "255.255.255.255",
])
def test_local_network_needs_local(target):
    assert na.needed_mode(target) == na.LOCAL


@pytest.mark.parametrize("target", [
    "huggingface.co", "https://huggingface.co/org/model", "8.8.8.8", "2606:4700::1111",
    "100.64.0.1", "100.101.102.103", "box.tail1234.ts.net", "nas", "", "172.32.0.1",
])
def test_internet_and_unknown_names_need_internet(target):
    assert na.needed_mode(target) == na.INTERNET


def test_hosts_file_entries_are_classified_by_their_address(monkeypatch):
    monkeypatch.setattr(na, "_hosts_entries", lambda: {"mybox": "127.0.1.1", "nas": "192.168.1.9"})
    assert na.needed_mode("mybox") == na.OFF
    assert na.needed_mode("nas") == na.LOCAL


def test_docker_service_names_are_this_machine(monkeypatch):
    monkeypatch.setattr(na, "in_docker", lambda: True)
    assert na.needed_mode("ollama") == na.OFF
    assert na.needed_mode("host.docker.internal") == na.OFF
    assert na.needed_mode("huggingface.co") == na.INTERNET


@pytest.mark.parametrize("docker", [False, True])
def test_a_host_made_of_numbers_is_the_address_a_socket_reads_from_it(monkeypatch, docker):
    # In a container a name without a dot is a compose service; a number is not a name.
    monkeypatch.setattr(na, "in_docker", lambda: docker)
    assert na.needed_mode("3221225985") == na.INTERNET       # 192.0.2.1
    assert na.needed_mode("http://0xc0000201/") == na.INTERNET
    assert na.needed_mode("3232235777") == na.LOCAL          # 192.168.1.1
    assert na.needed_mode("0300.0250.1.1") == na.LOCAL
    assert na.needed_mode("2130706433") == na.OFF            # 127.0.0.1
    assert na.needed_mode("127.1") == na.OFF
    assert na.needed_mode("999999999999") == na.INTERNET     # too large to be an address


def test_host_side_networks_and_own_addresses_are_this_machine(monkeypatch):
    import ipaddress

    monkeypatch.setattr(na, "_host_facts", lambda: {
        "at": 0, "own": frozenset({"192.168.1.7"}),
        "host_side": (ipaddress.IPv4Network("172.18.0.0/16"),)})
    assert na.needed_mode("192.168.1.7") == na.OFF
    assert na.needed_mode("172.18.0.3") == na.OFF
    assert na.needed_mode("192.168.1.8") == na.LOCAL


def test_allows_orders_the_modes():
    assert na.allows(na.INTERNET, na.LOCAL) and na.allows(na.LOCAL, na.LOCAL)
    assert not na.allows(na.LOCAL, na.INTERNET) and not na.allows(na.OFF, na.LOCAL)
    assert na.allows(na.OFF, na.OFF)


# -- the refusal ------------------------------------------------------------

def test_refusal_is_a_refused_connection_with_a_plain_sentence(pinned):
    pinned("off")
    with pytest.raises(na.NetworkAccessBlocked) as caught:
        na.require("https://huggingface.co/x/y", "model-install")
    exc = caught.value
    assert isinstance(exc, ConnectionRefusedError) and exc.errno == errno.ECONNREFUSED
    assert str(exc) == (
        "Network Access is off, so Guaardvark cannot reach huggingface.co to install this model. "
        "Set Network Access to Internet in Settings to allow it.")
    assert exc.to_dict() == {
        "error": str(exc), "code": "network_access_off", "needed": "internet",
        "purpose": "model-install", "mode": "off", "host": "huggingface.co",
    }
    assert pickle.loads(pickle.dumps(exc)).to_dict() == exc.to_dict()


def test_local_mode_names_the_internet_and_allows_the_lan(pinned):
    pinned("local")
    na.require("http://192.168.1.50:8000", "interconnector")
    blocked = na.check("8.8.8.8", "web-search", action="look that up")
    assert blocked.needed == na.INTERNET and blocked.mode == na.LOCAL
    assert "Local network" in blocked.message and "8.8.8.8 on the internet to look that up" in blocked.message


def test_internet_allows_everything_and_loopback_always_passes(pinned):
    pinned("internet")
    na.require("https://huggingface.co")
    pinned("off")
    na.require("http://127.0.0.1:11434")


def test_require_mode_for_work_without_one_host(pinned):
    pinned("local")
    na.require_mode(na.LOCAL, "interconnector")
    with pytest.raises(na.NetworkAccessBlocked) as caught:
        na.require_mode(na.INTERNET, "package-install")
    assert caught.value.host == "" and "cannot reach the internet to install packages" in caught.value.message


def test_blocked_from_finds_the_refusal_inside_a_wrapped_error(pinned):
    pinned("off")
    inner = na.check("example.com", "web-fetch")

    class Wrapper(Exception):
        pass

    try:
        try:
            raise inner
        except OSError as e:
            raise Wrapper(e) from e
    except Wrapper as outer:
        assert na.blocked_from(outer) is inner
    assert na.blocked_from(ValueError("x")) is None


def test_record_blocked_on_job_marks_the_progress_entry(pinned):
    pinned("off")
    exc = na.check("huggingface.co", "model-install")
    calls = []

    class Progress:
        def get_process(self, pid):
            return object() if pid == "job-1" else None

        def error_process(self, pid, message, additional_data=None):
            calls.append((pid, message, additional_data))

    result = na.record_blocked_on_job(exc, task_id="celery-id", job_id="job-1", progress=Progress())
    assert calls == [("job-1", exc.message, {"network_access": exc.to_dict()})]
    assert result["status"] == "blocked" and result["code"] == "network_access_off"


def test_progress_failure_words_a_refusal_plainly(pinned):
    from backend.utils.progress_failure import failure_message

    pinned("off")
    exc = na.check("huggingface.co", "model-install")
    assert failure_message(exc) == exc.message
    assert failure_message(ValueError("boom")) == "ValueError: boom"


# -- the stored mode and the first start -----------------------------------

def test_a_fresh_database_starts_off(store):
    assert na.get_mode() == na.OFF
    rows = _rows(store)
    assert rows[na.SETTING_KEY] == "off"
    assert rows[na.ORIGIN_KEY].startswith("fresh-install ")


@pytest.mark.parametrize("history", [
    "INSERT INTO folders (id) VALUES (1)",
    "INSERT INTO llm_sessions (id) VALUES (1)",
    "INSERT INTO documents (id) VALUES (1)",
    "INSERT INTO settings (key, value) VALUES ('shipped_bundles_applied', '{}')",
    "INSERT INTO settings (key, value) VALUES ('allow_web_search', 'false')",
])
def test_an_updated_install_starts_on_internet_and_keeps_web_search(store, history):
    with store.begin() as conn:
        conn.execute(text(history))
    assert na.get_mode() == na.INTERNET
    assert _rows(store)[na.ORIGIN_KEY].startswith("existing-install ")
    if "allow_web_search" in history:
        assert _rows(store)["allow_web_search"] == "false"


def test_the_first_start_rule_runs_once(store):
    assert na.ensure_mode_recorded() == na.OFF
    with store.begin() as conn:
        conn.execute(text("INSERT INTO folders (id) VALUES (1)"))
    assert na.ensure_mode_recorded() == na.OFF
    na.set_mode(na.LOCAL)
    assert na.ensure_mode_recorded() == na.LOCAL


def test_missing_tables_count_as_no_history():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP)"))
    assert na.install_has_history(engine) is False


def test_set_mode_applies_at_once_and_refuses_unknown_values(store):
    assert na.get_mode() == na.OFF
    na.set_mode("internet")
    assert na.get_mode() == na.INTERNET
    with pytest.raises(ValueError):
        na.set_mode("everything")


def test_another_process_change_is_seen_after_the_cache(store, monkeypatch):
    na.set_mode(na.INTERNET)
    with store.begin() as conn:
        conn.execute(text("UPDATE settings SET value = 'off' WHERE key = :k"), {"k": na.SETTING_KEY})
    assert na.get_mode() == na.INTERNET
    monkeypatch.setattr(na, "CACHE_SECONDS", 0.0)
    assert na.get_mode() == na.OFF


def test_an_unreadable_database_keeps_the_last_mode_then_fails_closed(store, monkeypatch):
    na.set_mode(na.INTERNET)
    monkeypatch.setattr(na, "CACHE_SECONDS", 0.0)

    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr(na, "_db_engine", broken)
    assert na.get_mode() == na.INTERNET
    na.invalidate_cache()
    assert na.get_mode() == na.OFF


def test_a_stored_value_that_is_not_a_mode_is_off(store):
    with store.begin() as conn:
        conn.execute(text("INSERT INTO settings (key, value) VALUES (:k, 'sometimes')"), {"k": na.SETTING_KEY})
    assert na.get_mode() == na.OFF


def test_the_environment_pins_the_mode(store, monkeypatch):
    monkeypatch.setenv(na.PIN_ENV, "local")
    assert na.get_mode() == na.LOCAL
    with pytest.raises(na.NetworkAccessNotManageable):
        na.set_mode(na.INTERNET)


def test_a_misspelled_pin_pins_nothing_and_says_so_once(store, monkeypatch, caplog):
    import logging

    na.set_mode(na.INTERNET)
    monkeypatch.setenv(na.PIN_ENV, "offline")
    monkeypatch.setitem(na._unreadable_pin, "value", None)

    with caplog.at_level(logging.WARNING, logger=na.logger.name):
        assert na.pinned_mode() is None and na.get_mode() == na.INTERNET
        assert na.pinned_mode() is None

    said = [r.getMessage() for r in caplog.records if na.PIN_ENV in r.getMessage()]
    assert len(said) == 1 and "'offline'" in said[0] and "pins nothing" in said[0]


def test_web_search_counts_only_on_internet_and_off_clears_code_it_runs(store):
    na.set_web_search(True)
    na.set_model_code_network(True)
    na.set_mode(na.LOCAL)
    assert na.web_search_setting() and not na.web_search_allowed() and not na.model_code_network_allowed()
    na.set_mode(na.INTERNET)
    assert na.web_search_allowed() and na.model_code_network_allowed()
    na.set_web_search(False)
    assert not na.model_code_network_setting()


def test_snapshot_reports_stored_and_effective(store, monkeypatch):
    monkeypatch.setattr(na, "trust_local_network_setting", lambda: True)
    # Record the fresh install's mode first: a web search row written before
    # that would make the store look like an existing install.
    assert na.get_mode() == na.OFF
    na.set_web_search(True)
    snap = na.snapshot()
    assert snap["mode"] == "off" and snap["web_search"] is True and snap["trust_local_network"] is True
    assert snap["effective"] == {"outbound": "off", "inbound": "off", "web_search": False,
                                 "model_code_network": False, "trust_local_network": False}
    na.set_mode(na.LOCAL)
    assert na.snapshot()["effective"]["trust_local_network"] is True


# -- the built-in outbound policy -------------------------------------------

def test_check_outbound_refuses_what_the_mode_does_not_reach(pinned):
    pinned("off")
    decision = op.check_outbound("api.github.com", purpose="update-check")
    assert (decision.allowed, decision.policy, decision.code, decision.needed) == (
        False, op.BUILTIN_POLICY, "network_access_off", "internet")
    assert decision.reason.startswith("Network Access is off, so Guaardvark cannot reach api.github.com")
    assert op.check_outbound("127.0.0.1", port=11434, scheme="http").allowed


def test_extension_policies_still_apply_after_network_access(pinned):
    pinned("internet")
    op.register_outbound_policy("guard", lambda request: "not on the list")
    try:
        decision = op.check_outbound("api.github.com")
        assert (decision.allowed, decision.policy) == (False, "guard")
        assert op.registered_policies() == ["guard"]
    finally:
        op.unregister_outbound_policy("guard")
    assert op.check_outbound("api.github.com").allowed


def test_a_failing_network_access_check_refuses(pinned, monkeypatch):
    pinned("internet")

    def broken(*_a, **_k):
        raise RuntimeError("no answer")

    monkeypatch.setattr(na, "check", broken)
    decision = op.check_outbound("api.github.com")
    assert not decision.allowed and decision.policy == op.BUILTIN_POLICY
