"""Runs the phone proxy and the at-the-machine page in one process.

    python -m gvremote.server

It follows Guaardvark's Network Access while it runs (network_access.py): the
proxy's doors open and close with it, and tailscaled is stopped below Internet
and brought back, if the person had turned it on, when Internet returns.
"""
from __future__ import annotations

import asyncio
import logging
import signal

from aiohttp import web

from . import config, route_audit, tls
from .admin import Admin
from .machine_key import MachineKey
from .network_access import INTERNET, NetworkAccess, follow
from .proxy import Proxy
from .store import Store
from .tailscale import Tailscale

logger = logging.getLogger("gvremote")
_FLUSH_SECONDS = 30


async def _listen_for_page(runner: web.AppRunner, admin: Admin, cfg: config.Config) -> None:
    """Opens the page's own door on the first of cfg.page_hosts that can be bound (config.PAGE_HOSTS
    says why). With none, the page stays on 127.0.0.1, which a userspace tailscaled reaches."""
    for host in cfg.page_hosts:
        if host == "127.0.0.1":
            break
        site = web.TCPSite(runner, host, cfg.admin_port)
        try:
            await site.start()
        except OSError as e:
            await site.stop()
            logger.warning("page: cannot listen on %s port %s (%s)", host, cfg.admin_port, e)
            continue
        admin.page_host = host
        return
    logger.warning("page: listening on 127.0.0.1 only; a tailnet device can reach it while Tailscale "
                   "runs in userspace networking")


async def serve(cfg: config.Config) -> None:
    config.ensure_data_dir(cfg)
    store = Store(cfg.state_file)
    ts = Tailscale(cfg)
    network = NetworkAccess(cfg.backend_url)
    others = route_audit.extensions(cfg.guaardvark_root)
    proxy = Proxy(store, MachineKey(cfg.guaardvark_root), cfg.backend_url,
                  network=network, tailnet_port=cfg.loopback_port, extensions=others)
    admin = Admin(cfg, store, ts, proxy)

    proxy_runner = web.AppRunner(proxy.app(), access_log=None)
    await proxy_runner.setup()
    await web.TCPSite(proxy_runner, "127.0.0.1", cfg.loopback_port).start()
    if cfg.lan:
        try:
            context, admin.fingerprint = tls.ensure(cfg)
            store.adopt_fingerprint(admin.fingerprint)
            await web.TCPSite(proxy_runner, "0.0.0.0", cfg.proxy_port, ssl_context=context).start()
        except (ImportError, OSError, ValueError) as e:
            # Without a certificate there is no home-network listener at all: never plain HTTP.
            logger.error("no home-network listener: the certificate could not be made or loaded (%s)", e)
    admin_runner = web.AppRunner(admin.app(), access_log=None)
    await admin_runner.setup()
    await web.TCPSite(admin_runner, "127.0.0.1", cfg.admin_port).start()
    await _listen_for_page(admin_runner, admin, cfg)
    runners = [proxy_runner, admin_runner]
    logger.info("phone proxy: https on 0.0.0.0:%s (%s), http on 127.0.0.1:%s; page on %s",
                cfg.proxy_port, "on" if admin.fingerprint else "off", cfg.loopback_port, admin.page_url)

    loop = asyncio.get_running_loop()

    async def on_network_change(old, new) -> None:
        closed = await proxy.apply_network_access()
        if closed:
            logger.info("Network Access is %s: closed %d live phone connection(s)", new, closed)
        if network.allows(INTERNET):
            # Brings tailscaled back only when the person had turned it on.
            await loop.run_in_executor(None, ts.restore)
        elif await loop.run_in_executor(None, ts.running):
            logger.info("Network Access is %s: stopping Tailscale until it is Internet", new)
            await loop.run_in_executor(None, lambda: ts.stop(forget=False))
        admin.forget_summary()

    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    # tailscaled is not restored here any more: the first read of the mode does it, when it allows.
    follower = asyncio.ensure_future(follow(network, on_network_change, stop))
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), _FLUSH_SECONDS)
        except asyncio.TimeoutError:
            store.flush_seen()
    store.flush_seen()
    await follower
    await network.close()
    await loop.run_in_executor(None, lambda: ts.stop(forget=False))
    for runner in runners:
        await runner.cleanup()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(serve(config.load()))


if __name__ == "__main__":
    main()
