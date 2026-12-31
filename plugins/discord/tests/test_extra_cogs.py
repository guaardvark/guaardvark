"""Cogs an install adds itself load by name, in public mode too, without widening the built-in commands."""
from unittest.mock import AsyncMock, patch

import pytest

import bot as bot_module

OWN_COG = '''
from discord import app_commands

@app_commands.command(name="mine", description="An install's own command")
async def mine(interaction):
    pass

async def setup(bot):
    bot.tree.add_command(mine)
'''


def make_config(extra="", public=""):
    config = bot_module.load_config()
    config["bot"]["extra_cogs"] = extra
    config["security"].update(public_mode=public, public_channels="111")
    config["voice"]["enabled"] = False
    return config


async def offered(config):
    """The slash commands left after the bot's own setup_hook, with only its network parts stubbed."""
    client = bot_module.GuaardvarkBot(config)
    client.api_client = AsyncMock()
    with patch.object(client, "_start_health_server", AsyncMock()), patch.object(client, "_follow_network_access", AsyncMock()):
        await client.setup_hook()
    return {c.name for c in client.tree.get_commands()}


@pytest.fixture
def own_cog(tmp_path, monkeypatch):
    (tmp_path / "own_cog_for_test.py").write_text(OWN_COG)
    monkeypatch.syspath_prepend(tmp_path)
    return "own_cog_for_test"


def test_none_by_default(monkeypatch):
    monkeypatch.delenv("DISCORD_EXTRA_COGS", raising=False)
    assert bot_module.extra_cogs(bot_module.load_config()) == []


def test_names_come_from_the_setting(monkeypatch):
    monkeypatch.setenv("DISCORD_EXTRA_COGS", "a.b, c.d")
    assert bot_module.extra_cogs(bot_module.load_config()) == ["a.b", "c.d"]


@pytest.mark.asyncio
async def test_public_mode_offers_imagine_alone():
    assert await offered(make_config(public="1")) == {"imagine"}


@pytest.mark.asyncio
async def test_public_mode_keeps_the_installs_own_command(own_cog):
    assert await offered(make_config(extra=own_cog, public="1")) == {"imagine", "mine"}


@pytest.mark.asyncio
async def test_a_missing_module_does_not_stop_the_bot(own_cog):
    assert await offered(make_config(extra=f"no_such_module {own_cog}", public="1")) == {"imagine", "mine"}
