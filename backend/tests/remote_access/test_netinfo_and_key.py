import pytest

from gvremote import netinfo
from gvremote.machine_key import MachineKey
from gvremote.tailscale import device_hostname


@pytest.mark.parametrize("address,expected", [
    ("127.0.0.1", True), ("::1", True), ("10.42.0.7", True), ("192.168.1.20", True), ("172.16.5.5", True),
    ("169.254.3.3", True), ("::ffff:10.0.0.2", True), ("fe80::1%wlan0", True),
    ("8.8.8.8", False), ("100.64.0.9", False), ("2001:4860:4860::8888", False), ("", False), (None, False),
])
def test_local_network(address, expected):
    assert netinfo.is_local_network(address) is expected


def test_machine_key_follows_the_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=1\nGUAARDVARK_API_KEY=first\n")
    key = MachineKey(tmp_path, {})
    assert key.get() == "first"
    env.write_text('OTHER=1\nexport GUAARDVARK_API_KEY="second key"\n')
    assert key.get() == "second key"
    env.write_text("OTHER=1\n")
    assert key.get() == ""


def test_machine_key_without_a_guaardvark_folder_uses_the_environment():
    assert MachineKey(None, {"GUAARDVARK_API_KEY": " k "}).get() == "k"
    assert MachineKey(None, {}).get() == ""


@pytest.mark.parametrize("name,label", [("spare box", "spare-box"), ("Kim's_PC!", "kim-s-pc"), ("", "guaardvark"), ("---", "guaardvark")])
def test_device_hostname(name, label):
    assert device_hostname(name) == label
