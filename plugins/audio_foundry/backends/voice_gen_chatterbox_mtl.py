"""Chatterbox Multilingual (Resemble AI, MIT): Chatterbox in 23 languages.

An optional model with its own Install in Audio Studio → Manage models. Its
files sit in a plain folder at a pinned revision, named in
chatterbox_mtl_files.json (which the backend's Install reads too), and are
read with ``from_local``. Nothing is fetched at load or generation: a request
for it before it is installed is refused with the Install hint.

It speaks through ChatterboxBackend's generate, so reference-clip cloning goes
through the same consent check, chunking, stock-voice restore and output
handling as the English model. The language travels as ``language_id``.

Hebrew and Russian need a language pack as well (vowel marks, stress marks;
chatterbox_language_packs.py). Until it is installed the language is refused
like the model itself, rather than read without the marks the model was
trained on. Chinese has an optional pack (word boundaries) that measured no
different; it is used once installed.

Heavy imports (torch, chatterbox) stay inside methods, as in the English backend.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import re
import unicodedata
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Optional

from backends import chatterbox_language_packs as packs
from backends.hub_weights import INSTALL_HINT, WeightsNotInstalled
from backends.import_failure import import_failure
from backends.voice_gen_chatterbox import ChatterboxBackend

logger = logging.getLogger(__name__)

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PLUGIN_ROOT.parent.parent
CATALOG = _PLUGIN_ROOT / "backends" / "chatterbox_mtl_files.json"

# Manage-models row that installs it (backend/services/audio_foundry_models.py).
INSTALL_ID = "chatterbox-multilingual"
INSTALL_NAME = "Chatterbox Multilingual"

ENGLISH = "en"
MODEL_ENGLISH = "english"
MODEL_MULTILINGUAL = "multilingual"
MODEL_TURBO = "turbo"


class UnsupportedLanguage(ValueError):
    """A language Chatterbox cannot speak, or one the chosen model does not."""


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def languages() -> dict[str, str]:
    """Language code -> English name, in catalog order."""
    return {code: entry["label"] for code, entry in load_catalog()["languages"].items()}


def normalize_language(value: Any) -> Optional[str]:
    """The catalog code for ``value``, or None when no language was named."""
    if value is None or str(value).strip() == "":
        return None
    code = str(value).strip().lower()
    if code not in load_catalog()["languages"]:
        raise UnsupportedLanguage(
            f"Chatterbox does not speak language '{value}'. Choose one of: "
            + ", ".join(load_catalog()["languages"]))
    return code


def wants_multilingual(params: dict[str, Any]) -> bool:
    """True when a Chatterbox request has to be spoken by the multilingual model.

    A language other than English needs it; ``chatterbox_model`` 'multilingual'
    asks for it in English too. 'english' with another language is refused
    rather than read with English pronunciation.
    """
    language = normalize_language(params.get("language"))
    model = str(params.get("chatterbox_model") or "").strip().lower() or None
    if model not in (None, MODEL_ENGLISH, MODEL_MULTILINGUAL, MODEL_TURBO):
        raise UnsupportedLanguage(
            f"chatterbox_model must be '{MODEL_ENGLISH}', '{MODEL_MULTILINGUAL}', or '{MODEL_TURBO}', not '{model}'")
    if model == MODEL_MULTILINGUAL:
        return True
    if model == MODEL_TURBO:
        if language not in (None, ENGLISH):
            raise UnsupportedLanguage(
                f"Chatterbox Turbo speaks English only, so it cannot read "
                f"{languages()[language]}. Switch to Standard/Multilingual for that language.")
        return False
    if model == MODEL_ENGLISH:
        if language not in (None, ENGLISH):
            raise UnsupportedLanguage(
                f"The English Chatterbox model speaks English only, so it cannot read "
                f"{languages()[language]}. Use {INSTALL_NAME} for that language.")
        return False
    return language not in (None, ENGLISH)


def checkpoints_dir() -> Path:
    return _REPO_ROOT / load_catalog()["local_dir"] / "checkpoints"


def missing_weights() -> list[str]:
    """Catalog files absent from the checkpoints folder or cut short."""
    from backends.model_file_integrity import expect_size, file_complete

    cat = load_catalog()
    folder = checkpoints_dir()
    missing = []
    for name in cat["files"]:
        path = folder / name
        expect_size(path, cat["file_details"][name]["bytes"])
        if not file_complete(path):
            missing.append(name)
    return missing


def superseded_weights() -> list[str]:
    """Files an earlier version of this install fetched that are still in its folder."""
    return [name for name in load_catalog().get("superseded_files", {})
            if (checkpoints_dir() / name).exists()]


def require_installed() -> Path:
    """The checkpoints folder, or WeightsNotInstalled naming the Install."""
    missing = missing_weights()
    if missing and superseded_weights():
        raise WeightsNotInstalled(
            f"{INSTALL_NAME} now reads newer weights ({missing[0]}) than this machine has, so "
            f"Chatterbox can speak English only until it is reinstalled. Open Audio Studio → "
            f"Manage models and run its Install again. Generation never downloads on its own.")
    if missing:
        raise WeightsNotInstalled(
            f"{INSTALL_NAME} is not installed on this machine (missing {missing[0]}), so "
            f"Chatterbox can speak English only. {INSTALL_HINT}")
    return checkpoints_dir()


def preprocessor_installed(code: str) -> Optional[bool]:
    """Whether the optional text package a language uses is importable here;
    None for a language that uses none. A language with a pack reports the pack."""
    if packs.pack_id_for(code):
        return not pack_missing(code)
    pre = load_catalog()["languages"][code].get("preprocessor")
    if not pre:
        return None
    return importlib.util.find_spec(pre["module"]) is not None


def pack_missing(code: str) -> list[str]:
    """What the language's pack still lacks here (modules, then files); [] when it
    needs no pack or the pack is installed."""
    pack_id = packs.pack_id_for(code)
    if not pack_id:
        return []
    pack = packs.packs()[pack_id]
    return packs.missing_modules(pack) + packs.missing_files(pack, _REPO_ROOT)


class LanguagePackMissing(WeightsNotInstalled):
    """The language needs its pack, which is not installed on this machine."""


def require_language(code: Optional[str]) -> None:
    """Raise LanguagePackMissing, naming the Install, for a language whose required pack is absent."""
    if not code or not packs.pack_required(code) or not pack_missing(code):
        return
    pack = packs.packs()[packs.pack_id_for(code)]
    raise LanguagePackMissing(
        f"{pack['language']} needs the {pack['name']} language pack, which adds "
        f"{pack['adds']}. Open Audio Studio → Manage models and Install {pack['name']}. "
        "Generation never downloads on its own.")


def pack_folder(code: str) -> Path:
    return packs.pack_dir(packs.pack_id_for(code), _REPO_ROOT)


def language_rows() -> list[dict[str, Any]]:
    """The languages as the voice pickers list them. ``available`` is False while a
    language's required pack is missing; ``pack`` names the Install and what it adds."""
    rows = []
    for code, entry in load_catalog()["languages"].items():
        pre = entry.get("preprocessor")
        pack_id = entry.get("pack")
        pack = packs.packs()[pack_id] if pack_id else None
        installed = preprocessor_installed(code)
        rows.append({
            "code": code,
            "label": entry["label"],
            "preprocessor": pre["what"] if pre else None,
            "preprocessor_installed": None if pack else installed,
            "pack": {"id": pack_id, "name": pack["name"], "adds": pack["adds"],
                     "installed": installed, "required": packs.pack_required(code)} if pack else None,
            "available": installed is not False or not packs.pack_required(code),
        })
    return rows


