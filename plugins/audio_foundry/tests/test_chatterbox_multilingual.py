"""Chatterbox Multilingual: routing by language, refusal before it is installed,
the same consent gate as the English model, and its pinned manifest.

No torch, chatterbox package, network or GPU: the models are stand-ins and the
weights folder is a temporary directory.
"""
from __future__ import annotations

import json
import re
import sys
import types
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends import voice_gen_chatterbox_mtl as mtl  # noqa: E402
from backends.base import AudioBackend, GenerationResult  # noqa: E402
from backends.hub_weights import WeightsNotInstalled  # noqa: E402
from backends.voice_gen import AUTO, MULTILINGUAL, VoiceGenBackend, route  # noqa: E402

CATALOG = json.loads((PLUGIN_ROOT / "backends" / "chatterbox_mtl_files.json").read_text())
# chatterbox-tts at the pinned commit, chatterbox/mtl_tts.py SUPPORTED_LANGUAGES.
UPSTREAM_LANGUAGES = {
    "ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja",
    "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh",
}
# What ChatterboxMultilingualTTS.from_local opens with t3_model="v3", and the Cangjie
# table its tokenizer reads.
LOADER_FILES = {
    "ve.pt", "t3_mtl23ls_v3.safetensors", "s3gen.pt",
    "grapheme_mtl_merged_expanded_v1.json", "conds.pt", "Cangjie5_TC.json",
}


# ---- manifest ------------------------------------------------------------------------
def test_manifest_pins_a_revision_and_the_files_the_loader_reads():
    assert CATALOG["hf_repo"] == "ResembleAI/chatterbox"
    assert re.fullmatch(r"[0-9a-f]{40}", CATALOG["hf_revision"])
    assert set(CATALOG["files"]) == LOADER_FILES
    assert CATALOG["local_dir"].startswith("data/models/")


def test_every_file_has_its_published_size_and_hash():
    details = CATALOG["file_details"]
    assert list(details) == CATALOG["files"]
    # Install checks every file against these (backend/services/audio_foundry_models.py).
    assert CATALOG["verify_published_files"] is True
    for name, d in details.items():
        assert isinstance(d["bytes"], int) and d["bytes"] > 0, name
        assert re.fullmatch(r"[0-9a-f]{64}", d["sha256"]), name
    assert sum(d["bytes"] for d in details.values()) == 3_208_951_924
    # The v3 weights, as the Hugging Face API lists them at the pinned revision.
    assert details["t3_mtl23ls_v3.safetensors"] == {
        "bytes": 2_143_989_928,
        "sha256": "5abca8321ede76f8e61f1cc0d19aea6c946b28871017ce8726f8a69203f05953",
    }


def test_the_loader_is_told_to_read_v3_and_v2_is_only_a_leftover():
    assert CATALOG["t3_model"] == "v3"
    assert CATALOG["t3_model_measured"].startswith("2026-")
    assert "t3_mtl23ls_v2.safetensors" not in CATALOG["files"]
    assert set(CATALOG["superseded_files"]) == {"t3_mtl23ls_v2.safetensors"}
    try:
        from chatterbox.mtl_tts import MULTILINGUAL_T3_MODELS
    except Exception:  # noqa: BLE001 - the package is in the plugin venv only
        return
    assert MULTILINGUAL_T3_MODELS[CATALOG["t3_model"]] in CATALOG["files"]


def test_languages_are_upstreams_23():
    assert set(CATALOG["languages"]) == UPSTREAM_LANGUAGES
    try:
        from chatterbox.mtl_tts import SUPPORTED_LANGUAGES
    except Exception:  # noqa: BLE001 - the package is in the plugin venv only
        return
    assert set(SUPPORTED_LANGUAGES) == UPSTREAM_LANGUAGES


def test_memory_need_is_declared_with_its_basis():
    vram = CATALOG["vram"]
    assert isinstance(vram["reserve_mb"], int) and vram["reserve_mb"] > 0
    assert vram["reserve_mb"] == 4132 and vram["measured"] == "2026-11-29"
    assert "nvidia-smi" in vram["method"] and "pending" not in vram
    assert mtl.ChatterboxMultilingualBackend.vram_mb_estimate == vram["reserve_mb"]
    ram = CATALOG["ram"]
    assert ram["cpu_peak_mb"] > 0 and ram["measured"] and ram["method"]


