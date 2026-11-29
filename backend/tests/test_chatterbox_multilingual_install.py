"""Chatterbox Multilingual is an optional Install: pinned files into a plain
folder, checked against their published sizes and sha256, never a default.

No network, GPU or subprocess: snapshot_download is faked and the weights are
a few bytes each, under a catalog copy that records those bytes.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import pytest

from backend.services import audio_foundry_models as afm
from backend.tests.fixtures.model_files import safetensors_bytes

ROOT = Path(__file__).resolve().parents[1].parent
PLUGIN = ROOT / "plugins" / "audio_foundry"
CATALOG = json.loads((PLUGIN / "backends" / "chatterbox_mtl_files.json").read_text())
MTL = "chatterbox-multilingual"


def _entry(model_id: str = MTL):
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == model_id)


@pytest.fixture(autouse=True)
def _clean_state():
    afm.reset_download_state()
    yield
    afm.reset_download_state()


@pytest.fixture
def small(tmp_path, monkeypatch):
    """REPO_ROOT in tmp_path, and a catalog whose files are a few bytes each."""
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    cat = copy.deepcopy(CATALOG)
    contents = {name: (safetensors_bytes(4) if name.endswith(".safetensors") else f"{name} weights".encode())
                for name in cat["files"]}
    for name, data in contents.items():
        cat["file_details"][name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    real = afm.load_voice_catalog
    monkeypatch.setattr(afm, "load_voice_catalog",
                        lambda rel: cat if rel == afm.CHATTERBOX_MTL_CATALOG else real(rel))
    folder = tmp_path / cat["local_dir"] / "checkpoints"

    def place(corrupt: str | None = None):
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in contents.items():
            (folder / name).write_bytes(b"x" * len(data) if name == corrupt else data)

    return folder, place


def test_the_entry_installs_the_catalogs_files_at_its_revision():
    entry = _entry()
    assert entry["hf_repo"] == CATALOG["hf_repo"]
    assert entry["required_files_catalog"] == afm.CHATTERBOX_MTL_CATALOG
    assert entry["local_weights"] is True and entry["optional"] is True
    assert entry["group"] == "voice" and entry["license"] == "MIT" and not entry["gated"]
    assert entry["allow_patterns"] == CATALOG["files"] == afm.required_hub_files(entry)
    assert entry["probe_file"] in CATALOG["files"]
    assert re.fullmatch(r"[0-9a-f]{40}", CATALOG["hf_revision"])
    total = sum(d["bytes"] for d in CATALOG["file_details"].values())
    assert round(total / 1024**3, 1) == entry["size_gb"]


def test_it_is_never_a_default_and_the_english_model_is_unchanged():
    chatterbox = _entry("chatterbox")
    assert chatterbox["required_files"] == [
        "ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json", "conds.pt"]
    assert "local_weights" not in chatterbox and not chatterbox.get("optional")
    assert MTL not in afm.MUSIC_DEFAULT_ORDER and MTL not in afm.FX_DEFAULT_ORDER


def test_the_row_shows_the_measured_vram(small):
    row = afm._hub_row(_entry())
    assert row["installed"] is False and row["optional"] is True and row["license"] == "MIT"
    assert row["vram_note"] == "Holds on the GPU while loaded: 4.1 GB at peak, measured on a 16 GB card."
    assert set(row["missing_files"]) == set(CATALOG["files"])
    assert row["environment_note"] is None, "a first install needs no reinstall note"


def test_installed_only_with_every_file_whole(small):
    folder, place = small
    place()
    assert afm.missing_parts(MTL) == []
    (folder / "Cangjie5_TC.json").write_bytes(b"{}")
    assert afm.missing_parts(MTL) == ["Cangjie5_TC.json"], "a short JSON is cut off, not installed"


def test_install_downloads_the_pinned_files_into_the_folder(small, monkeypatch):
    folder, place = small
    calls = []
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)

    def fake_snapshot(**kw):
        calls.append(kw)
        place()

    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    with afm._download_lock:
        afm._download_state.update({"epoch": 3, "is_downloading": True})
    afm._run_install(_entry(), 3)

    assert len(calls) == 1
    kw = calls[0]
    assert kw["repo_id"] == CATALOG["hf_repo"] and kw["revision"] == CATALOG["hf_revision"]
    assert kw["local_dir"] == str(folder)
    assert kw["allow_patterns"] == CATALOG["files"]
    assert afm._download_state["status"] == "completed"
    assert afm._hub_row(_entry())["installed"] is True


def test_install_fails_on_a_file_that_does_not_match_its_sha256(small, monkeypatch):
    _, place = small
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download",
                        lambda **kw: place(corrupt="grapheme_mtl_merged_expanded_v1.json"))
    assert afm.checksum_mismatches(_entry()) == []
    with afm._download_lock:
        afm._download_state.update({"epoch": 4, "is_downloading": True})
    afm._run_install(_entry(), 4)
    assert afm._download_state["status"] == "failed"
    assert "grapheme_mtl_merged_expanded_v1.json" in afm._download_state["error"]
    assert "checksum" in afm._download_state["error"]


def test_the_offline_voice_list_carries_the_languages(small):
    _, place = small
    body = afm.chatterbox_multilingual_voices()
    assert body["installed"] is False and body["install"] == {"id": MTL, "name": "Chatterbox Multilingual"}
    assert [row["code"] for row in body["languages"]] == list(CATALOG["languages"])
    assert len(body["languages"]) == 23
    place()
    assert afm.chatterbox_multilingual_voices()["installed"] is True


# ---- installs from before the v3 weights ----------------------------------------------
PINNED_URL = afm._url_requirement("chatterbox-tts")


def _plugin_venv(tmp_path, url):
    """A plugin venv whose chatterbox-tts came from ``url`` (None: from PyPI)."""
    site = tmp_path / "plugin" / "venv" / "lib" / "python3.12" / "site-packages"
    info = site / "chatterbox_tts-0.1.7.dist-info"
    info.mkdir(parents=True)
    (tmp_path / "plugin" / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "plugin" / "venv" / "bin" / "python").write_text("")
    if url:
        (info / "direct_url.json").write_text(json.dumps({"url": url}))


def test_the_package_is_pinned_to_a_commit_archive():
    assert re.fullmatch(r"https://github\.com/resemble-ai/chatterbox/archive/[0-9a-f]{40}\.tar\.gz", PINNED_URL)


def test_an_install_with_the_v2_weights_says_to_install_again(small, tmp_path):
    folder, place = small
    place()
    (folder / "t3_mtl23ls_v3.safetensors").unlink()
    (folder / "t3_mtl23ls_v2.safetensors").write_bytes(b"old weights")
    _plugin_venv(tmp_path, PINNED_URL)
    row = afm._hub_row(_entry())
    assert row["installed"] is False and row["missing_files"] == ["t3_mtl23ls_v3.safetensors"]
    assert row["environment_note"] == (
        "Chatterbox Multilingual has been updated and reads new weights: run Install again "
        "to fetch t3_mtl23ls_v3.safetensors.")


def test_a_venv_with_the_release_package_needs_a_restart(small, tmp_path):
    _, place = small
    place()
    _plugin_venv(tmp_path, None)
    row = afm._hub_row(_entry())
    assert row["installed"] is False
    assert row["missing_files"] == ["chatterbox-tts (pinned build)"]
    assert "restart Audio Foundry" in row["environment_note"]
    # The English model reads the same on either build, so its row does not ask.
    assert afm.stale_venv_build(_entry("chatterbox")) is None


def test_both_at_once_name_the_restart_then_the_install(small, tmp_path):
    folder, place = small
    place()
    (folder / "t3_mtl23ls_v3.safetensors").unlink()
    (folder / "t3_mtl23ls_v2.safetensors").write_bytes(b"old weights")
    _plugin_venv(tmp_path, "https://example.invalid/other.tar.gz")
    note = afm._hub_row(_entry())["environment_note"]
    assert note.index("restart Audio Foundry") < note.index("run Install again")


def test_the_pinned_build_and_the_v3_weights_are_installed(small, tmp_path):
    _, place = small
    place()
    _plugin_venv(tmp_path, PINNED_URL)
    row = afm._hub_row(_entry())
    assert row["installed"] is True and row["environment_note"] is None


# ---- language packs (Hebrew, Russian, Chinese) ---------------------------------------
PACKS = CATALOG["language_packs"]


def test_each_pack_is_an_optional_row_after_the_model_that_needs_it():
    ids = [e["id"] for e in afm.AUDIO_FOUNDRY_MODELS]
    at = ids.index(MTL)
    assert ids[at + 1:at + 1 + len(PACKS)] == list(PACKS)
    for pack_id, pack in PACKS.items():
        row = _entry(pack_id)
        assert row["optional"] is True and row["requires"] == MTL
        assert row["language_pack"] == pack_id and row["pack_catalog"] == afm.CHATTERBOX_MTL_CATALOG
        assert pack["adds"] in row["description"]
        optional = pack_id == "chatterbox-chinese"
        assert ("Optional:" in row["description"]) is optional
        assert row["size_gb"] == round(pack["download_mb"] / 1000, 2)
        assert afm.license_info(row)["name"] == pack["license"]["name"]


@pytest.fixture
def pack_venv(tmp_path, monkeypatch):
    """A plugin venv whose packages are the names in ``present``."""
    present: set[str] = set()
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "plugin_venv_python", lambda: tmp_path / "venv" / "bin" / "python")
    monkeypatch.setattr(afm, "venv_has_package", lambda name: name in present)
    monkeypatch.setattr(afm, "missing_parts", lambda model_id: [] if model_id == MTL else ["x"])
    return present


def test_a_pack_lacks_its_packages_and_files_until_installed(pack_venv):
    hebrew = _entry("chatterbox-hebrew")
    missing = afm._missing_parts_of(hebrew)
    assert missing == ["dicta-onnx", "flatbuffers", "onnxruntime", "dicta-1.0.int8.onnx", "tokenizer.json"]
    pack_venv.update({"silero-stress"})
    assert afm._missing_parts_of(_entry("chatterbox-russian")) == []


def _zip_bytes(members: dict) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def served(monkeypatch):
    """urlopen answering from a dict of url -> bytes, recording what was asked for."""
    import io
    import urllib.request

    pages, asked = {}, []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    def urlopen(url, timeout=None):
        asked.append(url)
        return Resp(pages[url])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return pages, asked


def _small_chinese_pack(monkeypatch, archive: bytes, unpacked: dict):
    cat = copy.deepcopy(CATALOG)
    spec = cat["language_packs"]["chatterbox-chinese"]["files"]["spacy_ontonotes.zip"]
    spec.update(bytes=len(archive), sha256=hashlib.sha256(archive).hexdigest(),
                unpacked={k: len(v) for k, v in unpacked.items()})
    real = afm.load_voice_catalog
    monkeypatch.setattr(afm, "load_voice_catalog",
                        lambda rel: cat if rel == afm.CHATTERBOX_MTL_CATALOG else real(rel))
    return spec


def test_pack_install_runs_pip_then_fetches_checks_and_unpacks_its_files(pack_venv, served, monkeypatch, tmp_path):
    pages, asked = served
    unpacked = {"features.msgpack": b"features", "weights.npz": b"weights!"}
    archive = _zip_bytes(unpacked)
    spec = _small_chinese_pack(monkeypatch, archive, unpacked)
    pages[spec["url"]] = archive
    pips = []
    monkeypatch.setattr(afm, "pip_install_requirements_into_plugin_venv",
                        lambda req: pips.append(req.name) or pack_venv.add("spacy-pkuseg"))
    entry = _entry("chatterbox-chinese")
    with afm._download_lock:
        afm._download_state.update({"epoch": 7, "is_downloading": True})
    afm._run_install(entry, 7)

    assert afm._download_state["status"] == "completed", afm._download_state["error"]
    assert pips == ["chatterbox-chinese.txt"] and asked == [spec["url"]]
    folder = tmp_path / CATALOG["language_packs"]["chatterbox-chinese"]["local_dir"]
    assert (folder / "spacy_ontonotes" / "weights.npz").read_bytes() == b"weights!"
    assert not (folder / "spacy_ontonotes.zip").exists(), "the archive goes once unpacked"
    assert afm._missing_parts_of(entry) == []


def test_pack_install_keeps_nothing_that_fails_its_checksum(pack_venv, served, monkeypatch, tmp_path):
    pages, _ = served
    unpacked = {"features.msgpack": b"features", "weights.npz": b"weights!"}
    archive = _zip_bytes(unpacked)
    spec = _small_chinese_pack(monkeypatch, archive, unpacked)
    pages[spec["url"]] = archive[:-1] + b"X"
    pack_venv.add("spacy-pkuseg")
    with afm._download_lock:
        afm._download_state.update({"epoch": 8, "is_downloading": True})
    afm._run_install(_entry("chatterbox-chinese"), 8)

    assert afm._download_state["status"] == "failed"
    assert "checksum" in afm._download_state["error"]
    folder = tmp_path / CATALOG["language_packs"]["chatterbox-chinese"]["local_dir"]
    assert not folder.exists() or not any(folder.rglob("*.*")), "no partial file under any name"


def test_a_pack_waits_for_the_model_it_belongs_to(monkeypatch):
    monkeypatch.setattr(afm, "missing_parts",
                        lambda model_id: ["ve.pt"] if model_id in (MTL, "chatterbox-hebrew") else [])
    body, status = afm.start_download("chatterbox-hebrew")
    assert status == 400 and body["needs_install"] == MTL


def test_the_offline_voice_list_marks_pack_languages_unavailable(pack_venv):
    rows = {r["code"]: r for r in afm.chatterbox_multilingual_voices()["languages"]}
    assert rows["he"]["available"] is False and rows["he"]["pack"]["name"] == "Chatterbox Hebrew"
    assert rows["de"]["available"] is True and rows["de"]["pack"] is None
    assert rows["zh"]["available"] is True and rows["zh"]["pack"]["required"] is False
    pack_venv.add("silero-stress")
    rows = {r["code"]: r for r in afm.chatterbox_multilingual_voices()["languages"]}
    assert rows["ru"]["available"] is True
