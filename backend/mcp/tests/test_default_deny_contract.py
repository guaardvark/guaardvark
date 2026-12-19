"""What an MCP client gets by default, checked against the real tool registry.

The policy in backend/mcp/config.py hides tools by category, and the category
of a tool is recorded apart from the tool (tool_registry_init). A tool that
is registered without a category, or a category map that cannot be read,
would pass the category rule unseen, so the two are held together here.
"""

import json
import logging

import pytest

from backend.tests._mcp_sdk import use_mcp_sdk

use_mcp_sdk()  # mcp below must be the SDK; see backend/tests/_mcp_sdk.py

from backend.mcp import config as mcp_config  # noqa: E402
from backend.mcp import tools_adapter  # noqa: E402
from backend.mcp.config import DEFAULT_ALLOW_TOOLS, DEFAULT_DENY_CATEGORIES, TOOLSETS, MCPConfig  # noqa: E402


@pytest.fixture(scope="module")
def registry():
    from backend.mcp.server import _ensure_tools_initialized
    from backend.services.agent_tools import get_tool_registry

    _ensure_tools_initialized()
    return get_tool_registry()


@pytest.fixture(scope="module")
def exposed(registry):
    return {base.name for base, _tool in tools_adapter.collect_exposed_tools(MCPConfig())}


def test_every_registered_tool_has_a_category(registry):
    categories = tools_adapter._category_lookup()
    assert categories, "the category map is empty, so no category rule can apply"
    assert sorted(name for name in registry.list_tools() if not categories.get(name)) == []


def test_the_categories_the_policy_denies_are_ones_the_registry_uses(registry):
    in_use = set(tools_adapter._category_lookup().values())
    # mcp_native is given to proxies for external servers when one connects.
    assert set(DEFAULT_DENY_CATEGORIES) - {"mcp_native"} <= in_use


def test_no_tool_of_a_denied_category_is_exposed_by_default(registry, exposed):
    categories = tools_adapter._category_lookup()
    leaked = sorted(name for name in exposed
                    if categories.get(name) in DEFAULT_DENY_CATEGORIES and name not in DEFAULT_ALLOW_TOOLS)
    assert leaked == []
    for name in ("gui_click", "gui_type", "app_launch", "system_command", "execute_python",
                 "browser_execute_js", "agent_task_execute", "mcp_execute"):
        assert name in registry.list_tools() and name not in exposed, name


def test_every_tool_a_client_is_given_sits_in_a_named_toolset(exposed):
    """A client narrowed to a toolset must be able to reach every job by picking the right one."""
    housed = {name for toolset in TOOLSETS.values() for name in toolset.tools}
    assert sorted(exposed - housed) == []


def test_tools_that_need_a_chat_of_their_own_are_not_given_to_clients(registry, exposed):
    for name in ("note", "recall_conversation"):
        assert name in registry.list_tools() and name not in exposed, name


def test_a_flagged_tool_is_exposed_only_when_it_is_named_in_the_allow_list(registry, exposed):
    flagged = {name for name in exposed
               if getattr(registry.get_tool(name), "is_dangerous", False)
               or getattr(registry.get_tool(name), "requires_approval", False)}
    assert flagged == set(DEFAULT_ALLOW_TOOLS)


def test_the_deny_list_beats_an_allowed_category_and_a_toolset_only_narrows(registry, exposed):
    policy = MCPConfig().tools
    for name in mcp_config.DEFAULT_DENY_TOOLS:
        assert name not in exposed
        assert mcp_config.tool_is_exposed(name, "image", False, False, policy)[0] is False
    pairs = tools_adapter.collect_exposed_tools(MCPConfig())
    for toolset_name in mcp_config.TOOLSETS:
        policy.toolset = toolset_name
        kept, _outside = tools_adapter.narrow_to_toolset(pairs, policy)
        assert {tool.name for _base, tool in kept} <= exposed, toolset_name


@pytest.fixture
def mcp_json(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(mcp_config, "_config_path", lambda: path)
    for name in (mcp_config.CONFIG_ENV, mcp_config.SERVER_ENABLED_ENV, mcp_config.TOOLSET_ENV):
        monkeypatch.delenv(name, raising=False)
    return lambda document: path.write_text(json.dumps(document))


def test_the_extra_keys_add_to_the_built_in_lists(mcp_json):
    mcp_json({"server": {"tools": {"deny_extra": ["web_search"], "deny_categories_extra": ["web"]}}})

    tools = mcp_config.load_config().tools

    assert set(mcp_config.DEFAULT_DENY_TOOLS) | {"web_search"} == set(tools.deny)
    assert set(DEFAULT_DENY_CATEGORIES) | {"web"} == set(tools.deny_categories)


def test_a_config_file_named_in_the_environment_but_missing_is_said(mcp_json, monkeypatch, tmp_path, caplog):
    mcp_json({"server": {"enabled": False}})
    monkeypatch.setenv(mcp_config.CONFIG_ENV, str(tmp_path / "mpc.json"))     # a misspelled name

    with caplog.at_level(logging.WARNING, logger=mcp_config.logger.name):
        cfg = mcp_config.load_config()

    assert cfg == MCPConfig()
    assert any("does not exist" in record.getMessage() and mcp_config.CONFIG_ENV in record.getMessage()
               for record in caplog.records)


def test_no_file_at_the_default_place_is_the_stock_state_and_says_nothing(mcp_json, caplog):
    with caplog.at_level(logging.WARNING, logger=mcp_config.logger.name):
        assert mcp_config.load_config() == MCPConfig()
    assert [record for record in caplog.records if record.name == mcp_config.logger.name] == []


def test_an_unknown_toolset_from_any_source_is_refused_not_widened(mcp_json, monkeypatch):
    monkeypatch.setenv(mcp_config.TOOLSET_ENV, "meida")
    with pytest.raises(mcp_config.UnknownToolset):
        mcp_config.toolset_members(mcp_config.load_config().tools)