# ---- routing -------------------------------------------------------------------------
@pytest.mark.parametrize("params,engine", [
    ({}, AUTO),
    ({"language": "en"}, AUTO),
    ({"language": "de"}, MULTILINGUAL),
    ({"language": "DE"}, MULTILINGUAL),
    ({"chatterbox_model": "multilingual"}, MULTILINGUAL),
    ({"backend": "chatterbox"}, "chatterbox"),
    ({"backend": "chatterbox", "language": "en"}, "chatterbox"),
    ({"backend": "chatterbox", "language": "fr"}, MULTILINGUAL),
    ({"reference_clip_path": "/r/me.wav", "language": "ja"}, MULTILINGUAL),
    ({"reference_clip_path": "/r/me.wav"}, "chatterbox"),
    ({"voice_id": "af_heart"}, "kokoro"),
    ({"backend": "kokoro", "language": "de"}, "kokoro"),
])
def test_route_by_language(params, engine):
    assert route(params) == engine


@pytest.mark.parametrize("params", [
    {"language": "xx"},
    {"language": "de", "chatterbox_model": "english"},
])
def test_route_refuses_what_chatterbox_cannot_speak(params):
    with pytest.raises(mtl.UnsupportedLanguage):
        route(params)


class _Inner(AudioBackend):
    def __init__(self, name, vram=1000, error=None):
        self.name, self.vram_mb_estimate, self.error = name, vram, error
        self.loaded, self.seen, self.unloads = False, [], 0

    @property
    def is_loaded(self):
        return self.loaded

    def load(self):
        if self.error:
            raise self.error
        self.loaded = True

    def unload(self):
        self.loaded = False
        self.unloads += 1

    def generate(self, **params):
        self.seen.append(params)
        return GenerationResult(path=Path("/tmp/x.wav"), duration_s=1.0, sample_rate=24000,
                                meta={"backend": self.name})


@pytest.fixture
def facade(tmp_path):
    vg = VoiceGenBackend(output_root=tmp_path)
    vg._chatterbox, vg._kokoro = _Inner("chatterbox", 2000), _Inner("kokoro", 600)
    vg._chatterbox_mtl = _Inner("chatterbox_mtl", 3600)
    return vg


def test_a_language_is_spoken_by_the_multilingual_model(facade):
    facade.generate(text="Hallo", language="de")
    assert facade._chatterbox_mtl.seen and not facade._chatterbox.seen and not facade._kokoro.seen


def test_english_requests_never_touch_the_multilingual_model(facade):
    facade.generate(text="hi", backend="auto")
    facade.generate(text="hi", backend="chatterbox", language="en")
    assert len(facade._chatterbox.seen) == 2 and not facade._chatterbox_mtl.seen


def test_no_kokoro_fallback_for_another_language(facade):
    facade._chatterbox_mtl.error = WeightsNotInstalled("Chatterbox Multilingual is not installed")
    with pytest.raises(WeightsNotInstalled):
        facade.generate(text="Hallo", language="de")
    assert not facade._kokoro.seen


def test_vram_request_is_unchanged_until_the_multilingual_model_is_wanted(facade):
    assert facade.vram_mb_estimate == 2000
    facade.select_for_request({"text": "Hallo", "language": "de"})
    assert facade.vram_mb_estimate == 3600
    facade.select_for_request({"text": "hi"})
    assert facade.vram_mb_estimate == 2000


def test_switching_models_unloads_the_other_and_tells_the_dispatcher(facade):
    facade._chatterbox.loaded = True
    assert facade.select_for_request({"text": "Hallo", "language": "de"}) is True
    assert facade._chatterbox.unloads == 1 and facade.is_loaded is False
    facade.load()
    assert facade._chatterbox_mtl.loaded and not facade._chatterbox.loaded
    # Back to English: the multilingual model makes room.
    assert facade.select_for_request({"text": "hi"}) is True
    assert facade._chatterbox_mtl.loaded is False
    # Nothing to unload: the stock path reports no change, as before.
    assert facade.select_for_request({"text": "hi"}) is False


