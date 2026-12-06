import hashlib
import io
import json
import tarfile

import pytest

from gvremote import config, install


def _archive(extra=()):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("tailscale_9.9.9_amd64/tailscale", b"#!cli"), ("tailscale_9.9.9_amd64/tailscaled", b"#!daemon"),
                           ("tailscale_9.9.9_amd64/systemd/tailscaled.service", b"unit"), *extra):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def cfg(tmp_path):
    return config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path / "data")})


def _serve(monkeypatch, archive, checksum):
    urls = []

    def get(url):
        urls.append(url)
        if url.endswith("?mode=json"):
            return json.dumps({"Tarballs": {"amd64": "tailscale_9.9.9_amd64.tgz"}, "TarballsVersion": "9.9.9"}).encode()
        return checksum.encode() if url.endswith(".sha256") else archive

    monkeypatch.setattr(install, "_get", get)
    monkeypatch.setattr(install, "platform_arch", lambda: "amd64")
    return urls


def test_install_verifies_then_unpacks_only_the_two_programs(cfg, monkeypatch):
    archive = _archive(extra=[("../../escape", b"x")])
    urls = _serve(monkeypatch, archive, hashlib.sha256(archive).hexdigest() + "\n")
    assert install.install(cfg, lambda line: None) == "9.9.9"
    assert sorted(p.name for p in cfg.bin_dir.iterdir()) == ["tailscale", "tailscaled", "version.json"]
    assert (cfg.bin_dir / "tailscaled").read_bytes() == b"#!daemon"
    assert (cfg.bin_dir / "tailscale").stat().st_mode & 0o111
    assert install.installed_version(cfg) == "9.9.9"
    assert not (cfg.data_dir.parent / "escape").exists()
    assert all(u.startswith("https://pkgs.tailscale.com/stable/") for u in urls)


def test_a_wrong_checksum_installs_nothing(cfg, monkeypatch):
    _serve(monkeypatch, _archive(), "0" * 64)
    with pytest.raises(install.InstallError, match="Checksum mismatch"):
        install.install(cfg, lambda line: None)
    assert install.installed_version(cfg) is None and not cfg.bin_dir.exists()


def test_downloads_only_come_from_tailscale():
    with pytest.raises(install.InstallError):
        install._get("https://example.com/tailscale.tgz")


def test_other_systems_get_a_plain_answer(monkeypatch):
    monkeypatch.setattr(install.platform, "system", lambda: "Darwin")
    with pytest.raises(install.InstallError, match="tailscale.com/download"):
        install.platform_arch()
