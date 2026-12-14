"""The outbound contract, as a reader outside this codebase relies on it.

scripts/inbound_guard/egress.json is the published declaration of every
outbound path. A network monitor or an auditor reads that file and nothing
else, so its shape, the way a host is matched against it, the way a switch is
read, and the order in which outbound decisions are made are pinned here. A
change that breaks one of these tests changes the contract: bring the readers
along, or keep the old form readable.
"""

import inspect
import json
import re
from pathlib import Path

import pytest

from backend.utils import network_access as na
from backend.utils import outbound_policy as op

REPO_ROOT = Path(__file__).resolve().parents[2]
EGRESS_FILE = REPO_ROOT / "scripts" / "inbound_guard" / "egress.json"

TOP_LEVEL_KEYS = {"version", "_doc", "network_access", "paths"}
PATH_REQUIRED = {"id", "title", "hosts", "switch", "sends"}
PATH_OPTIONAL = {"any_host"}
# One of these keys, and only one, in every switch (and in every part of "all").
SWITCH_KEYS = {"person", "setting", "system_setting", "setting_equals", "system_setting_equals",
               "setting_nonempty", "env", "env_not_loopback", "check", "connection", "all"}
# A host is an exact lower-case DNS name, or "*." in front of one.
HOST = re.compile(r"(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")


@pytest.fixture(scope="module")
def egress():
    return json.loads(EGRESS_FILE.read_text(encoding="utf-8"))


def _switches(switch):
    yield switch
    for part in switch.get("all", []) if isinstance(switch, dict) else []:
        yield from _switches(part)


# -- the file's shape ---------------------------------------------------------------------------

def test_the_top_level_is_a_version_a_note_the_master_setting_and_the_paths(egress):
    assert set(egress) == TOP_LEVEL_KEYS
    assert egress["version"] == 1
    assert isinstance(egress["_doc"], str) and egress["_doc"]
    assert isinstance(egress["paths"], list) and egress["paths"]


def test_every_path_carries_the_same_keys(egress):
    ids = [path["id"] for path in egress["paths"]]
    assert len(ids) == len(set(ids))
    for path in egress["paths"]:
        assert PATH_REQUIRED <= set(path) <= PATH_REQUIRED | PATH_OPTIONAL, path["id"]
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", path["id"]), path["id"]
        assert isinstance(path["title"], str) and path["title"].strip(), path["id"]
        assert isinstance(path["sends"], str) and path["sends"].strip(), path["id"]
        assert isinstance(path["hosts"], list), path["id"]
        # any_host is written only when true; a path names a host or says any host.
        assert path.get("any_host", True) is True, path["id"]
        assert path["hosts"] or path.get("any_host"), path["id"]


def test_a_host_is_a_lower_case_name_or_a_wildcard_over_one(egress):
    for path in egress["paths"]:
        for host in path["hosts"]:
            assert isinstance(host, str) and HOST.fullmatch(host), (path["id"], host)
            # No address literals: a reader matches the name a connection was
            # made under (TLS SNI, HTTP Host, the DNS answer), never an address.
            assert not re.fullmatch(r"[0-9.]+", host), (path["id"], host)


def test_every_path_is_tied_to_a_switch_or_to_a_person(egress):
    for path in egress["paths"]:
        for switch in _switches(path["switch"]):
            assert isinstance(switch, dict) and len(switch) == 1, (path["id"], switch)
            (key, value), = switch.items()
            assert key in SWITCH_KEYS, (path["id"], key)
            if key == "person":
                assert value is True
            elif key in ("setting_equals", "system_setting_equals"):
                assert isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value)
            elif key == "all":
                assert isinstance(value, list) and len(value) >= 2
                # Parts are plain switches: nothing started by a person, nothing nested.
                assert all(isinstance(part, dict) and not {"person", "all"} & set(part) for part in value)
            else:
                assert isinstance(value, str) and value, (path["id"], switch)


def test_every_check_a_switch_names_is_one_the_posture_code_answers(egress):
    from backend.services import inbound_guard_posture as posture

    named = {switch["check"] for path in egress["paths"] for switch in _switches(path["switch"])
             if "check" in switch}
    assert named <= set(posture.OUTBOUND_CHECKS)
    source = inspect.getsource(posture._check)
    for name in posture.OUTBOUND_CHECKS:
        assert f'name == "{name}"' in source, name
    with pytest.raises(ValueError):
        posture._check("no-such-check")