def test_cold_load_for_a_language_loads_only_the_multilingual_model(facade):
    facade.select_for_request({"text": "Hallo", "language": "de"})
    facade.load()
    assert facade._chatterbox_mtl.loaded and not facade._chatterbox.loaded and not facade._kokoro.loaded


# ---- the model itself ----------------------------------------------------------------
@pytest.fixture
def empty_install(tmp_path, monkeypatch):
    folder = tmp_path / "checkpoints"
    folder.mkdir()
    monkeypatch.setattr(mtl, "checkpoints_dir", lambda: folder)
    return folder


def test_load_refuses_with_the_install_hint_and_fetches_nothing(empty_install):
    backend = mtl.ChatterboxMultilingualBackend(empty_install.parent / "out")
    with pytest.raises(WeightsNotInstalled) as e:
        backend.load()
    assert "Chatterbox Multilingual is not installed" in str(e.value)
    assert "Manage models" in str(e.value)
    assert not backend.is_loaded


def test_an_install_with_the_old_weights_is_told_to_reinstall(empty_install):
    (empty_install / "t3_mtl23ls_v2.safetensors").write_bytes(b"old")
    assert mtl.superseded_weights() == ["t3_mtl23ls_v2.safetensors"]
    backend = mtl.ChatterboxMultilingualBackend(empty_install.parent / "out")
    with pytest.raises(WeightsNotInstalled) as e:
        backend.load()
    assert "run its Install again" in str(e.value) and "Manage models" in str(e.value)


def _fake_package(monkeypatch, from_local):
    """chatterbox.mtl_tts and the tokenizer module, as far as load() reaches."""
    mtl_tts = types.ModuleType("chatterbox.mtl_tts")
    mtl_tts.ChatterboxMultilingualTTS = type("TTS", (), {"from_local": staticmethod(from_local)})
    tok = types.ModuleType("chatterbox.models.tokenizers.tokenizer")
    tok.ChineseCangjieConverter = type("Converter", (), {
        "_load_cangjie_mapping": lambda self, model_dir=None: None,
        "_init_segmenter": lambda self: None})
    for name in ("chatterbox", "chatterbox.models", "chatterbox.models.tokenizers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", mtl_tts)
    monkeypatch.setitem(sys.modules, "chatterbox.models.tokenizers.tokenizer", tok)
    monkeypatch.setattr(mtl, "require_installed", lambda: Path("/weights"))


