import json

import pytest

from gvremote import store as store_mod
from gvremote.store import PairingError, Store


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return Store(tmp_path / "state.json", clock=clock)


def test_code_is_spent_by_the_first_phone(store):
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Galaxy S22", "10.42.0.7")
    assert phone.name == "Galaxy S22" and token.startswith("gvp_")
    with pytest.raises(PairingError) as e:
        store.redeem(code, "Second phone", "10.42.0.8")
    assert e.value.code == "code_used"
    assert len(store.phones()) == 1


def test_code_expires_after_five_minutes(store, clock):
    code, expires_at = store.new_code()
    assert expires_at == clock.now + 300
    clock.now += 299
    assert store.code_status(code)["state"] == "open"
    clock.now += 1
    assert store.code_status(code)["state"] == "expired"
    with pytest.raises(PairingError) as e:
        store.redeem(code, "Phone", "10.42.0.7")
    assert e.value.code == "code_expired"
    assert store.phones() == []


def test_a_new_code_cancels_the_one_before(store):
    first, _ = store.new_code()
    second, _ = store.new_code()
    with pytest.raises(PairingError) as e:
        store.redeem(first, "Phone", "10.42.0.7")
    assert e.value.code == "code_expired"
    store.redeem(second, "Phone", "10.42.0.7")


def test_hiding_the_code_cancels_it(store):
    code, _ = store.new_code()
    store.cancel_codes()
    with pytest.raises(PairingError):
        store.redeem(code, "Phone", "10.42.0.7")


@pytest.mark.parametrize("bad", ["nope", "", None, 12, {"a": 1}])
def test_wrong_code_is_refused(store, bad):
    store.new_code()
    with pytest.raises(PairingError) as e:
        store.redeem(bad, "Phone", "10.42.0.7")
    assert e.value.code == "code_unknown"


def test_wrong_codes_are_rate_limited_per_address(store, clock):
    code, _ = store.new_code()
    for _ in range(store_mod.ATTEMPTS_PER_ADDRESS):
        with pytest.raises(PairingError):
            store.redeem("guess", "x", "10.42.0.66")
    with pytest.raises(PairingError) as e:
        store.redeem(code, "x", "10.42.0.66")
    assert e.value.code == "too_many_attempts" and e.value.status == 429
    # Another address is not held back by it, and the window passes.
    store.redeem(code, "Phone", "10.42.0.7")
    clock.now += store_mod.ATTEMPT_WINDOW_SECONDS + 1
    with pytest.raises(PairingError) as e:
        store.redeem("guess", "x", "10.42.0.66")
    assert e.value.code == "code_unknown"


def test_wrong_codes_are_rate_limited_overall(store):
    code, _ = store.new_code()
    for i in range(store_mod.ATTEMPTS_TOTAL):
        with pytest.raises(PairingError):
            store.redeem("guess", "x", f"10.42.1.{i}")
    with pytest.raises(PairingError) as e:
        store.redeem(code, "x", "10.42.0.7")
    assert e.value.code == "too_many_attempts"


def test_only_a_digest_of_the_token_is_stored(store, tmp_path):
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Phone", "10.42.0.7")
    raw = (tmp_path / "state.json").read_text()
    assert token not in raw and token[4:] not in raw
    saved = json.loads(raw)["phones"][0]
    assert len(saved["token_sha256"]) == 64 and saved["id"] == phone.id
    assert (tmp_path / "state.json").stat().st_mode & 0o777 == 0o600
    assert "token_sha256" not in phone.public()


def test_token_survives_a_restart_and_revoke_ends_it(store, tmp_path, clock):
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Phone", "10.42.0.7")
    reopened = Store(tmp_path / "state.json", clock=clock)
    assert reopened.phone_for(token).id == phone.id
    assert reopened.revoke(phone.id) is True
    assert reopened.phone_for(token) is None
    assert reopened.revoke(phone.id) is False
    assert Store(tmp_path / "state.json").phone_for(token) is None


@pytest.mark.parametrize("bad", [None, "", "gvp_", "gvp_wrong", "some-machine-key", 5])
def test_unknown_tokens_match_no_phone(store, bad):
    code, _ = store.new_code()
    store.redeem(code, "Phone", "10.42.0.7")
    assert store.phone_for(bad) is None


def test_last_seen_is_recorded(store, clock):
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Phone", "10.42.0.7")
    clock.now += 60
    store.phone_for(token, "100.64.0.9")
    assert phone.last_seen_at == clock.now and phone.last_address == "100.64.0.9"


def test_device_name_is_cleaned(store):
    code, _ = store.new_code()
    phone, _ = store.redeem(code, "  My\n\tphone \x00" + "x" * 200, "10.42.0.7")
    assert phone.name.startswith("My phone") and len(phone.name) <= 60
    code, _ = store.new_code()
    phone, _ = store.redeem(code, None, "10.42.0.7")
    assert phone.name == "Phone"