# Stress as silero-stress writes it ("+" before the vowel) and as the tokenizer's
# Russian step writes it (an acute accent after the vowel).
_SILERO_STRESS = re.compile(r"\+([аеёиоуыэюяАЕЁИОУЫЭЮЯ])")


class _RussianStress:
    """Silero Stress in the place chatterbox-tts gives its Russian stresser.

    The tokenizer hands it lowercased NFKD text and reads back what it returns.
    Silero reads composed letters, so the text is recomposed first and
    decomposed again after, as the tokenizer leaves every other language.
    One-vowel words carry no mark, as in the stresser chatterbox-tts names.
    """

    def __init__(self) -> None:
        from silero_stress import load_accentor

        self._accentor = load_accentor()

    def stress_text(self, text: str) -> str:
        composed = unicodedata.normalize("NFC", text)
        marked = self._accentor(composed, stress_single_vowel=False)
        return unicodedata.normalize("NFKD", _SILERO_STRESS.sub("\\1\u0301", marked))


def _hebrew_diacritizer(folder: Path) -> Any:
    """dicta-onnx's Dicta over the pack's files. Its own constructor would fetch
    the tokenizer from Hugging Face; chatterbox-tts calls it without the model path."""
    import onnxruntime as ort
    from dicta_onnx import Dicta
    from dicta_onnx.model import OnnxDiacritizationModel
    from tokenizers import Tokenizer

    model = OnnxDiacritizationModel.__new__(OnnxDiacritizationModel)
    model.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    model.session = ort.InferenceSession(
        str(folder / "dicta-1.0.int8.onnx"), providers=["CPUExecutionProvider"])
    model.input_names = [i.name for i in model.session.get_inputs()]
    model.output_names = [o.name for o in model.session.get_outputs()]
    dicta = Dicta.__new__(Dicta)
    dicta.model = model
    return dicta


