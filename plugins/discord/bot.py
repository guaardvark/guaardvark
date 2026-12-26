"""Guaardvark Discord Bot — entry point."""
import asyncio
import importlib.util
import logging
import os
import re
import signal
import sys
import time

import discord
from discord.ext import commands
from aiohttp import web
import yaml
import json
from pathlib import Path

from core import public_mode
from core.api_client import GuaardvarkClient

# Setup logging — configure only our logger, prevent propagation to root to avoid duplicates
log_dir = os.path.join(os.environ.get("GUAARDVARK_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "logs")
os.makedirs(log_dir, exist_ok=True)

logger = logging.getLogger("discord_bot")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    # Only use FileHandler — start.sh already redirects stdout to the same log file
    _fh = logging.FileHandler(os.path.join(log_dir, "discord_bot.log"))
    _fh.setFormatter(_fmt)
    logger.addHandler(_fh)
    # The cogs and core modules log under their own package names. The voice
    # receive extension reports packet and decode errors only through logging,
    # and discord.py gives its loggers a NullHandler, so without a handler of
    # their own those messages are lost.
    for _name, _level in (("core", logging.INFO), ("commands", logging.INFO),
                          ("discord.ext.voice_recv", logging.WARNING)):
        _pkg_logger = logging.getLogger(_name)
        _pkg_logger.setLevel(_level)
        _pkg_logger.propagate = False
        _pkg_logger.addHandler(_fh)


_GUARD_MODULE = "guaardvark_sidecar_guard"


def _load_guard():
    """backend/utils/sidecar_guard.py, loaded by path: the bot runs outside
    the backend package."""
    loaded = sys.modules.get(_GUARD_MODULE)
    if loaded is not None:
        return loaded
    path = Path(__file__).resolve().parents[2] / "backend" / "utils" / "sidecar_guard.py"
    spec = importlib.util.spec_from_file_location(_GUARD_MODULE, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[_GUARD_MODULE] = module
    return module


def extra_cogs(config: dict) -> list:
    """Modules named by DISCORD_EXTRA_COGS, for features an install adds itself."""
    return [m for m in re.split(r"[,\s]+", str(config.get("bot", {}).get("extra_cogs") or "")) if m]


def load_config(path: str = None) -> dict:
    """Load config.yaml, resolving ${ENV_VAR} and ${ENV_VAR:-default} patterns."""
    if path is None:
        path = os.path.join(os.path.dirname(__file__), "config.yaml")
    with open(path, "r") as f:
        raw = f.read()

    def env_sub(match):
        var = match.group(1)
        if ":-" in var:
            name, default = var.split(":-", 1)
            return os.environ.get(name, default)
        return os.environ.get(var, match.group(0))

    resolved = re.sub(r"\$\{([^}]+)\}", env_sub, raw)
    return yaml.safe_load(resolved)


COG_MODULES = [
    "commands.chat",
    "commands.claude_chat",
    "commands.search",
    "commands.image",
    "commands.generation",
    "commands.system",
    "commands.video",
    "commands.cli_proxy",
    "commands.channel_chat",
    "commands.demo",
    "commands.outreach",
]


# How often the bot checks Guaardvark's Network Access (see _follow_network_access).
NETWORK_ACCESS_POLL_SECONDS = 10


class GuaardvarkBot(commands.Bot):
    def __init__(self, config: dict):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        super().__init__(command_prefix=config.get("bot", {}).get("prefix", "!"), intents=intents)
        self.config = config
        self.api_client = GuaardvarkClient(base_url=config["api"]["base_url"])
        # Serialise VIP greeting so two simultaneous interactions from the
        # same user don't both pass the "already greeted?" check, await
        # interaction.user.send(), and stamp duplicate DMs.
        self._vip_greet_lock = asyncio.Lock()
        self._vip_greeted_cache: set[int] = set()

    async def setup_hook(self):
        await self.api_client.setup()
        asyncio.create_task(self._follow_network_access())
        try:
            await self.api_client.health_check()
            logger.info("Guaardvark backend is reachable at %s", self.config["api"]["base_url"])
        except Exception as e:
            logger.warning("Backend health check failed: %s (bot will start anyway)", e)

        public = public_mode.enabled(self.config)
        for module in public_mode.COGS if public else COG_MODULES:
            try:
                await self.load_extension(module)
                logger.info("Loaded cog: %s", module)
            except Exception as e:
                logger.error("Failed to load cog %s: %s", module, e)

        if public:
            for command in list(self.tree.get_commands()):
                if command.name not in public_mode.COMMANDS:
                    self.tree.remove_command(command.name)
            logger.info("Public mode: offering %s", sorted(c.name for c in self.tree.get_commands()))
        elif self.config.get("voice", {}).get("enabled", False):
            try:
                await self.load_extension("commands.voice")
                logger.info("Loaded cog: commands.voice")
            except Exception as e:
                logger.warning("Failed to load voice cog: %s (voice disabled)", e)

        # After the public-mode filter: whoever runs the bot named these, so
        # their commands stay, and what they answer is up to them.
        for module in extra_cogs(self.config):
            try:
                await self.load_extension(module)
                logger.info("Loaded extra cog: %s", module)
            except Exception as e:
                logger.error("Failed to load extra cog %s: %s", module, e)

        # Health first — Discord command sync can block for minutes on rate limits,
        # and start.sh / plugin manager need /health before that finishes.
        await self._start_health_server()

        # Slash sync happens in on_ready (guild-fast, then global background).
        # Doing it here races Discord rate limits and delayed health readiness.

        # VIP greeting — fires on every interaction without replacing default handler
        @self.listen("on_interaction")
        async def _vip_listener(interaction: discord.Interaction):
            asyncio.create_task(self._check_vip_greeting(interaction))

    async def _sync_commands_global(self):
        try:
            await self.tree.sync()
            logger.info("Synced commands globally (may take up to 1 hour to appear in DMs)")
        except Exception as e:
            logger.warning("Global command sync failed: %s", e)

    async def on_ready(self):
        logger.info("Bot is ready! Logged in as %s (ID: %s)", self.user, self.user.id)
        logger.info("Connected to %d guilds", len(self.guilds))

        guild_id = self.config.get("bot", {}).get("guild_id")
        try:
            guild_id = int(guild_id) if guild_id else None
        except (TypeError, ValueError):
            logger.warning("DISCORD_GUILD_ID is not a server id: %r; syncing to joined servers instead", guild_id)
            guild_id = None
        if guild_id:
            try:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                logger.info("Synced commands to guild %s", guild_id)
            except Exception as e:
                logger.warning("Guild sync failed for %s: %s", guild_id, e)
            # Remove the stale GLOBAL command set left over from pre-guild_id runs —
            # otherwise every command appears twice in the guild picker. Push an empty
            # global set over HTTP rather than tree.clear_commands(), which would empty
            # the in-memory tree and wipe guild commands on the next reconnect.
            if not getattr(self, "_global_cleared", False):
                self._global_cleared = True
                try:
                    await self.http.bulk_upsert_global_commands(self.application_id, [])
                    logger.info("Cleared stale global command set (guild-scoped sync active)")
                except Exception as e:
                    logger.warning("Failed to clear global commands: %s", e)
        else:
            # Fast path first — schema changes appear in joined servers immediately.
            for guild in self.guilds:
                try:
                    self.tree.copy_global_to(guild=guild)
                    await self.tree.sync(guild=guild)
                    logger.info("Synced commands to guild %s (%s)", guild.id, guild.name)
                except Exception as e:
                    logger.warning("Guild sync failed for %s: %s", guild.id, e)
            # Global sync after guild sync so they don't race the Discord API.
            if not getattr(self, "_global_sync_started", False):
                self._global_sync_started = True
                asyncio.create_task(self._sync_commands_global())

    async def _check_vip_greeting(self, interaction: discord.Interaction):
        """Send one-time DM greeting to VIP users."""
        vip_config = self.config.get("vip", {})
        vip_ids = vip_config.get("user_ids", [])
        user_id = interaction.user.id
        if not vip_ids or user_id not in vip_ids:
            return

        # Fast in-memory check before grabbing the lock — most callers exit
        # here on the second-and-later interactions in the same process life.
        if user_id in self._vip_greeted_cache:
            return

        greeted_file = Path(os.environ.get("GUAARDVARK_ROOT", ".")) / "data" / "context" / "vip_greeted.json"

        # Lock guarantees only one coroutine at a time can read-check-send-write.
        # Without it, two simultaneous interactions both pass the "already
        # greeted?" check, both await user.send(), and both write the file —
        # the user gets a duplicate DM.
        async with self._vip_greet_lock:
            # Re-check inside the lock now that we hold it.
            if user_id in self._vip_greeted_cache:
                return

            greeted = set()
            if greeted_file.exists():
                try:
                    greeted = set(json.loads(greeted_file.read_text()).get("greeted", []))
                except Exception:
                    pass
            self._vip_greeted_cache = greeted

            if user_id in greeted:
                return

            greeting = vip_config.get("greeting", "Welcome to Guaardvark.")
            try:
                await interaction.user.send(greeting)
                logger.info("Sent VIP greeting to user %s", user_id)
            except discord.Forbidden:
                logger.warning("Cannot DM VIP user %s (DMs disabled)", user_id)
            except Exception as e:
                logger.warning("Failed to send VIP greeting: %s", e)

            greeted.add(user_id)
            self._vip_greeted_cache = greeted
            try:
                greeted_file.parent.mkdir(parents=True, exist_ok=True)
                greeted_file.write_text(json.dumps({"greeted": list(greeted)}))
            except Exception as e:
                logger.warning("Failed to save VIP greeted state: %s", e)

    async def _follow_network_access(self):
        """Stop the bot when Guaardvark's Network Access drops below Internet.

        The bot is its own process with its own connection to Discord, so the
        backend's switch cannot cut it; this checks the switch every
        NETWORK_ACCESS_POLL_SECONDS and closes the bot (the process then exits).
        A backend that cannot be read changes nothing.
        """
        while not self.is_closed():
            mode = await self.api_client.network_access_mode()
            if mode in ("off", "local"):
                setting = "off" if mode == "off" else "set to Local network"
                logger.warning("Network Access is %s, so the Discord bot is stopping. "
                               "Set Network Access to Internet in Settings to use it.", setting)
                await self.close()
                return
            await asyncio.sleep(NETWORK_ACCESS_POLL_SECONDS)

    async def _start_health_server(self):
        """Start a lightweight HTTP health server on port 8200.

        Its one caller is the plugin manager on this host, so it listens on
        loopback (DISCORD_HEALTH_HOST overrides), and the backend's Host
        check refuses a page whose name was re-pointed at 127.0.0.1.
        """
        self._start_time = time.time()
        app = web.Application(middlewares=[_load_guard().aiohttp_middleware()])
        app.router.add_get("/health", self._health_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        host = os.environ.get("DISCORD_HEALTH_HOST", "127.0.0.1")
        port = int(os.environ.get("DISCORD_HEALTH_PORT", "8200"))
        try:
            site = web.TCPSite(runner, host, port)
            await site.start()
            logger.info("Health endpoint listening on %s:%d", host, port)
        except OSError as e:
            logger.warning("Could not start health server on port %d: %s", port, e)

    async def _health_handler(self, request):
        """Return bot health status."""
        connected = self.is_ready() and not self.is_closed()
        status = "healthy" if connected else "degraded"
        return web.json_response({
            "status": status,
            "service": "discord-bot",
            "version": "1.0.0",
            "discord_connected": connected,
            "guild_count": len(self.guilds) if connected else 0,
            "uptime_seconds": int(time.time() - self._start_time),
            "latency_ms": round(self.latency * 1000, 1) if connected else None,
        })

    async def close(self):
        logger.info("Shutting down...")
        await self.api_client.close()
        await super().close()


def main():
    config = load_config()
    token = config.get("bot", {}).get("token", "")
    if not token or token.startswith("$"):
        logger.error("DISCORD_BOT_TOKEN not set. Export it: export DISCORD_BOT_TOKEN=your_token")
        sys.exit(1)
    bot = GuaardvarkBot(config)
    loop = asyncio.new_event_loop()

    def handle_signal():
        logger.info("Received shutdown signal")
        loop.create_task(bot.close())

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, handle_signal)

    try:
        loop.run_until_complete(bot.start(token))
    except KeyboardInterrupt:
        loop.run_until_complete(bot.close())
    finally:
        loop.close()


if __name__ == "__main__":
    main()