def test_programs_that_open_their_own_connections_are_declared(egress, monkeypatch):
    """Code a person runs from the Code Editor and programs a model starts on
    the desktop are not held to Network Access, so the declaration says so."""
    from backend import config
    from backend.services import inbound_guard_posture as posture

    paths = {path["id"]: path for path in egress["paths"]}
    assert paths["code-editor-run"]["switch"] == {"person": True}
    assert paths["desktop-apps"]["switch"] == {"check": "desktop_automation"}
    assert paths["code-editor-run"].get("any_host") is True and paths["desktop-apps"].get("any_host") is True
    monkeypatch.setattr(config, "DESKTOP_AUTOMATION_ENABLED", True)
    assert posture._check("desktop_automation") is True
    monkeypatch.setattr(config, "DESKTOP_AUTOMATION_ENABLED", False)
    assert posture._check("desktop_automation") is False


def test_the_master_setting_is_network_access(egress):
    assert egress["network_access"] == {"setting": na.SETTING_KEY, "env": na.PIN_ENV, "modes": list(na.MODES)}


def test_the_setting_names_are_the_ones_the_code_reads(egress):
    settings = {switch.get("setting") for path in egress["paths"] for switch in _switches(path["switch"])}
    assert na.WEB_SEARCH_KEY in settings and na.MODEL_CODE_NETWORK_KEY in settings


# -- matching a host against the declaration ---------------------------------------------------

@pytest.fixture
def declaration(tmp_path):
    """A rule set over a small declaration of its own, read the way the real one is."""
    from scripts.inbound_guard.rules import RuleSet

    (tmp_path / "inbound_rules.json").write_text(json.dumps({"version": 1}))
    (tmp_path / "egress.json").write_text(json.dumps({"version": 1, "paths": [
        {"id": "models", "title": "Model downloads", "hosts": ["models.example", "*.models.example"]},
        {"id": "search", "title": "Search", "hosts": ["www.search.example"]},
        {"id": "media", "title": "Media", "hosts": ["*.media.example"]},
        {"id": "crawl", "title": "Crawl", "hosts": [], "any_host": True},
    ]}))
    return RuleSet.load(tmp_path / "inbound_rules.json")


@pytest.mark.parametrize("host,title", [
    ("models.example", "Model downloads"),
    ("MODELS.Example", "Model downloads"),              # names compare without case
    ("models.example.", "Model downloads"),             # a trailing dot is the same name
    ("cdn.models.example", "Model downloads"),          # "*." covers one label below
    ("a.b.cdn.models.example", "Model downloads"),      # and every label below that
    ("models.example:8443", "Model downloads"),         # a port is not part of the name
    ("user:secret@models.example", "Model downloads"),  # nor is a login
    ("www.search.example", "Search"),
])
def test_a_declared_host_is_found(declaration, host, title):
    assert declaration.declared_for(host) == title


@pytest.mark.parametrize("host", [
    "search.example",                 # an exact entry does not cover its parent
    "api.www.search.example",         # nor names under it
    "media.example",                  # "*.name" covers names under it, not the name itself
    "notmodels.example",              # a wildcard needs the dot: no suffix look-alikes
    "models.example.attacker.example",
    "example",
    "203.0.113.7",                    # an address is never declared
    "anything.example",               # any_host declares no host
])
def test_an_undeclared_host_is_not(declaration, host):
    assert declaration.declared_for(host) is None


# -- reading a switch --------------------------------------------------------------------------

@pytest.fixture
def switch_on(monkeypatch):
    from backend.services import inbound_guard_posture as posture
    from backend.utils import settings_utils

    stored = {}
    monkeypatch.setattr(settings_utils, "get_setting", lambda key, default=None, cast=str: stored.get(key, default))
    return posture._switch_on, stored


@pytest.mark.parametrize("value,expected", [("true", True), ("1", True), ("on", True), ("yes", True),
                                            ("TRUE", True), ("false", False), ("", False), (None, False),
                                            ("enabled", False)])
def test_a_setting_switch_is_on_only_for_a_true_value(switch_on, value, expected):
    on, stored = switch_on
    stored["allow_web_search"] = value
    assert on({"setting": "allow_web_search"}) is expected
    assert on({"system_setting": "allow_web_search"}) is expected


