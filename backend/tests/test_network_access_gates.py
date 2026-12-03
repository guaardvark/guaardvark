"""Call-site gates in front of outbound work: each refuses below the mode its
host needs, before any socket, thread or subprocess starts. No test here
opens a connection; anything that would is replaced so the test fails if
it is reached."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.utils import network_access as na


@pytest.fixture(autouse=True)
def _no_host_facts(monkeypatch):
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    na.invalidate_cache()
    yield
    na.invalidate_cache()


@pytest.fixture
def pin(monkeypatch):
    def _pin(mode):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
    return _pin


def _unreachable(*_a, **_k):
    raise AssertionError("a refused call reached the network code")


# -- Hugging Face ---------------------------------------------------------------

def test_hugging_face_url_follows_hf_endpoint(monkeypatch, pin):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    assert na.hugging_face_url() == "https://huggingface.co"
    monkeypatch.setenv("HF_ENDPOINT", "http://mirror.lan:8080")
    pin("local")
    assert na.check(na.hugging_face_url(), "model-install") is None
    pin("off")
    assert na.check(na.hugging_face_url(), "model-install").needed == "local"


def test_hf_header_is_not_read_below_internet(monkeypatch, pin):
    import huggingface_hub
    from backend.services import text_encoder_check as tec

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(huggingface_hub, "HfApi", _unreachable)
    tec._hf_headers.clear()
    pin("local")
    assert tec.hf_header("org/repo", "model.safetensors") is None


def test_inspect_hf_repo_refuses_before_the_hub(monkeypatch, pin):
    from backend.services import user_model_families as umf

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(umf, "list_hf_weight_files", _unreachable)
    pin("off")
    with pytest.raises(na.NetworkAccessBlocked) as caught:
        umf.inspect_hf_repo("https://huggingface.co/org/repo")
    assert caught.value.purpose == "model-lookup"


def test_video_registry_entry_names_its_hosts(pin, monkeypatch):
    from backend.services.video_model_registry import require_entry_network

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    pin("local")
    with pytest.raises(na.NetworkAccessBlocked) as hub:
        require_entry_network({"hf_repo": "org/repo"})
    assert hub.value.host == "huggingface.co"
    with pytest.raises(na.NetworkAccessBlocked) as direct:
        require_entry_network({"direct_urls": [{"url": "https://github.com/x/y/releases/a.pth", "dst": "a.pth"}]})
    assert direct.value.host == "github.com"
    require_entry_network({"direct_urls": [{"url": "http://nas.local/a.pth", "dst": "a.pth"}]})


# -- Ollama pulls -----------------------------------------------------------------

def test_pull_registry():
    from backend.services.ollama_model_catalog import pull_registry

    assert pull_registry("llama3.2:3b") == "registry.ollama.ai"
    assert pull_registry("library/llama3.2") == "registry.ollama.ai"
    assert pull_registry("hf.co/org/repo:Q4_K_M") == "hf.co"
    assert pull_registry("nas.local:5000/team/model") == "nas.local:5000"


def test_start_pull_refuses_before_its_thread(monkeypatch, pin):
    from backend.services import ollama_model_catalog as omc

    monkeypatch.setattr(omc.threading, "Thread", _unreachable)
    pin("off")
    with pytest.raises(na.NetworkAccessBlocked):
        omc.start_pull("llama3.2:3b")
    assert not omc.pull_status().get("is_downloading")


# -- MCP servers ------------------------------------------------------------------

@pytest.mark.parametrize("command,args,fetches", [
    ("npx", ["-y", "@scope/server"], True),
    ("npx", ["--no-install", "server"], False),
    ("uvx", ["mcp-server-x"], True),
    ("uvx", ["--offline", "mcp-server-x"], False),
    ("pipx", ["run", "x"], True),
    ("pnpm", ["dlx", "x"], True),
    ("yarn", ["node", "x.js"], False),
    ("/usr/bin/node", ["server.js"], False),
    ("python", ["-m", "server"], False),
])
def test_launch_fetches_package(command, args, fetches):
    from backend.services.mcp_config import MCPServerConfig, launch_fetches_package

    assert launch_fetches_package(MCPServerConfig(name="t", command=command, args=args)) is fetches


def test_mcp_refusal_only_for_package_launchers(pin):
    from backend.services.mcp_client_service import MCPClientService
    from backend.services.mcp_config import MCPServerConfig

    pin("off")
    local = MCPServerConfig(name="files", command="/usr/bin/node", args=["server.js"])
    fetched = MCPServerConfig(name="fs", command="npx", args=["-y", "@scope/server"])
    assert MCPClientService.network_refusal(local) is None
    refused = MCPClientService.network_refusal(fetched)
    assert refused.needed == "internet" and refused.purpose == "mcp-server"
    pin("internet")
    assert MCPClientService.network_refusal(fetched) is None


# -- Claude -------------------------------------------------------------------------

def test_claude_advisor_refuses_without_calling_anthropic(monkeypatch, pin):
    from backend.services.claude_advisor_service import ClaudeAdvisorService

    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    advisor = object.__new__(ClaudeAdvisorService)
    advisor._api_key = "key"
    advisor._client = SimpleNamespace(messages=SimpleNamespace(create=_unreachable, stream=_unreachable))
    advisor._check_budget = lambda: True
    pin("local")
    result = advisor.escalate("hello", [])
    assert result["available"] is False
    assert result["network_access"]["host"] == "api.anthropic.com"
    review = advisor.review_change("f.py", "", "", "why")
    assert review["approved"] is None and review["network_access"]["code"] == na.CODE
    assert advisor.escalate_streaming("hello", []) is None


# -- Publishing connections ----------------------------------------------------------

def test_connection_refusal_follows_the_provider_host(monkeypatch, pin):
    from backend.services.connections import service

    targets = {"mastodon": "https://social.lan", "telegram": "https://api.telegram.org"}
    monkeypatch.setattr(service, "build_ctx", lambda connection: None)
    monkeypatch.setattr(service.registry, "get_provider", lambda provider: SimpleNamespace(
        network_target=lambda ctx: targets[provider]))
    pin("local")
    assert service.network_refusal(SimpleNamespace(provider="mastodon")) is None
    refused = service.network_refusal(SimpleNamespace(provider="telegram"))
    assert refused.host == "api.telegram.org" and refused.purpose == "publish"


def test_unconfigured_connection_needs_internet(monkeypatch, pin):
    from backend.services.connections import service

    def no_target(ctx):
        raise ValueError("No instance URL configured.")

    monkeypatch.setattr(service, "build_ctx", lambda connection: None)
    monkeypatch.setattr(service.registry, "get_provider",
                        lambda provider: SimpleNamespace(network_target=no_target))
    pin("local")
    assert service.network_refusal(SimpleNamespace(provider="mastodon")).needed == "internet"


# -- Web search -----------------------------------------------------------------------

def test_search_refusal_outside_flask(monkeypatch, pin):
    from backend.api import web_search_api

    monkeypatch.setattr("backend.utils.backend_http.in_mcp_process", lambda: False)
    pin("local")
    assert "Network Access" in web_search_api.search_refusal()
    pin("internet")
    monkeypatch.setattr(na, "web_search_setting", lambda: False)
    assert web_search_api.search_refusal().startswith("Web access is disabled")
    monkeypatch.setattr(na, "web_search_setting", lambda: True)
    assert web_search_api.search_refusal() is None


def test_search_does_not_reach_the_client_when_refused(monkeypatch, pin):
    from backend.api import web_search_api
    from backend.utils import bing_search

    monkeypatch.setattr("backend.utils.backend_http.in_mcp_process", lambda: False)
    monkeypatch.setattr(bing_search, "search", _unreachable)
    pin("off")
    result = web_search_api.perform_duckduckgo_search("anything")
    assert result["success"] is False and "Network Access is off" in result["error"]


# -- Plugins ------------------------------------------------------------------------------

def test_discord_manifest_declares_internet():
    from backend.plugins.plugin_base import PluginMetadata

    root = Path(__file__).resolve().parents[2]
    meta = PluginMetadata.from_json_file(root / "plugins" / "discord" / "plugin.json")
    assert meta.network_access == {"needed": "internet", "purpose": "discord"}


def test_plugin_start_refusal(pin):
    from backend.plugins.plugin_manager import PluginManager

    declared = SimpleNamespace(network_access={"needed": "internet", "purpose": "discord"})
    undeclared = SimpleNamespace(network_access={})
    pin("local")
    assert PluginManager._network_refusal(undeclared) is None
    refused = PluginManager._network_refusal(declared)
    assert refused.to_dict()["purpose"] == "discord"
    pin("internet")
    assert PluginManager._network_refusal(declared) is None


def test_plugin_install_refused_before_its_script(monkeypatch, pin):
    from backend.services import plugin_install_service as pis

    monkeypatch.setattr(pis, "install_spec", lambda plugin_id: {"_script": "x", "_dir": "."})
    monkeypatch.setattr(pis.threading, "Thread", _unreachable)
    pin("local")
    with pytest.raises(na.NetworkAccessBlocked):
        pis.start("zvec_grep")
    assert (pis._runs.get("zvec_grep") or {}).get("state") != "installing"


# -- Audio Foundry ---------------------------------------------------------------------------

def test_audio_install_refusal(monkeypatch, pin):
    from backend.services import audio_foundry_models as afm

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(afm, "missing_environment", lambda entry: [])
    monkeypatch.setattr(afm, "missing_venv_packages", lambda entry: [])
    monkeypatch.setattr(afm, "missing_hub_files", lambda entry: ["model.safetensors"])
    pin("off")
    refused = afm.install_network_refusal({"id": "x"})
    assert refused.host == "huggingface.co"
    monkeypatch.setattr(afm, "missing_hub_files", lambda entry: [])
    monkeypatch.setattr(afm, "missing_venv_packages", lambda entry: [{"package": "spacy"}])
    pin("local")
    assert afm.install_network_refusal({"id": "x"}).needed == "internet"
    monkeypatch.setattr(afm, "missing_venv_packages", lambda entry: [])
    assert afm.install_network_refusal({"id": "x"}) is None


def test_refusal_payload_is_the_http_contract(pin):
    pin("off")
    payload = na.check("https://huggingface.co", "model-install").to_dict()
    assert set(payload) == {"error", "code", "needed", "purpose", "mode", "host"}
    assert json.loads(json.dumps(payload))["code"] == "network_access_off"
