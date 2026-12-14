"""What core guarantees to a third-party extension and what it refuses from one.

The extension here is synthetic and shaped like a voice add-on: a manifest, an
API blueprint with a route that opens a microphone only for this machine, a
sidecar in plugin/ and a frontend entry. Nothing is started: no service, no
socket, no audio.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from flask import Blueprint, Flask, jsonify

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from backend import extensions as X
from backend.plugins.plugin_registry import PluginRegistry
from backend.utils import auth_guard, network_access
from backend.utils.blueprint_discovery import BlueprintDiscovery
from backend.utils.cross_site_guard import CROSS_SITE_CODE, refuse_cross_site_request

REPO = Path(__file__).resolve().parents[2]
REMOTE_ACCESS = REPO / "plugins" / "remote_access"

API = '''
from flask import Blueprint, jsonify, request

from backend.utils import auth_guard

bp = Blueprint("{name}", __name__, url_prefix="{prefix}")


@bp.route("/status", methods=["GET"])
def status():
    return jsonify({{"running": False, "served_by": "{name}"}})


@bp.route("/listening", methods=["POST"])
def listening():
    if not auth_guard.request_is_from_this_machine():
        return jsonify({{"error": "this machine only"}}), 403
    return jsonify({{"listening": (request.get_json(silent=True) or {{}}).get("on") is True}})
'''


def install(root: Path, ext_id: str, *, prefix: str | None = None, blueprint: str | None = None,
            manifest: dict | None = None, api: str | None = None, plugin: dict | None = None) -> Path:
    prefix = prefix or f"/api/{ext_id.replace('_', '-')}"
    folder = root / "extensions" / ext_id
    (folder / "api").mkdir(parents=True)
    (folder / "frontend").mkdir()
    doc = {"name": ext_id.replace("_", " ").title(), "version": "0.2.0", "url_prefixes": [prefix]}
    doc.update(manifest or {})
    (folder / "extension.json").write_text(json.dumps(doc), encoding="utf-8")
    (folder / "api" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "api" / f"{ext_id}_api.py").write_text(
        api if api is not None else API.format(name=blueprint or ext_id, prefix=prefix), encoding="utf-8")
    (folder / "frontend" / "index.jsx").write_text("export default { routes: [] };\n", encoding="utf-8")
    if plugin is not None:
        (folder / "plugin" / "scripts").mkdir(parents=True)
        (folder / "plugin" / "plugin.json").write_text(json.dumps(plugin), encoding="utf-8")
        (folder / "plugin" / "scripts" / "start.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    return folder


def sidecar(plugin_id: str, port: int = 18214) -> dict:
    return {"id": plugin_id, "name": plugin_id.replace("_", " ").title(), "version": "0.2.0", "type": "service",
            "category": "voice", "port": port, "vram_estimate_mb": 1024, "endpoints": {"health": "/health"},
            "config": {"service_url": f"http://127.0.0.1:{port}", "default_enabled": False, "default_auto_start": False}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    for mod in [m for m in sys.modules if m.startswith("extensions.")]:
        sys.modules.pop(mod, None)
    X.reset_report()
    monkeypatch.delenv(X.EXTENSIONS_ENV, raising=False)
    monkeypatch.delenv("GUAARDVARK_PROFILE_PLUGIN_DEFAULTS", raising=False)
    (tmp_path / "extensions").mkdir()
    yield tmp_path
    for mod in [m for m in sys.modules if m.startswith("extensions.")]:
        sys.modules.pop(mod, None)
    X.reset_report()


def mount(app: Flask, exts) -> BlueprintDiscovery:
    discovery = BlueprintDiscovery(app)
    discovery.auto_discover_and_register(app, directories=[], extension_directories=X.blueprint_directories(exts))
    return discovery


def core_blueprint(name: str, prefix: str, path: str = "/status") -> Blueprint:
    bp = Blueprint(name, "backend.api.core_stand_in", url_prefix=prefix)

    @bp.route(path, methods=["GET"])
    def view():
        return jsonify({"served_by": "core"})

    return bp


# ─── what the loader reads ────────────────────────────────────────────────────

def test_the_loader_reads_the_manifest_and_the_optional_folders(root):
    folder = install(root, "voice_desk", plugin=sidecar("voice_desk"),
                     manifest={"description": "A voice add-on.", "phone_safe_writes": ["POST /api/voice-desk/interrupt"],
                               "a_key_core_does_not_know": {"kept": True}})
    (ext,) = X.discover(root, environ={})
    assert (ext.id, ext.name, ext.version, ext.package) == ("voice_desk", "Voice Desk", "0.2.0", "extensions.voice_desk")
    assert ext.url_prefixes == ["/api/voice-desk"]
    assert ext.api_dir == folder / "api"
    assert ext.plugin_dir == folder / "plugin"
    assert ext.frontend_dir == folder / "frontend"
    assert ext.beat == {} and ext.system_deps == {} and ext.requirements_file is None
    # Keys the loader has no use for are carried, not refused: other readers
    # of the same file (a remote client's write list) find theirs.
    assert ext.manifest["a_key_core_does_not_know"] == {"kept": True}


def test_a_plugin_folder_without_a_manifest_and_a_frontend_without_an_entry_are_not_there(root):
    folder = install(root, "voice_desk")
    (folder / "plugin").mkdir()
    (folder / "frontend" / "index.jsx").unlink()
    (ext,) = X.discover(root, environ={})
    assert ext.plugin_dir is None and ext.frontend_dir is None
    assert X.plugin_dirs([ext]) == []


def test_a_manifest_that_cannot_be_read_skips_that_extension_only(root):
    install(root, "voice_desk")
    install(root, "not_json")
    install(root, "not_an_object")
    (root / "extensions" / "not_json" / "extension.json").write_text("{ this is not json", encoding="utf-8")
    (root / "extensions" / "not_an_object" / "extension.json").write_text('["a", "list"]', encoding="utf-8")
    assert [e.id for e in X.discover(root, environ={})] == ["voice_desk"]


# ─── a broken extension never takes the app down ──────────────────────────────

def test_an_api_that_raises_at_import_is_reported_and_everything_else_serves(root):
    install(root, "voice_desk")
    install(root, "falls_over", api="raise RuntimeError('this module cannot load')\n")
    exts = X.discover(root, environ={})
    app = Flask(__name__)
    app.register_blueprint(core_blueprint("core_health", "/api/core-health"))

    discovery = mount(app, exts)

    client = app.test_client()
    assert client.get("/api/core-health/status").get_json() == {"served_by": "core"}
    assert client.get("/api/voice-desk/status").status_code == 200
    assert client.get("/api/falls-over/status").status_code == 404
    assert [e["module"] for e in discovery.registration_errors] == ["extensions.falls_over.api.falls_over_api"]
    by_id = {e.id: X.missing_url_prefixes(app, e) for e in exts}
    assert by_id == {"falls_over": ["/api/falls-over"], "voice_desk": []}
    for ext in exts:
        X.record(ext.id, "blueprints", not by_id[ext.id], by_id[ext.id] or None)
    report = X.load_report()
    assert report["voice_desk"]["ok"] is True
    assert report["falls_over"] == {"ok": False, "stages": {"blueprints": {"ok": False, "detail": ["/api/falls-over"]}}}


# ─── url prefixes ─────────────────────────────────────────────────────────────

def test_a_declared_prefix_counts_only_when_the_extension_itself_serves_it(root):
    # The prefix is one core serves too. The extension's blueprint failed to
    # import, so every route it meant to add answers 404; core's route under
    # the same prefix must not make that look mounted.
    install(root, "falls_over", prefix="/api/voice", api="import a_module_nobody_has\n")
    (ext,) = X.discover(root, environ={})
    app = Flask(__name__)
    app.register_blueprint(core_blueprint("voice", "/api/voice"))
    mount(app, [ext])
    assert X.own_rules(app, ext) == []
    assert X.missing_url_prefixes(app, ext) == ["/api/voice"]


def test_a_longer_core_prefix_does_not_stand_in_for_a_shorter_declared_one(root):
    install(root, "voice_desk", prefix="/api/voice")
    (ext,) = X.discover(root, environ={})
    app = Flask(__name__)
    app.register_blueprint(core_blueprint("voice_clips", "/api/voice-clips"))
    assert X.missing_url_prefixes(app, ext) == ["/api/voice"]
    mount(app, [ext])
    assert sorted(X.own_rules(app, ext)) == ["/api/voice/listening", "/api/voice/status"]
    assert X.missing_url_prefixes(app, ext) == []


def test_an_extension_cannot_replace_a_route_core_already_serves(root):
    install(root, "voice_desk", prefix="/api/voice")
    (ext,) = X.discover(root, environ={})
    app = Flask(__name__)
    app.register_blueprint(core_blueprint("voice", "/api/voice"))   # core is registered first, as at boot
    mount(app, [ext])
    client = app.test_client()
    assert client.get("/api/voice/status").get_json() == {"served_by": "core"}
    # A path core does not serve is the extension's to add, under any prefix.
    assert client.post("/api/voice/listening", json={"on": True}).get_json() == {"listening": True}


def test_a_blueprint_name_that_is_taken_is_reported_not_dropped_in_silence(root):
    install(root, "voice_desk", blueprint="voice")
    (ext,) = X.discover(root, environ={})
    app = Flask(__name__)
    app.register_blueprint(core_blueprint("voice", "/api/voice"))
    discovery = mount(app, [ext])
    assert app.test_client().get("/api/voice-desk/status").status_code == 404
    (error,) = discovery.registration_errors
    assert error["type"] == "name_collision" and error["blueprint"] == "voice"
    assert error["module"] == "extensions.voice_desk.api.voice_desk_api"
    assert X.missing_url_prefixes(app, ext) == ["/api/voice-desk"]


def test_extension_api_subpackages_keep_the_exact_exclusion_rule(root):
    folder = install(root, "voice_desk")
    sub = folder / "api" / "panels"
    sub.mkdir()
    (sub / "__init__.py").write_text("", encoding="utf-8")
    (sub / "mixer_config_api.py").write_text(
        'from flask import Blueprint, jsonify\n'
        'bp = Blueprint("voice_desk_mixer", __name__, url_prefix="/api/voice-desk/mixer")\n'
        '@bp.route("/config")\ndef config():\n    return jsonify({"ok": True})\n', encoding="utf-8")
    exts = X.discover(root, environ={})
    app = Flask(__name__)
    mount(app, exts)
    assert app.test_client().get("/api/voice-desk/mixer/config").status_code == 200


# ─── the same gates as core routes ────────────────────────────────────────────

@pytest.fixture
def gated(root, monkeypatch):
    """An app with core's three request gates in boot order and the synthetic
    extension mounted behind them."""
    install(root, "voice_desk")
    exts = X.discover(root, environ={})
    app = Flask(__name__)
    app.before_request(refuse_cross_site_request)
    network_access.init_app(app)
    app.before_request(auth_guard.check_endpoint_auth)
    mount(app, exts)
    monkeypatch.setattr(auth_guard, "_local_ips_cache", {"127.0.0.1", "::1", "localhost"})
    monkeypatch.setenv(auth_guard.LOOPBACK_HOST_CHECK_ENV, "0")
    monkeypatch.setenv(network_access.PIN_ENV, network_access.OFF)
    monkeypatch.delenv(auth_guard.API_KEY_ENV, raising=False)
    return app.test_client()


# A private address stands for a device on the local network: Network Access
# counts the documentation ranges (192.0.2.0/24 and the like) as the internet.
LAN = {"REMOTE_ADDR": "10.213.7.9"}
OUTSIDE = {"REMOTE_ADDR": "198.51.100.7"}


def test_network_access_keeps_other_devices_off_extension_routes(gated):
    assert gated.get("/api/voice-desk/status").status_code == 200
    refused = gated.get("/api/voice-desk/status", environ_base=LAN)
    assert refused.status_code == network_access.INBOUND_HTTP_STATUS
    assert refused.get_json()["code"] == network_access.INBOUND_CODE
    assert gated.get("/api/voice-desk/status", environ_base=OUTSIDE).get_json()["needed"] == network_access.INTERNET
    write = gated.post("/api/voice-desk/listening", json={"on": True}, environ_base=LAN)
    assert write.get_json()["code"] == network_access.INBOUND_CODE


def test_a_page_on_another_site_cannot_write_to_an_extension_route(gated):
    refused = gated.post("/api/voice-desk/listening", json={"on": True}, headers={"Origin": "https://elsewhere.example"})
    assert refused.status_code == 403 and refused.get_json()["code"] == CROSS_SITE_CODE
    no_origin = gated.post("/api/voice-desk/listening", json={"on": True}, headers={"Sec-Fetch-Site": "cross-site"})
    assert no_origin.get_json()["code"] == CROSS_SITE_CODE
    assert gated.post("/api/voice-desk/listening", json={"on": True}).get_json() == {"listening": True}


def test_the_key_guard_lists_no_extension_route_so_a_local_only_route_checks_for_itself(gated, monkeypatch):
    # With Network Access on Local network a device on the LAN reaches an
    # extension's routes without the key: the guard's lists name core paths.
    # A route that must stay at the machine asks request_is_from_this_machine().
    monkeypatch.setenv(network_access.PIN_ENV, network_access.LOCAL)
    monkeypatch.setenv(auth_guard.API_KEY_ENV, "a-key-the-lan-device-does-not-have")
    assert gated.get("/api/voice-desk/status", environ_base=LAN).status_code == 200
    local_only = gated.post("/api/voice-desk/listening", json={"on": True}, environ_base=LAN)
    assert local_only.status_code == 403 and local_only.get_json() == {"error": "this machine only"}
    assert gated.post("/api/voice-desk/listening", json={"on": True}).get_json() == {"listening": True}


def test_a_request_the_local_proxy_forwards_for_another_device_is_not_this_machine(gated, monkeypatch):
    monkeypatch.setenv(network_access.PIN_ENV, network_access.LOCAL)
    forwarded = gated.post("/api/voice-desk/listening", json={"on": True}, headers={"X-Forwarded-For": "10.213.7.9"})
    assert forwarded.status_code == 403
    # The header is believed only from the loopback proxy: sent by the device
    # itself it changes nothing about who that device is.
    claimed = gated.post("/api/voice-desk/listening", json={"on": True}, environ_base=LAN,
                         headers={"X-Forwarded-For": "127.0.0.1"})
    assert claimed.status_code == 403


def test_a_loopback_request_addressed_to_another_name_is_not_this_machine_while_a_forwarder_runs(gated, monkeypatch):
    monkeypatch.setenv(network_access.PIN_ENV, network_access.INTERNET)
    monkeypatch.setenv(auth_guard.LOOPBACK_HOST_CHECK_ENV, "1")
    away = gated.post("/api/voice-desk/listening", json={"on": True}, headers={"Host": "studio.tailnet.example:5000"})
    assert away.status_code == 403
    here = gated.post("/api/voice-desk/listening", json={"on": True}, headers={"Host": "localhost:5000"})
    assert here.get_json() == {"listening": True}


def test_a_remote_client_holds_every_extension_write_the_manifest_does_not_list(root):
    if str(REMOTE_ACCESS) not in sys.path:
        sys.path.insert(0, str(REMOTE_ACCESS))
    from gvremote import code_routes, route_audit

    install(root, "voice_desk", manifest={"phone_safe_writes": [
        "POST /api/voice-desk/interrupt", "POST /api/plugins/voice_desk/start"]})
    install(root, "tide_board")
    found = route_audit.extensions(root)
    assert found.prefixes == ("/api/tide-board", "/api/voice-desk")
    assert code_routes.refusal("POST", "/api/voice-desk/interrupt", found) is None
    assert code_routes.refusal("POST", "/api/voice-desk/listening", found) == code_routes.UNDECLARED
    assert code_routes.refusal("POST", "/api/tide-board/listening", found) == code_routes.UNDECLARED
    assert code_routes.refusal("GET", "/api/voice-desk/status", found) is None
    # A line outside the extension's own prefixes counts for nothing: starting
    # its sidecar is core's plugin route, judged by core's own list.
    assert found.misplaced == ["POST /api/plugins/voice_desk/start"]
    assert found.owns("/api/plugins/voice_desk/start") is False
    assert found.declared("POST", "/api/plugins/voice_desk/start") is False


# ─── the sidecar ──────────────────────────────────────────────────────────────

@pytest.fixture
def registry_root(root, monkeypatch):
    monkeypatch.setattr(X, "repo_root", lambda: root)
    core = root / "plugins" / "speech_box"
    core.mkdir(parents=True)
    (core / "plugin.json").write_text(json.dumps(
        {"id": "speech_box", "name": "Speech Box", "version": "1.0.0", "type": "service", "port": 18201}), encoding="utf-8")
    return root


def test_a_sidecar_cannot_take_a_plugin_id_that_is_registered(registry_root):
    root = registry_root
    install(root, "tide_board", plugin=sidecar("tide_listener", 18215))
    install(root, "voice_desk", plugin=sidecar("speech_box", 18216))
    install(root, "zither", plugin=sidecar("tide_listener", 18217))

    registry = PluginRegistry(plugins_dir=root / "plugins")

    assert registry.get_plugin_dir("speech_box") == root / "plugins" / "speech_box"
    assert registry.get_plugin("speech_box").name == "Speech Box" and registry.get_plugin("speech_box").port == 18201
    assert registry.get_plugin_dir("tide_listener") == root / "extensions" / "tide_board" / "plugin"
    assert sorted(registry.get_all_plugins()) == ["speech_box", "tide_listener"]
    report = X.load_report()
    assert report["tide_board"]["stages"]["plugin"] == {"ok": True, "detail": "tide_listener"}
    for refused, taken in (("voice_desk", "speech_box"), ("zither", "tide_listener")):
        assert report[refused]["ok"] is False
        assert f"plugin id '{taken}' is already registered" in report[refused]["stages"]["plugin"]["detail"]
    # A rescan (the Plugins page's Refresh) reads the same sidecar again and
    # does not mistake it for a second claim on its own id.
    assert sorted(registry.refresh()) == ["speech_box", "tide_listener"]
    assert X.load_report()["tide_board"]["stages"]["plugin"]["ok"] is True


def test_a_sidecar_manifest_that_cannot_be_read_is_reported_and_the_rest_register(registry_root):
    root = registry_root
    install(root, "tide_board", plugin=sidecar("tide_listener"))
    broken = install(root, "voice_desk", plugin=sidecar("voice_listener"))
    (broken / "plugin" / "plugin.json").write_text("{ not json", encoding="utf-8")
    registry = PluginRegistry(plugins_dir=root / "plugins")
    assert sorted(registry.get_all_plugins()) == ["speech_box", "tide_listener"]
    stage = X.load_report()["voice_desk"]["stages"]["plugin"]
    assert stage["ok"] is False and "could not be read" in stage["detail"]


def test_a_sidecar_is_off_until_turned_on_and_its_manifest_is_never_written(registry_root):
    root = registry_root
    folder = install(root, "voice_desk", plugin=sidecar("voice_listener"))
    manifest = folder / "plugin" / "plugin.json"
    before = manifest.read_bytes()
    registry = PluginRegistry(plugins_dir=root / "plugins")
    meta = registry.get_plugin("voice_listener")
    assert meta.config.enabled is False and meta.config.auto_start is False
    assert (meta.category, meta.port, meta.vram_estimate_mb, meta.endpoints) == ("voice", 18214, 1024, {"health": "/health"})
    # On and off are this machine's state, kept beside the install's data.
    assert registry.update_plugin_config("voice_listener", {"enabled": True}) is False
    assert registry.update_plugin_config("voice_listener", {"auto_start": True}) is False
    assert registry.update_plugin_config("voice_listener", {"timeout": 45}) is True
    assert registry.get_plugin("voice_listener").config.timeout == 45
    assert manifest.read_bytes() == before
    assert (root / "data" / "plugin_config.json").is_file()
    assert registry.config_store.get("voice_listener") == {"timeout": 45}
    assert not (folder / "plugin" / "plugin.local.json").exists()


def test_a_sidecar_script_runs_through_the_runner_while_it_is_alive(monkeypatch, tmp_path):
    from backend.plugins import plugin_manager
    from backend.services import plugin_runner

    calls = []

    class Runner:
        def is_alive(self):
            return True

        def run(self, argv, cwd, timeout):
            calls.append((argv, cwd, timeout))
            return {"ok": True, "rc": 0, "stdout": "up", "stderr": ""}

    monkeypatch.setattr(plugin_runner.PluginRunnerClient, "get", classmethod(lambda cls: Runner()))
    monkeypatch.setattr(plugin_manager.subprocess, "run",
                        lambda *a, **k: pytest.fail("the start script ran in the backend's own process tree"))
    result = plugin_manager._run_plugin_script(["bash", "scripts/start.sh"], str(tmp_path), 50)
    assert result == {"ok": True, "rc": 0, "stdout": "up", "stderr": ""}
    assert calls == [(["bash", "scripts/start.sh"], str(tmp_path), 50)]


# ─── scheduled tasks ──────────────────────────────────────────────────────────

def test_a_beat_entry_cannot_replace_one_that_is_already_scheduled(root):
    class Conf:
        beat_schedule = {"nightly-cleanup": {"task": "core.cleanup", "schedule": 86400.0}}

    class CeleryStandIn:
        conf = Conf()

    install(root, "voice_desk", manifest={"beat": {
        "nightly-cleanup": {"task": "voice_desk.wipe", "schedule": 5},
        "voice-desk-heartbeat": {"task": "voice_desk.heartbeat", "schedule": 600},
    }})
    exts = X.discover(root, environ={})
    assert X.register_tasks(exts, CeleryStandIn) == {"voice_desk": []}
    assert CeleryStandIn.conf.beat_schedule == {
        "nightly-cleanup": {"task": "core.cleanup", "schedule": 86400.0},
        "voice-desk-heartbeat": {"task": "voice_desk.heartbeat", "schedule": 600.0},
    }
    # Registering twice (the backend and each worker do) changes nothing.
    X.register_tasks(exts, CeleryStandIn)
    assert len(CeleryStandIn.conf.beat_schedule) == 2