def test_load_asks_the_package_for_the_v3_weights(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    seen = []

    def from_local(ckpt_dir, device, t3_model=None):
        seen.append((ckpt_dir, t3_model))
        return types.SimpleNamespace(conds="stock")

    _fake_package(monkeypatch, from_local)
    backend = mtl.ChatterboxMultilingualBackend(tmp_path)
    backend.load()
    assert seen == [(Path("/weights"), "v3")] and backend._stock_conds == "stock"


def test_load_refuses_a_package_that_reads_only_v2(tmp_path, monkeypatch):
    """chatterbox-tts 0.1.7 from PyPI: from_local(ckpt_dir, device) and the v2 file."""
    pytest.importorskip("torch")
    _fake_package(monkeypatch, lambda ckpt_dir, device: pytest.fail("loaded on the old package"))
    with pytest.raises(RuntimeError) as e:
        mtl.ChatterboxMultilingualBackend(tmp_path).load()
    assert "too old" in str(e.value) and "Restart Audio Foundry" in str(e.value)


def test_a_short_file_counts_as_missing(empty_install):
    for name in CATALOG["files"]:
        (empty_install / name).write_bytes(b"x")
    assert set(mtl.missing_weights()) >= {"grapheme_mtl_merged_expanded_v1.json", "Cangjie5_TC.json"}


class _Model:
    """ChatterboxMultilingualTTS as far as generate() goes."""

    def __init__(self):
        self.calls = []
        self.conds = object()

    def prepare_conditionals(self, wav_fpath, exaggeration=0.5):
        self.conds = ("clone", wav_fpath)

    def generate(self, text, language_id, audio_prompt_path=None, exaggeration=0.5,
                 cfg_weight=0.5, temperature=0.8, repetition_penalty=2.0, min_p=0.05, top_p=1.0):
        import numpy as np

        self.calls.append({"text": text, "language_id": language_id})
        return np.zeros(2400, dtype="float32")


def test_language_reaches_the_model_and_the_result(tmp_path, monkeypatch):
    backend = mtl.ChatterboxMultilingualBackend(tmp_path / "out")
    backend._model = _Model()
    monkeypatch.setattr(backend, "post_process", lambda path, output_format="wav": path)
    result = backend.generate(text="Guten Morgen.", language="de")
    assert backend._model.calls == [{"text": "Guten Morgen.", "language_id": "de"}]
    assert result.meta["model"] == "multilingual" and result.meta["language"] == "de"
    assert result.meta["backend"] == "chatterbox"


def test_a_clip_without_consent_is_refused_before_generating(tmp_path, monkeypatch):
    """The English model's consent gate, unchanged: ChatterboxBackend._generate."""
    from backends import voice_consent

    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.delenv("GUAARDVARK_UPLOAD_DIR", raising=False)
    refs = tmp_path / "data" / "uploads" / "voice_references"
    refs.mkdir(parents=True)
    clip = refs / "me.wav"
    clip.write_bytes(b"RIFF0000WAVE")
    backend = mtl.ChatterboxMultilingualBackend(tmp_path / "out")
    backend._model = _Model()
    with pytest.raises(voice_consent.ConsentRequired):
        backend.generate(text="Hallo", language="de", reference_clip_path=str(clip))
    assert backend._model.calls == []


def test_chinese_and_japanese_split_on_their_own_sentence_ends(tmp_path):
    backend = mtl.ChatterboxMultilingualBackend(tmp_path, chunk_chars=12)
    chunks = backend._split_for_synthesis("今天天气很好。我们出去散步吧。好的。")
    assert chunks[0] == "今天天气很好。"
    assert "".join(chunks) == "今天天气很好。我们出去散步吧。好的。"


def test_chinese_helpers_read_the_install_and_never_download(tmp_path, monkeypatch):
    """The tokenizer's Cangjie table comes from the installed folder, and pkuseg
    is not started (it would download its model) when the Chinese pack is absent."""
    calls = []

    class Converter:
        def __init__(self, model_dir=None):
            self.word2cj, self.cj2word, self.segmenter = {}, {}, "unset"
            self._load_cangjie_mapping(model_dir)
            self._init_segmenter()

        def _load_cangjie_mapping(self, model_dir=None):
            calls.append("hub download")

        def _init_segmenter(self):
            calls.append("pkuseg download")

    tok = types.ModuleType("chatterbox.models.tokenizers.tokenizer")
    tok.ChineseCangjieConverter = Converter
    for name in ("chatterbox", "chatterbox.models", "chatterbox.models.tokenizers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "chatterbox.models.tokenizers.tokenizer", tok)
    sys.modules["chatterbox.models.tokenizers"].tokenizer = tok
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path / "no-packs")
    (tmp_path / "Cangjie5_TC.json").write_text(json.dumps(["日\ta", "月\tb", "明\tab"]), encoding="utf-8")

    with mtl._local_text_tools():
        converter = Converter(tmp_path)
    assert calls == []
    assert converter.word2cj == {"日": "a", "月": "b", "明": "ab"}
    assert converter.segmenter is None
    Converter(tmp_path)
    assert calls == ["hub download", "pkuseg download"], "the package's own methods are put back"


# ---- the service ---------------------------------------------------------------------
@pytest.fixture
def client(empty_install):
    from fastapi.testclient import TestClient

    from service.app import app

    return TestClient(app, base_url="http://127.0.0.1:8206")


def test_service_refuses_a_language_before_the_install_with_409(client):
    r = client.post("/generate/voice", json={"text": "Hallo", "language": "de"})
    assert r.status_code == 409
    assert "Chatterbox Multilingual" in r.json()["detail"] and "Manage models" in r.json()["detail"]


@pytest.mark.parametrize("payload", [
    {"text": "hi", "language": "xx"},
    {"text": "hi", "language": "de", "chatterbox_model": "english"},
    {"text": "hi", "language": "de", "backend": "kokoro"},
    {"text": "hi", "language": "de", "voice_id": "af_heart"},
])
def test_service_refuses_a_language_it_cannot_honour_with_400(client, payload):
    assert client.post("/generate/voice", json=payload).status_code == 400


def test_service_lists_the_languages_and_the_install(client):
    body = client.get("/voices").json()["chatterbox"]["multilingual"]
    assert body["installed"] is False and body["install"]["id"] == "chatterbox-multilingual"
    assert [row["code"] for row in body["languages"]] == list(CATALOG["languages"])
    german = next(row for row in body["languages"] if row["code"] == "de")
    assert german["label"] == "German" and german["preprocessor_installed"] is None


# ---- language packs ------------------------------------------------------------------
from backends import chatterbox_language_packs as packs  # noqa: E402

PACK_LANGUAGES = {"he": "chatterbox-hebrew", "ru": "chatterbox-russian", "zh": "chatterbox-chinese"}


def _place_pack(root: Path, pack_id: str) -> None:
    """The pack's files at their published sizes (sparse), under ``root``."""
    for _, (path, size) in packs.pack_files(packs.packs()[pack_id], root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            fh.truncate(size)


@pytest.fixture
def modules(monkeypatch):
    """Which pack modules count as importable; none until a test adds them."""
    present: set[str] = set()
    real = packs.importlib.util.find_spec
    monkeypatch.setattr(packs.importlib.util, "find_spec",
                        lambda name, *a: object() if name in present else (
                            None if any(name in p["modules"] for p in packs.packs().values()) else real(name, *a)))
    return present


def test_hebrew_russian_and_chinese_each_name_their_pack():
    assert {code: e.get("pack") for code, e in CATALOG["languages"].items() if e.get("pack")} == PACK_LANGUAGES
    assert set(CATALOG["language_packs"]) == set(PACK_LANGUAGES.values())


@pytest.mark.parametrize("pack_id", sorted(PACK_LANGUAGES.values()))
def test_each_pack_is_a_hash_pinned_requirements_file_and_checked_files(pack_id):
    pack = CATALOG["language_packs"][pack_id]
    assert pack["name"] and pack["language"] and pack["adds"] and pack["download_mb"] > 0
    assert pack["local_dir"].startswith("data/models/chatterbox-multilingual/")
    text = (PLUGIN_ROOT / pack["requirements"]).read_text()
    pinned = re.findall(r"^([A-Za-z0-9_.-]+)==[^\s]+ \\$", text, re.M)
    assert sorted(pinned) == sorted(pack["packages"])
    for block in re.split(r"\n(?=[A-Za-z])", text.split("\n", 1)[1]):
        if block.strip() and not block.startswith("#"):
            assert "--hash=sha256:" in block, block.splitlines()[0]
    for name, spec in pack["files"].items():
        assert spec["url"].startswith("https://"), name
        assert isinstance(spec["bytes"], int) and spec["bytes"] > 0
        assert re.fullmatch(r"[0-9a-f]{64}", spec["sha256"]), name
    if pack["files"]:
        assert pack["file_details_source"]
    assert pack["license"]["name"]
    assert pack["measured"], "a pack is offered on the strength of a measurement"


def test_only_a_language_whose_pack_measured_better_waits_for_it():
    required = {code for code, e in CATALOG["languages"].items() if e.get("pack") and e.get("pack_required", True)}
    assert required == {"he", "ru"}
    for code, e in CATALOG["languages"].items():
        if e.get("pack_required") is False:
            assert "No measurable difference" in CATALOG["language_packs"][e["pack"]]["measured"]
    mtl.require_language("zh")


def test_a_pack_language_is_refused_until_its_pack_is_installed(tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    with pytest.raises(mtl.LanguagePackMissing) as e:
        mtl.require_language("he")
    msg = str(e.value)
    assert "Chatterbox Hebrew" in msg and "vowel marks" in msg and "Manage models" in msg
    assert isinstance(e.value, WeightsNotInstalled)
    mtl.require_language("de")
    mtl.require_language(None)

    modules.update({"dicta_onnx", "onnxruntime"})
    assert mtl.pack_missing("he") == ["dicta-1.0.int8.onnx", "tokenizer.json"]
    _place_pack(tmp_path, "chatterbox-hebrew")
    assert mtl.pack_missing("he") == []
    mtl.require_language("he")


def test_a_pack_file_of_the_wrong_size_is_missing(tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    modules.add("spacy_pkuseg")
    _place_pack(tmp_path, "chatterbox-chinese")
    assert mtl.pack_missing("zh") == []
    weights = mtl.pack_folder("zh") / "spacy_ontonotes" / "weights.npz"
    weights.write_bytes(b"short")
    assert mtl.pack_missing("zh") == ["spacy_ontonotes/weights.npz"]


def test_language_rows_say_what_each_install_adds(tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    rows = {row["code"]: row for row in mtl.language_rows()}
    for code, pack_id in PACK_LANGUAGES.items():
        assert rows[code]["pack"]["id"] == pack_id and rows[code]["pack"]["installed"] is False
        assert rows[code]["pack"]["adds"] == CATALOG["language_packs"][pack_id]["adds"]
    assert rows["he"]["available"] is False and rows["ru"]["available"] is False
    assert rows["he"]["pack"]["required"] is True
    # Chinese measured no different without its pack, so it is offered without it.
    assert rows["zh"]["available"] is True and rows["zh"]["pack"]["required"] is False
    assert rows["de"]["available"] is True and rows["de"]["pack"] is None
    modules.add("silero_stress")
    assert {row["code"]: row for row in mtl.language_rows()}["ru"]["available"] is True


def test_russian_stress_is_written_as_the_tokenizer_expects(monkeypatch):
    """Silero writes '+' before the stressed vowel; chatterbox-tts's Russian step writes an
    acute accent after it, on decomposed text, and leaves one-vowel words bare."""
    seen = {}

    def accentor(text, stress_single_vowel=True):
        seen["text"], seen["single"] = text, stress_single_vowel
        return "зам+ок на двер+и ст+арого з+амка был сл+оман. прекр+асный"

    fake = types.ModuleType("silero_stress")
    fake.load_accentor = lambda: accentor
    monkeypatch.setitem(sys.modules, "silero_stress", fake)
    import unicodedata

    nfkd = unicodedata.normalize("NFKD", "замок на двери старого замка был сломан. прекрасный")
    out = mtl._RussianStress().stress_text(nfkd)
    assert seen["text"] == unicodedata.normalize("NFC", nfkd), "Silero reads composed letters"
    assert seen["single"] is False
    assert out == unicodedata.normalize(
        "NFKD", "замо́к на двери́ ста́рого за́мка был сло́ман. прекра́сный")
    assert "̆" in out, "й stays й (decomposed), not и"


def test_hebrew_diacritizer_reads_the_pack_and_never_fetches(tmp_path, monkeypatch):
    calls = []
    onnx = types.ModuleType("onnxruntime")

    class Session:
        def __init__(self, path, providers=None):
            calls.append(("onnx", Path(path).name, providers))

        def get_inputs(self):
            return [types.SimpleNamespace(name="input_ids")]

        def get_outputs(self):
            return [types.SimpleNamespace(name="nikud_logits"), types.SimpleNamespace(name="shin_logits")]

    onnx.InferenceSession = Session
    tokenizers = types.ModuleType("tokenizers")

    class Tokenizer:
        @staticmethod
        def from_file(path):
            calls.append(("tokenizer", Path(path).name))
            return "tok"

        @staticmethod
        def from_pretrained(name):
            raise AssertionError("fetched from Hugging Face")

    tokenizers.Tokenizer = Tokenizer
    dicta = types.ModuleType("dicta_onnx")

    class Dicta:
        def __init__(self, model_path):
            raise AssertionError("Dicta's own constructor fetches its tokenizer")

    dicta.Dicta = Dicta
    model_mod = types.ModuleType("dicta_onnx.model")

    class OnnxDiacritizationModel:
        def __init__(self, *a, **k):
            raise AssertionError("its constructor calls Tokenizer.from_pretrained")

    model_mod.OnnxDiacritizationModel = OnnxDiacritizationModel
    for name, mod in (("onnxruntime", onnx), ("tokenizers", tokenizers), ("dicta_onnx", dicta),
                      ("dicta_onnx.model", model_mod)):
        monkeypatch.setitem(sys.modules, name, mod)

    d = mtl._hebrew_diacritizer(tmp_path)
    assert isinstance(d, Dicta) and d.model.tokenizer == "tok"
    assert d.model.output_names == ["nikud_logits", "shin_logits"]
    assert calls == [("tokenizer", "tokenizer.json"), ("onnx", "dicta-1.0.int8.onnx", ["CPUExecutionProvider"])]


def test_chinese_segmenter_is_built_from_the_pack_folder(tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    modules.add("spacy_pkuseg")
    _place_pack(tmp_path, "chatterbox-chinese")
    built = []
    seg = types.ModuleType("spacy_pkuseg")
    seg.pkuseg = lambda model_name="spacy_ontonotes", **kw: built.append(model_name) or "segmenter"
    monkeypatch.setitem(sys.modules, "spacy_pkuseg", seg)

    class Converter:
        def __init__(self, model_dir=None):
            self.word2cj, self.cj2word = {}, {}
            self._init_segmenter()

        def _load_cangjie_mapping(self, model_dir=None):
            pass

        def _init_segmenter(self):
            raise AssertionError("the package's own segmenter downloads")

    tok = types.ModuleType("chatterbox.models.tokenizers.tokenizer")
    tok.ChineseCangjieConverter = Converter
    for name in ("chatterbox", "chatterbox.models", "chatterbox.models.tokenizers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "chatterbox.models.tokenizers.tokenizer", tok)
    sys.modules["chatterbox.models.tokenizers"].tokenizer = tok

    with mtl._local_text_tools():
        converter = Converter(tmp_path)
    assert converter.segmenter == "segmenter"
    assert built == [str(tmp_path / CATALOG["language_packs"]["chatterbox-chinese"]["local_dir"] / "spacy_ontonotes")]


def test_generate_refuses_a_language_whose_pack_is_missing(tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    backend = mtl.ChatterboxMultilingualBackend(tmp_path / "out")
    backend._model = _Model()
    with pytest.raises(mtl.LanguagePackMissing):
        backend.generate(text="שלום.", language="he")
    assert backend._model.calls == []


def test_service_refuses_a_pack_language_with_409_naming_the_pack(client, tmp_path, monkeypatch, modules):
    monkeypatch.setattr(mtl, "require_installed", lambda: tmp_path)
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    r = client.post("/generate/voice", json={"text": "привет", "language": "ru"})
    assert r.status_code == 409
    assert "Chatterbox Russian" in r.json()["detail"] and "stress marks" in r.json()["detail"]
    body = client.get("/voices").json()["chatterbox"]["multilingual"]
    russian = next(row for row in body["languages"] if row["code"] == "ru")
    assert russian["available"] is False and russian["pack"]["name"] == "Chatterbox Russian"


def test_a_chinese_pack_installed_after_the_load_is_used(tmp_path, monkeypatch, modules):
    """The segmenter is built at load; a pack installed while the model sits
    loaded is picked up at the next Chinese request, not left unused."""
    monkeypatch.setattr(mtl, "_REPO_ROOT", tmp_path)
    tokenizer = types.SimpleNamespace(cangjie_converter=types.SimpleNamespace(segmenter=None))
    mtl.prepare_language("zh", tokenizer)
    assert tokenizer.cangjie_converter.segmenter is None, "no pack: per character, nothing fetched"
    modules.add("spacy_pkuseg")
    _place_pack(tmp_path, "chatterbox-chinese")
    seg = types.ModuleType("spacy_pkuseg")
    seg.pkuseg = lambda model_name="spacy_ontonotes", **kw: ("segmenter", model_name)
    monkeypatch.setitem(sys.modules, "spacy_pkuseg", seg)
    mtl.prepare_language("zh", tokenizer)
    assert tokenizer.cangjie_converter.segmenter == (
        "segmenter", str(tmp_path / CATALOG["language_packs"]["chatterbox-chinese"]["local_dir"] / "spacy_ontonotes"))
