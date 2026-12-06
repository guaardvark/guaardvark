"""What the page at the machine is told about phones, the away-address code, updates and logs."""
import asyncio
import hashlib
import hmac
import json

import pytest

from gvremote import config, install, pairing, socketio
from gvremote.store import Store, proof_id_of


def _pair(store, name="Phone", fingerprint=None):
    code, _ = store.new_code()
    return store.redeem(code, name, "192.168.1.20", fingerprint=fingerprint)


def test_a_phone_keeps_the_fingerprint_it_was_paired_with(tmp_path):
    store = Store(tmp_path / "state.json")
    phone, _ = _pair(store, fingerprint="cert-one")
    assert Store(tmp_path / "state.json").phones()[0].fingerprint == "cert-one"
    assert "token_sha256" not in phone.public()


def test_phones_from_before_fingerprints_were_kept_take_the_current_one(tmp_path):
    store = Store(tmp_path / "state.json")
    old, _ = _pair(store)
    kept, _ = _pair(store, fingerprint="cert-one")
    assert store.adopt_fingerprint("cert-two") == 1
    assert (old.fingerprint, kept.fingerprint) == ("cert-two", "cert-one")
    assert store.adopt_fingerprint(None) == 0


def test_seen_moves_last_seen_without_a_request(tmp_path):
    now = [1000.0]
    store = Store(tmp_path / "state.json", clock=lambda: now[0])
    phone, _ = _pair(store)
    now[0] = 1090.0
    store.seen(phone)
    assert phone.last_seen_at == 1090.0
    store.flush_seen()
    assert Store(tmp_path / "state.json").phones()[0].last_seen_at == 1090.0


def test_the_proof_key_is_found_from_what_the_phone_can_derive(tmp_path):
    store = Store(tmp_path / "state.json")
    phone, token = _pair(store)
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert store.token_digest_for(proof_id_of(digest)) == phone.token_sha256 == digest
    assert store.token_digest_for(digest) is None
    assert store.token_digest_for(phone.id) is None
    assert store.token_digest_for(None) is None


def test_the_away_code_carries_no_pairing_code():
    text = pairing.away_payload("den pc", "https://den.tail1234.ts.net", "abc_-123")
    assert text == "guaardvark://away?v=1&n=den%20pc&r=https://den.tail1234.ts.net&f=abc_-123"
    assert "c=" not in text
    assert pairing.away_payload("m", "https://m.ts.net").endswith("r=https://m.ts.net")


@pytest.mark.parametrize("frame,count", [
    ('451-["upload",{"_placeholder":true,"num":0}]', 1), ('4512-/chat,3["e"]', 12), ('461-[{}]', 1),
    ('42["chat:send",{}]', 0), ("2", 0), ("45-[]", 0), ("45x-[]", 0),
])
def test_attachments_announced_by_a_frame(frame, count):
    assert socketio.attachments(frame) == count


def test_the_attachments_of_a_held_event_are_dropped_with_it():
    async def none_pending(_session):
        return None

    held_event = '451-["chat:send",{"options":{"direct_tool":"execute_python"},"file":{"_placeholder":true,"num":0}}]'
    chunk = '451-["voice:stream_chunk",{"_placeholder":true,"num":0}]'
    body = socketio.SEPARATOR.join(['42["chat:join",{}]', held_event, "bQUJD", chunk, "bREVG"])
    text, held = asyncio.run(socketio.filter_payload(body, none_pending))
    assert [event for _why, event, _ns in held] == ["chat:send"]
    assert text.split(socketio.SEPARATOR) == ['42["chat:join",{}]', chunk, "bREVG"]


def test_an_event_between_a_held_event_and_its_attachment_does_not_release_it():
    """A later event must not cancel attachments the held event still owes."""
    async def none_pending(_session):
        return None

    held_two = '452-["chat:send",{"options":{"direct_tool":"execute_python"}}]'
    intervening = '42["agent:step_confirm",{"step":1}]'
    body = socketio.SEPARATOR.join([held_two, "bONE", intervening, "bTWO"])
    text, held = asyncio.run(socketio.filter_payload(body, none_pending))
    assert [event for _why, event, _ns in held] == ["chat:send", "agent:step_confirm"]
    assert text == ""


def test_a_binary_frame_no_event_announced_is_not_passed_on_over_long_polling():
    async def none_pending(_session):
        return None

    text, held = asyncio.run(socketio.filter_payload(socketio.SEPARATOR.join(['42["chat:join",{}]', "bQUJD"]), none_pending))
    assert (text, held) == ('42["chat:join",{}]', [])


def test_attachments_are_counted_across_the_requests_of_one_long_polling_session():
    """Engine.IO may send an event and its attachments in separate POSTs."""
    async def none_pending(_session):
        return None

    owed = socketio.Owed()
    held_event = '451-["chat:send",{"options":{"direct_tool":"execute_python"}}]'
    kept_event = '451-["voice:stream_chunk",{"_placeholder":true,"num":0}]'
    assert asyncio.run(socketio.filter_payload(held_event, none_pending, owed))[0] == ""
    assert asyncio.run(socketio.filter_payload("bHELD", none_pending, owed)) == ("", [])
    assert asyncio.run(socketio.filter_payload(kept_event, none_pending, owed))[0] == kept_event
    assert asyncio.run(socketio.filter_payload("bKEPT", none_pending, owed)) == ("bKEPT", [])
    assert asyncio.run(socketio.filter_payload("bEXTRA", none_pending, owed)) == ("", [])


def test_a_log_over_the_limit_is_set_aside(tmp_path):
    log = tmp_path / "tailscaled.log"
    log.write_bytes(b"x" * 50)
    assert config.rotate_log(log, limit=100) is False
    log.write_bytes(b"x" * 150)
    assert config.rotate_log(log, limit=100) is True
    assert not log.exists() and (tmp_path / "tailscaled.log.1").stat().st_size == 150
    assert config.rotate_log(tmp_path / "missing.log") is False


def test_update_downloads_nothing_when_the_installed_version_is_current(tmp_path, monkeypatch):
    cfg = config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path)})
    cfg.bin_dir.mkdir(parents=True)
    for name in install.BINARIES:
        (cfg.bin_dir / name).write_bytes(b"")
    (cfg.bin_dir / "version.json").write_text(json.dumps({"version": "1.2.3"}))
    asked = []

    def fake_get(url):
        asked.append(url)
        return json.dumps({"Tarballs": {"amd64": "tailscale_1.2.3_amd64.tgz"}, "TarballsVersion": "1.2.3"}).encode()

    monkeypatch.setattr(install, "_get", fake_get)
    monkeypatch.setattr(install, "platform_arch", lambda: "amd64")
    said = []
    assert install.install(cfg, said.append, only_newer=True) == "1.2.3"
    assert asked == [install.INDEX_URL]
    assert "Nothing to update" in said[-1]


def test_the_proof_is_an_hmac_only_the_pairing_can_make(tmp_path):
    store = Store(tmp_path / "state.json")
    _phone, token = _pair(store)
    digest = hashlib.sha256(token.encode()).hexdigest()
    key = store.token_digest_for(proof_id_of(digest))
    assert hmac.new(key.encode("ascii"), b"n" * 32, hashlib.sha256).hexdigest() == \
        hmac.new(digest.encode("ascii"), b"n" * 32, hashlib.sha256).hexdigest()
