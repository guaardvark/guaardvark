import base64
import hashlib
import ssl

import aiohttp
import pytest
from aiohttp import web

from gvremote import config, tls
from gvremote.machine_key import MachineKey
from gvremote.proxy import Proxy
from gvremote.store import Store


@pytest.fixture
def cfg(tmp_path):
    return config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path / "data")})


def test_certificate_is_made_once_and_the_key_is_private(cfg):
    _, first = tls.ensure(cfg)
    key = cfg.data_dir / "tls" / "key.pem"
    cert = cfg.data_dir / "tls" / "cert.pem"
    assert key.stat().st_mode & 0o777 == 0o600
    assert (cfg.data_dir / "tls").stat().st_mode & 0o777 == 0o700
    made = cert.read_bytes()
    _, again = tls.ensure(cfg)
    assert again == first and cert.read_bytes() == made
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    assert first == base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")
    assert len(first) == 43 and "=" not in first


def test_the_certificate_lasts_for_years(cfg):
    from cryptography import x509
    tls.ensure(cfg)
    cert = x509.load_pem_x509_certificate((cfg.data_dir / "tls" / "cert.pem").read_bytes())
    assert (cert.not_valid_after_utc - cert.not_valid_before_utc).days > 365 * 15


def test_deleting_the_files_makes_a_different_certificate(cfg):
    _, first = tls.ensure(cfg)
    for name in ("cert.pem", "key.pem"):
        (cfg.data_dir / "tls" / name).unlink()
    _, second = tls.ensure(cfg)
    assert second != first


@pytest.mark.asyncio
async def test_the_home_network_listener_speaks_only_tls_and_shows_that_certificate(cfg, tmp_path):
    context, fingerprint = tls.ensure(cfg)
    proxy = Proxy(Store(tmp_path / "state.json"), MachineKey(None, {}), "http://127.0.0.1:1")
    runner = web.AppRunner(proxy.app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=context)
    await site.start()
    port = runner.addresses[0][1]
    digest = base64.urlsafe_b64decode(fingerprint + "=")
    try:
        async with aiohttp.ClientSession() as session:
            # A client that pins the fingerprint from the QR gets through to the proxy's own refusal.
            async with session.get(f"https://127.0.0.1:{port}/api/version", ssl=aiohttp.Fingerprint(digest)) as r:
                assert r.status == 401 and (await r.json())["code"] == "phone_not_paired"
            # One that pins anything else stops at the handshake.
            with pytest.raises(aiohttp.ServerFingerprintMismatch):
                await session.get(f"https://127.0.0.1:{port}/api/version", ssl=aiohttp.Fingerprint(bytes(32)))
            # The system's authorities do not vouch for it.
            with pytest.raises(aiohttp.ClientConnectorCertificateError):
                await session.get(f"https://127.0.0.1:{port}/api/version")
            # Plain http gets no answer from the proxy.
            with pytest.raises(aiohttp.ClientError):
                async with session.get(f"http://127.0.0.1:{port}/api/version") as r:
                    assert r.status >= 400 and "phone_not_paired" not in await r.text()
                    raise aiohttp.ClientError("answered, but not by the proxy")
    finally:
        await runner.cleanup()
