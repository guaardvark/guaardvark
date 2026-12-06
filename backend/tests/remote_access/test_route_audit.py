"""Every route and live event of the backend is held back, at the machine only, or on a reviewed list."""
import os
import urllib.error

import pytest

from gvremote import code_routes, config, route_audit

SAFE = route_audit.load_safe()
SAFE_READS = route_audit.load_safe(route_audit.SAFE_READS_FILE)


def test_the_list_has_no_route_a_rule_holds_back():
    held = sorted(f"{m} {r}" for m, r in SAFE if route_audit.classify(m, r, ()) is not None)
    assert held == []


def test_the_routes_found_open_in_review_are_held_back_now():
    for method, rule in [("POST", "/api/settings/network_access"), ("POST", "/api/update/apply"),
                         ("POST", "/api/agent-control/start-display"), ("POST", "/api/agent-control/capture/raw"),
                         ("POST", "/api/websites/<int:website_id>/code-run"),
                         ("POST", "/api/batch-video/models/from-hf")]:
        assert route_audit.classify(method, rule, SAFE) == route_audit.SWITCH, rule
        assert (method, route_audit.normalize(rule)) not in SAFE


def test_classes():
    assert route_audit.classify("PUT", "/api/auth/key", SAFE) == route_audit.MACHINE
    assert route_audit.classify("POST", "/api/remote-access/phone/redeem", SAFE) == route_audit.MACHINE
    assert route_audit.classify("POST", "/api/chat/unified", SAFE) == route_audit.PHONE
    assert route_audit.classify("POST", "/api/files/document/<int:doc_id>/move", SAFE) == route_audit.PHONE
    assert route_audit.classify("POST", "/api/brand-new/thing", SAFE) is None


def test_a_new_backend_write_is_reported_and_reads_are_not():
    routes = [
        {"rule": "/api/chat/unified", "methods": "POST"},
        {"rule": "/api/brand-new/<int:thing_id>/run", "methods": "GET,POST"},
        {"rule": "/api/brand-new/list", "methods": "GET"},
        {"rule": "/api/swarm/launch", "methods": "POST"},
        {"rule": "/api/other-extension/do", "methods": "POST"},
    ]
    result = route_audit.audit(routes, SAFE, ignore=["/api/other-extension"])
    assert result["unclassified"] == ["POST /api/brand-new/<>/run"]
    assert result["counts"] == {route_audit.MACHINE: 0, route_audit.SWITCH: 1, route_audit.PHONE: 1}


def test_a_new_backend_read_is_reported_when_reads_are_judged():
    routes = [
        {"rule": "/api/chat/unified/<session_id>/history", "methods": "GET"},
        {"rule": "/api/brand-new/list", "methods": "GET,HEAD,OPTIONS"},
        {"rule": "/api/agent-control/stream", "methods": "GET"},
        {"rule": "/api/remote-access/status", "methods": "GET"},
        {"rule": "/outputs/<path:filename>", "methods": "GET"},
    ]
    listed = {("GET", "/api/chat/unified/<>/history"), ("GET", "/api/retired"), ("GET", "/api/agent-control/stream")}
    result = route_audit.audit(routes, set(), safe_reads=listed)
    assert result["unclassified"] == ["GET /api/brand-new/list"]
    assert result["stale"] == ["GET /api/agent-control/stream", "GET /api/retired"]
    assert result["reads"] == {route_audit.MACHINE: 1, route_audit.SWITCH: 1, route_audit.PHONE: 1}
    assert "reads" not in route_audit.audit(routes, set())


def test_the_read_list_has_no_route_a_rule_holds_back():
    assert sorted(f"{m} {r}" for m, r in SAFE_READS if route_audit.classify(m, r, ()) is not None) == []
    assert {m for m, _r in SAFE_READS} == {"GET"}


def test_events_the_backend_handles_are_read_from_its_source(tmp_path):
    backend = tmp_path / "backend"
    (backend / "venv" / "lib").mkdir(parents=True)
    (backend / "tests").mkdir()
    (backend / "events.py").write_text(
        '@socketio.on("chat:join")\ndef a(d): pass\n@socketio.on(\'brand:new\')\ndef b(d): pass\n'
        '@socketio.on("connect")\ndef c(): pass\n', encoding="utf-8")
    (backend / "venv" / "lib" / "x.py").write_text('@socketio.on("from:a:library")\n', encoding="utf-8")
    (backend / "tests" / "t.py").write_text('@socketio.on("from:a:test")\n', encoding="utf-8")
    assert route_audit.backend_events(tmp_path) == {"chat:join", "brand:new"}
    assert route_audit.backend_events(None) is None and route_audit.backend_events(tmp_path / "nowhere") is None
    result = route_audit.audit_events({"chat:join", "brand:new"})
    assert result["unclassified"] == ["brand:new"]
    assert "agent:step_confirm" in result["stale"] and "chat:join" not in result["stale"]