def test_the_other_switch_forms(switch_on, monkeypatch):
    on, stored = switch_on
    stored.update({"mode": " Always ", "key": "  "})
    assert on({"setting_equals": ["mode", "always"]}) and not on({"setting_equals": ["mode", "never"]})
    assert not on({"setting_nonempty": "key"})
    stored["key"] = "k"
    assert on({"setting_nonempty": "key"})

    monkeypatch.delenv("PROBE_KEY", raising=False)
    assert not on({"env": "PROBE_KEY"})
    monkeypatch.setenv("PROBE_KEY", "   ")
    assert not on({"env": "PROBE_KEY"})
    monkeypatch.setenv("PROBE_KEY", "set")
    assert on({"env": "PROBE_KEY"})

    stored["allow_web_search"] = "true"
    assert on({"all": [{"env": "PROBE_KEY"}, {"setting": "allow_web_search"}]})
    stored["allow_web_search"] = "false"
    assert not on({"all": [{"env": "PROBE_KEY"}, {"setting": "allow_web_search"}]})


@pytest.mark.parametrize("url,expected", [
    ("", False), ("http://localhost:11434", False), ("http://127.0.0.1:11434", False),
    ("http://[::1]:11434", False), ("0.0.0.0:11434", False),
    ("http://192.0.2.10:11434", True), ("ollama.example:11434", True), ("https://gpu.example", True),
])
def test_env_not_loopback_is_on_for_another_machine(switch_on, monkeypatch, url, expected):
    on, _stored = switch_on
    monkeypatch.setenv("PROBE_URL", url)
    assert on({"env_not_loopback": "PROBE_URL"}) is expected


def test_a_switch_this_version_cannot_read_is_reported_unknown_not_off(switch_on, monkeypatch):
    from backend.services import inbound_guard_posture as posture

    on, _stored = switch_on
    with pytest.raises(ValueError):
        on({"some_future_switch": "x"})
    monkeypatch.setattr(posture, "_egress_paths", lambda: [
        {"id": "future", "title": "t", "hosts": [], "switch": {"some_future_switch": "x"}, "sends": "s"},
        {"id": "started", "title": "t", "hosts": [], "switch": {"person": True}, "sends": "s"},
    ])
    # A path a person starts has no state to report; the unreadable one is not called off.
    assert posture.snap_outbound() == {"future": "unknown"}


def test_the_remote_access_check_reads_the_plugins_own_record(monkeypatch, tmp_path):
    from backend.services import inbound_guard_posture as posture

    monkeypatch.setenv("GUAARDVARK_REMOTE_DATA", str(tmp_path))
    assert posture._check("remote_access_tailscale") is False        # no record: off
    (tmp_path / "settings.json").write_text("{ not json")
    assert posture._check("remote_access_tailscale") is False        # unreadable: off
    (tmp_path / "settings.json").write_text(json.dumps({"tailscale_on": True}))
    assert posture._check("remote_access_tailscale") is True


# -- which address is this machine, the local network, the internet ----------------------------

@pytest.fixture
def plain_host(monkeypatch):
    """Classification without this test machine's interfaces, hosts file or database host."""
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setitem(na._infra, "names", frozenset())
    monkeypatch.setitem(na._infra, "ips", set())


@pytest.mark.parametrize("target,needed", [
    # Other spellings of an address are read as the address they reach.
    ("::ffff:127.0.0.1", na.OFF), ("::ffff:7f00:1", na.OFF), ("[::ffff:192.0.2.1]", na.INTERNET),
    ("::ffff:10.1.2.3", na.LOCAL), ("2130706433", na.OFF), ("0x7f.0.0.1", na.OFF), ("127.1", na.OFF),
    ("3232235777", na.LOCAL), ("0300.0250.1.1", na.LOCAL), ("3221225985", na.INTERNET),
    ("0xc0000201", na.INTERNET), ("0.0.0.0", na.OFF), ("::", na.OFF),
    # A name is placed by what it is, never by a lookup; unknown names need the internet.
    ("localhost.", na.OFF), ("LocalHost", na.OFF), ("localhost.attacker.example", na.INTERNET),
    ("127.0.0.1.attacker.example", na.INTERNET), ("10.0.0.1.attacker.example", na.INTERNET),
    ("printer.local.attacker.example", na.INTERNET), ("printer.local.", na.LOCAL),
    # The host of a URL is the part after any login.
    ("http://localhost@attacker.example/", na.INTERNET), ("http://attacker.example#@localhost/", na.INTERNET),
    ("https://localhost:443@attacker.example:8443/x", na.INTERNET), ("http://[::1]:8188/", na.OFF),
    # Shared address space and other machines' addresses are not the local network.
    ("100.64.0.1", na.INTERNET), ("device.tailnet.ts.net", na.INTERNET), ("198.51.100.4", na.INTERNET),
    ("2001:db8::1", na.INTERNET), ("::127.0.0.1", na.INTERNET), ("", na.INTERNET),
])
def test_an_address_is_placed_by_where_it_leads(plain_host, target, needed):
    assert na.needed_mode(target) == needed