def _chinese_segmenter() -> Any:
    """pkuseg over the Chinese pack's model. Given by folder path, not by name:
    by name pkuseg downloads its model into ~/.pkuseg."""
    import spacy_pkuseg

    return spacy_pkuseg.pkuseg(model_name=str(pack_folder("zh") / "spacy_ontonotes"))


def prepare_language(code: Optional[str], tokenizer: Any = None) -> None:
    """Put the installed text helper in the tokenizer's place for ``code``.

    chatterbox-tts keeps Hebrew's and Russian's as module globals it builds on
    first use: Dicta() without its model, and a stresser that is not on PyPI.
    Here they are built once from the pack, before the first request in that
    language. Chinese's segmenter belongs to the loaded ``tokenizer``; it is
    built at load, or here when the pack was installed after the load.
    """
    require_language(code)
    if code == "zh":
        converter = getattr(tokenizer, "cangjie_converter", None)
        if converter is not None and converter.segmenter is None and not pack_missing("zh"):
            converter.segmenter = _chinese_segmenter()
        return
    if code not in ("he", "ru"):
        return
    from chatterbox.models.tokenizers import tokenizer as tok

    if code == "he" and tok._dicta is None:
        tok._dicta = _hebrew_diacritizer(pack_folder("he"))
    elif code == "ru" and tok._russian_stresser is None:
        tok._russian_stresser = _RussianStress()


@contextmanager
def _local_text_tools() -> Iterator[None]:
    """Keep the multilingual tokenizer's Chinese helpers off the network.

    ``MTLTokenizer`` builds a ChineseCangjieConverter on every load, whatever
    the language. That fetches Cangjie5_TC.json with hf_hub_download and builds
    a pkuseg segmenter, which downloads its model from GitHub on first use.
    Here the mapping is read from the installed folder (it is a catalog file),
    and the segmenter is built from the Chinese pack's folder when that pack
    is installed. Without it there is no segmenter and Chinese is encoded
    character by character, the path the package itself takes without pkuseg.
    """
    from chatterbox.models.tokenizers import tokenizer as tok

    converter = tok.ChineseCangjieConverter
    original = (converter._load_cangjie_mapping, converter._init_segmenter)

    def _load_cangjie_mapping(self, model_dir=None):
        path = Path(model_dir or checkpoints_dir()) / "Cangjie5_TC.json"
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        for entry in data:
            word, code = entry.split("\t")[:2]
            self.word2cj[word] = code
            self.cj2word.setdefault(code, []).append(word)

    def _init_segmenter(self):
        self.segmenter = None
        if pack_missing("zh"):
            logger.info("The Chinese language pack is not installed; Chinese is encoded per character")
            return
        self.segmenter = _chinese_segmenter()

    converter._load_cangjie_mapping = _load_cangjie_mapping
    converter._init_segmenter = _init_segmenter
    try:
        yield
    finally:
        converter._load_cangjie_mapping, converter._init_segmenter = original


class ChatterboxMultilingualBackend(ChatterboxBackend):
    """Chatterbox Multilingual: 24 kHz mono, optional reference-clip cloning."""

    model_label = MODEL_MULTILINGUAL
    vram_mb_estimate = int(load_catalog()["vram"]["reserve_mb"])
    # Chinese and Japanese end sentences without a following space; Hindi with a danda.
    sentence_ends = ChatterboxBackend.sentence_ends + ("。", "！", "？", "।")

    def load(self) -> None:
        if self._model is not None:
            return
        folder = require_installed()

        logger.info("Loading Chatterbox Multilingual from %s", folder)
        import torch

        try:
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        except ImportError as e:
            raise import_failure(
                "chatterbox", "chatterbox-tts", e,
                "Run: plugins/audio_foundry/scripts/setup_venv.sh",
            ) from e

        t3_model = load_catalog()["t3_model"]
        if "t3_model" not in inspect.signature(ChatterboxMultilingualTTS.from_local).parameters:
            # chatterbox-tts 0.1.7 from PyPI reads only the v2 weights.
            raise RuntimeError(
                f"The chatterbox-tts package in Audio Foundry's environment is too old for "
                f"{INSTALL_NAME}. Restart Audio Foundry so it updates its packages, or run "
                "plugins/audio_foundry/scripts/setup_venv.sh")

        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            logger.warning("CUDA not available — Chatterbox Multilingual on CPU will be slow")
        with _local_text_tools():
            self._model = ChatterboxMultilingualTTS.from_local(folder, device, t3_model=t3_model)
        self._stock_conds = getattr(self._model, "conds", None)
        logger.info("Chatterbox Multilingual loaded on %s", device)

    def _engine_kwargs(self, params: dict[str, Any]) -> dict[str, Any]:
        language = normalize_language(params.get("language")) or ENGLISH
        prepare_language(language, getattr(self._model, "tokenizer", None))
        return {"language_id": language}