def test_an_extensions_listed_writes_come_from_its_manifest(tmp_path):
    ext = tmp_path / "extensions" / "sample"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text(
        '{"url_prefixes": ["/api/sample"], "phone_safe_writes": ["POST /api/sample/jobs/<job_id>/cancel", '
        '"POST /api/sample/gone", "POST /api/update/apply", 3]}', encoding="utf-8")
    bare = tmp_path / "extensions" / "bare"
    bare.mkdir()
    (bare / "extension.json").write_text('{"url_prefixes": ["/api/bare"], "phone_safe_writes": "all"}', encoding="utf-8")
    found = route_audit.extensions(tmp_path)
    assert found.prefixes == ("/api/bare", "/api/sample")
    assert code_routes.refusal("POST", "/api/sample/jobs/9/cancel", found) is None
    assert code_routes.refusal("POST", "/api/bare/anything", found) == code_routes.UNDECLARED
    report = route_audit.audit_extensions([
        {"rule": "/api/sample/jobs/<job_id>/cancel", "methods": "POST"},
        {"rule": "/api/sample/jobs", "methods": "GET,POST"},
        {"rule": "/api/chat/unified", "methods": "POST"},
    ], found)
    assert report == {"held": ["POST /api/sample/jobs"], "stale": ["POST /api/sample/gone"],
                      "misplaced": ["POST /api/update/apply"]}
    assert route_audit.extensions(None).prefixes == ()


def test_extension_prefixes_come_from_their_manifests(tmp_path):
    ext = tmp_path / "extensions" / "sample"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text('{"url_prefixes": ["/api/sample/", "relative"]}', encoding="utf-8")
    assert route_audit.extension_prefixes(tmp_path) == ["/api/sample"]
    assert route_audit.extension_prefixes(None) == []


def test_a_checkout_on_the_path_is_the_install_whose_extensions_are_left_out(tmp_path):
    install = tmp_path / "guaardvark"
    (install / "backend").mkdir(parents=True)
    ext = install / "extensions" / "sample"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text('{"url_prefixes": ["/api/sample"]}', encoding="utf-8")
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert route_audit.checkout_on_path(["", str(other), str(install)]) == install.resolve()
    assert route_audit.checkout_on_path([str(other)]) is None
    assert route_audit.install_root(other) == other


def test_a_line_the_backend_no_longer_has_is_stale_and_fails_the_audit(monkeypatch):
    monkeypatch.setattr(route_audit, "fetch_routes", lambda *_a, **_k: [
        {"rule": "/api/chat/unified", "methods": "POST"},
        {"rule": "/api/brand-new/thing", "methods": "POST"},
    ])
    monkeypatch.setattr(route_audit, "load_safe", lambda path=None: set() if path else {
        ("POST", "/api/chat/unified"), ("POST", "/api/retired"),
    })
    monkeypatch.setattr(route_audit.config, "load", lambda: type("C", (), {
        "backend_url": "http://127.0.0.1:9", "guaardvark_root": None,
    })())
    monkeypatch.setattr(route_audit, "checkout_on_path", lambda: None)
    assert route_audit.main([]) == 1
    result = route_audit.audit(
        [{"rule": "/api/chat/unified", "methods": "POST"}],
        {("POST", "/api/chat/unified"), ("POST", "/api/retired"), ("POST", "/api/swarm/launch")},
    )
    assert result["stale"] == ["POST /api/retired", "POST /api/swarm/launch"]
    assert result["unclassified"] == []


def test_a_running_guaardvark_has_no_unclassified_write():
    """Against the backend this install points at; skipped when none is running."""
    cfg = config.load()
    try:
        routes = route_audit.fetch_routes(os.environ.get("GUAARDVARK_REMOTE_BACKEND_URL") or cfg.backend_url, timeout=5)
    except (OSError, ValueError, urllib.error.URLError) as e:
        pytest.skip(f"no Guaardvark backend answered at {cfg.backend_url}: {e}")
    # The documented pytest command puts the checkout on PYTHONPATH and does not set GUAARDVARK_ROOT.
    root = route_audit.install_root(cfg.guaardvark_root)
    ignore = route_audit.extension_prefixes(root) + [code_routes.OWN_PREFIX]
    result = route_audit.audit(routes, SAFE, ignore, SAFE_READS)
    assert result["unclassified"] == [], (
        "Guaardvark has routes nobody classified for phones. Add a rule to code_routes.RULES, or the line to "
        "phone_safe_writes.txt or phone_safe_reads.txt after reviewing each.")
    assert result["stale"] == [], (
        "A list names routes this Guaardvark no longer has, or that a rule now holds back. "
        "Remove those lines. A path left on a list is open to a phone if a new view is mounted there.")
    handled = route_audit.backend_events(root)
    if handled is not None:
        assert route_audit.audit_events(handled) == {"unclassified": [], "stale": []}, (
            "The backend's Socket.IO handlers and code_routes.HELD_EVENTS / SAFE_EVENTS differ.")