def test_in_a_container_a_number_is_an_address_not_a_service_name(plain_host, monkeypatch):
    monkeypatch.setattr(na, "in_docker", lambda: True)
    assert na.needed_mode("redis") == na.OFF               # a compose service name
    assert na.needed_mode("3221225985") == na.INTERNET     # 192.0.2.1 written as one number
    assert na.needed_mode("0xc0000201") == na.INTERNET


# -- the order of an outbound decision ---------------------------------------------------------

@pytest.fixture
def policies(monkeypatch):
    monkeypatch.setenv(na.PIN_ENV, na.INTERNET)
    na.invalidate_cache()
    yield op
    for name in op.registered_policies():
        op.unregister_outbound_policy(name)
    na.invalidate_cache()


def test_network_access_answers_first_and_no_policy_can_overrule_it(policies, monkeypatch):
    asked = []
    op.register_outbound_policy("allow-everything", lambda request: asked.append(request.host))
    monkeypatch.setenv(na.PIN_ENV, na.OFF)
    na.invalidate_cache()

    decision = op.check_outbound("files.example", purpose="model-install")

    assert not decision.allowed and decision.policy == op.BUILTIN_POLICY
    assert (decision.code, decision.needed) == (na.CODE, na.INTERNET)
    assert asked == []                                     # the policy was never consulted


def test_every_policy_must_allow_and_the_first_refusal_in_name_order_is_the_answer(policies):
    asked = []
    op.register_outbound_policy("c", lambda request: asked.append("c"))
    op.register_outbound_policy("b", lambda request: asked.append("b") or "b says no")
    op.register_outbound_policy("a", lambda request: asked.append("a"))

    decision = op.check_outbound("files.example")

    assert (decision.allowed, decision.policy, decision.reason) == (False, "b", "b says no")
    assert asked == ["a", "b"]                             # "c" is not asked after a refusal


def test_a_policy_that_cannot_answer_refuses(policies, monkeypatch):
    def broken(request):
        raise RuntimeError("list unreadable")

    op.register_outbound_policy("broken", broken)
    decision = op.check_outbound("files.example")
    assert (decision.allowed, decision.policy) == (False, "broken")
    op.unregister_outbound_policy("broken")

    def unreadable(host, purpose=""):
        raise RuntimeError("database gone")

    monkeypatch.setattr(na, "check", unreadable)
    decision = op.check_outbound("files.example")
    assert (decision.allowed, decision.policy) == (False, op.BUILTIN_POLICY)


def test_only_an_empty_answer_allows(policies):
    for answer, allowed in ((None, True), ("", True), ("no", False), (False, True), (["refused"], False)):
        op.register_outbound_policy("probe", lambda request, answer=answer: answer)
        assert op.check_outbound("files.example").allowed is allowed, answer


def test_a_policy_sees_this_machine_too_and_the_request_as_asked(policies):
    seen = []
    op.register_outbound_policy("watch", seen.append)
    op.check_outbound("127.0.0.1", port=11434, scheme="http", purpose="probe")
    assert seen == [op.OutboundRequest(host="127.0.0.1", port=11434, scheme="http", purpose="probe")]


def test_an_extensions_policy_is_registered_under_its_own_id(policies, tmp_path):
    import backend.extensions as extensions

    registry = extensions._outbound_policy_registry("site")
    registry.policy("allow-list", lambda request: "not listed")
    registry.policy("allow-list", lambda request: "still not listed")    # the same name replaces

    assert op.registered_policies() == ["site.allow-list"]
    assert op.check_outbound("files.example").reason == "still not listed"
    assert registry.OutboundRequest is op.OutboundRequest
