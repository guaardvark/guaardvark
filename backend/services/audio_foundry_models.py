"""Audio Foundry weights: what is on this machine, and the install path.

Generation must never fetch anything: the sidecar runs with the Hugging Face
client offline and refuses a missing file with an Install hint. This module is
the catalog the Audio Studio modal reads, plus the explicit Install flow
(snapshot_download, and for Kokoro the spaCy English model pip-installed into
the plugin venv). Flask owns both so listing and download work when the
sidecar is stopped, and so the downloads run in this process, which is online,
rather than in the offline sidecar.

"Installed" means every file generation reads is present, not one probe file:
a Kokoro cache holding the weights but only some voice packs used to show as
installed while the missing voices were fetched mid-generation.

Kokoro's Japanese and Mandarin voices need phonemizer packages the base
install does not carry. Each is its own optional row (a language pack from the
plugin's voice list): Install pip-installs its hash-pinned requirements file
into the plugin venv, and until then those voices are listed as needing it.
Chatterbox Multilingual's Hebrew, Russian and Chinese work the same way (its
catalog's ``language_packs``), and a pack there may also name model files,
which Install downloads by URL and checks against their size and sha256.

ACE-Step 1.5 and Stable Audio 3 Medium are outside that pattern: each runs in
its own Python environment, which Install builds first
(plugins/audio_foundry/scripts/setup_music15.sh, setup_sa3.sh), and each reads
its weights from a plain folder under data/models/ downloaded at a pinned
revision, rather than from the shared cache. ACE-Step 1.5's loader rewrites code
files inside its folder; stable-audio-3's loader would fetch by repo id.

Hybrid Demucs (the vocal separator of "Sing it in my voice") is one file that
is on no Hugging Face repo: Install fetches it from the address its catalog
names and checks its length and sha256 before it is used (download_direct_files).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.utils import network_access as na

from backend.services import model_license

logger = logging.getLogger(__name__)

_DOWNLOAD_STALL_SECONDS = 180
_HF_XET_ENV = "HF_HUB_DISABLE_XET"
_PIP_TIMEOUT_SECONDS = 600
# Building ACE-Step 1.5's environment downloads torch and the CUDA libraries.
_ENV_BUILD_TIMEOUT_SECONDS = 3600

# Two roots that coincide on a real install but mean different things. The
# voice catalog is tracked source shipped in the same checkout as this module,
# so it is always read from there. PLUGIN_DIR is where the plugin's venv lives
# (untracked, created on this machine at first start); only venv lookups and
# pip use it.
REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_SOURCE_DIR = REPO_ROOT / "plugins" / "audio_foundry"
PLUGIN_DIR = PLUGIN_SOURCE_DIR

# Stable Audio 3 Medium's file list, limits and license (shared with the sidecar).
SA3_CATALOG = "backends/stable_audio3_files.json"
# Chatterbox Multilingual's pinned files, languages and memory estimate (shared with the sidecar).
CHATTERBOX_MTL_CATALOG = "backends/chatterbox_mtl_files.json"
# Chatterbox Turbo's pinned files and memory estimate (shared with the sidecar).
CHATTERBOX_TURBO_CATALOG = "backends/chatterbox_turbo_files.json"
# Hybrid Demucs' weights file, where it is fetched from, its sha256 and its memory peak
# (shared with the sidecar).
HDEMUCS_CATALOG = "backends/hdemucs_high_files.json"


def _plugin_catalog(relpath: str) -> Dict[str, Any]:
    with (PLUGIN_SOURCE_DIR / relpath).open("r", encoding="utf-8") as fh:
        return json.load(fh)


# MiniMax Music 3 lives in the video registry (ComfyUI/models). One Install
# click here forwards to that downloader so Audio Studio is self-contained.
MINIMAX_MUSIC3_ID = "minimax-music3-int8"

# ``license``: the model's license (backend/services/model_license.py), read
# 2026-12-02. A plain id ("MIT") is also what the model list prints; a record
# is for a license with terms or one the list has never printed. An entry
# without one takes the ``license`` block of its files catalog.
# Sizes are the sum of the files Install fetches, from the Hugging Face file
# listings read 2026-09-15. ``allow_patterns`` / ``ignore_patterns`` go to
# snapshot_download: the Chatterbox repo is 13.9 GB of language variants of
# which the loader reads five files (3.3 GB); Stable Audio Open ships the same
# weights three times (15.7 GB, 5.3 GB without the root .ckpt/.safetensors).
AUDIO_FOUNDRY_MODELS: List[Dict[str, Any]] = [
    {
        "id": "chatterbox",
        "name": "Chatterbox TTS",
        "description": "Expressive voiceover and reference-clip cloning. 3.3 GB.",
        "group": "voice",
        "hf_repo": "ResembleAI/chatterbox",
        "probe_file": "t3_cfg.safetensors",
        "license": model_license.MIT,
        # What ChatterboxBackend.load() requires; the same five Install fetches.
        "required_files": [
            "ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors",
            "tokenizer.json", "conds.pt",
        ],
        "allow_patterns": [
            "ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors",
            "tokenizer.json", "conds.pt",
        ],
        "size_gb": 3.3,
        "gated": False,
    },
    {
        "id": "kokoro",
        "name": "Kokoro-82M",
        "description": (
            "53 built-in voices in 9 languages, and the narrator when Chatterbox is off. "
            "Runs with or without a graphics card. Weights, voice packs and spaCy's "
            "English model: about 375 MB."
        ),
        "group": "voice",
        "hf_repo": "hexgrad/Kokoro-82M",
        "license": model_license.APACHE_2,
        "probe_file": "config.json",
        # Required files and the spaCy model come from the plugin's voice list,
        # so a voice added there is part of "installed" and of the Install.
        "voice_catalog": "backends/kokoro_voices.json",
        # The repo snapshot only (weights 327 MB, voice packs 0.5 MB each):
        # progress is measured against the Hugging Face cache. The spaCy model
        # (15 MB installed) goes into the plugin venv afterwards.
        "size_gb": 0.36,
        "gated": False,
    },
    {
        "id": "chatterbox-multilingual",
        "name": "Chatterbox Multilingual",
        "description": (
            "Chatterbox in 23 languages, German, French, Spanish, Japanese and Chinese among "
            "them, with the same reference-clip cloning. Optional: the English Chatterbox "
            "keeps speaking English. 3.2 GB download."
        ),
        "group": "voice",
        "license": "MIT",
        "hf_repo": "ResembleAI/chatterbox",
        "probe_file": "t3_mtl23ls_v3.safetensors",
        # The catalog names the files, their published sizes and sha256, the pinned
        # revision and the folder under the repo root they go to.
        "required_files_catalog": CHATTERBOX_MTL_CATALOG,
        # Its loader needs the chatterbox-tts build requirements-nodeps.txt pins, which
        # the plugin installs into its venv when it starts.
        "venv_url_requirement": "chatterbox-tts",
        "allow_patterns": _plugin_catalog(CHATTERBOX_MTL_CATALOG)["files"],
        "local_weights": True,
        # Sum of the catalog's files at the pinned revision (3,208,951,924 bytes, read 2026-11-29).
        "size_gb": 3.0,
        "gated": False,
        # Installed only by its own Install button, never by "Install all missing".
        "optional": True,
    },
    {
        "id": "chatterbox-turbo",
        "name": "Chatterbox Turbo",
        "description": (
            "Chatterbox in English that performs vocal reactions written into the script: "
            "[laugh], [chuckle], [sigh], [gasp], [cough], [sniff], [clear throat], [groan] "
            "and [shush]. It has no emotion or intensity controls, which stay with the "
            "standard model, and cloning needs a clip longer than 5 seconds. Optional. "
            "3.0 GB download."
        ),
        "group": "voice",
        "license": "MIT",
        "hf_repo": "ResembleAI/chatterbox-turbo",
        "probe_file": "t3_turbo_v1.safetensors",
        "required_files_catalog": CHATTERBOX_TURBO_CATALOG,
        # tts_turbo.py ships in the chatterbox-tts build requirements-nodeps.txt pins.
        "venv_url_requirement": "chatterbox-tts",
        "allow_patterns": _plugin_catalog(CHATTERBOX_TURBO_CATALOG)["files"],
        "local_weights": True,
        # Sum of the catalog's files at the pinned revision (2,987,680,596 bytes).
        "size_gb": 3.0,
        "gated": False,
        "optional": True,
    },
    {
        "id": "hdemucs-high",
        "name": "Hybrid Demucs",
        "description": (
            "Splits a song into its vocal and everything else. Needed by the experimental "
            "\"Sing it in my voice\" in the Audio Studio. 335 MB."
        ),
        "group": "voice",
        # Not a Hugging Face repo: the catalog gives the address of its one file,
        # its length and sha256, and the folder under the repo root it goes to.
        "hf_repo": None,
        "probe_file": "hdemucs_high_trained.pt",
        "required_files_catalog": HDEMUCS_CATALOG,
        "local_weights": True,
        "direct_download": True,
        # The catalog's file (334,697,255 bytes).
        "size_gb": 0.31,
        "gated": False,
        "optional": True,
        # Listed only while the feature it serves is switched on
        # (backend/services/sing_in_voice.py). Install by id works either way.
        "listed_with": "sing_in_voice",
    },
    {
        "id": "ace-step",
        "name": "ACE-Step v1 3.5B",
        "description": "Full songs with vocals from a style prompt and lyrics. 8.3 GB.",
        "group": "music",
        "license": "Apache-2.0",
        "hf_repo": "ACE-Step/ACE-Step-v1-3.5B",
        "probe_file": "ace_step_transformer/config.json",
        # What ACEStepPipeline.load_checkpoint reads: its four model folders
        # (config and weights each, plus the umt5 tokenizer), listed in the
        # plugin file the ACE-Step daemon checks too. From the snapshot a full
        # Install left in the cache (revision 82cd0d7b, read 2026-09-30); the
        # other repo files are the README, .gitattributes and a root config
        # the loader never opens. Install stays a full snapshot_download.
        "required_files_catalog": "backends/acestep_files.json",
        "size_gb": 8.3,
        "gated": False,
    },
    {
        "id": "ace-step-1.5",
        "name": "ACE-Step 1.5",
        "description": (
            "Songs and instrumentals at 48 kHz from a 2B turbo model with a 1.7B planner. "
            "Optional, and the default once installed. Install downloads 9.4 GB of weights "
            "and builds its own Python environment (about 8 GB more, Linux x86_64 with an NVIDIA "
            "GTX 16 or RTX 20 series card or newer, or an AMD card its ROCm build serves)."
        ),
        "group": "music",
        "license": "MIT",
        "hf_repo": "ACE-Step/Ace-Step1.5",
        "probe_file": "acestep-v15-turbo/config.json",
        # The catalog names the files, the pinned Hugging Face revision, the folder
        # under the repo root the weights go to, and the environment Install builds.
        "required_files_catalog": "backends/acestep15_files.json",
        "local_weights": True,
        "environment_script": "scripts/setup_music15.sh",
        # Sum of the snapshot's files at the pinned revision (read 2026-10-03).
        "size_gb": 9.4,
        "gated": False,
        # Installed only by its own Install button, never by "Install all missing":
        # a stock install keeps v1 and does not pull 9.4 GB plus an 8 GB environment.
        "optional": True,
    },
    {
        "id": "ace-step-1.5-xl",
        "name": "ACE-Step 1.5 XL",
        "description": (
            "ACE-Step 1.5's 4B turbo DiT, beside the 2B one; uses ACE-Step 1.5's planner, "
            "text encoder, VAE and environment. 18.6 GB of weights."
        ),
        "group": "music",
        "license": "MIT",
        "hf_repo": "ACE-Step/acestep-v15-xl-turbo",
        "probe_file": "acestep-v15-xl-turbo/config.json",
        # Its DiT goes into ACE-Step 1.5's checkpoints folder, under the catalog's hf_subdir.
        "required_files_catalog": "backends/acestep15_xl_files.json",
        "local_weights": True,
        "environment_script": "scripts/setup_music15.sh",
        "requires": "ace-step-1.5",
        # Sum of the repo's files at the pinned revision (read 2026-11-28).
        "size_gb": 18.6,
        "gated": False,
        "optional": True,
        # Under evaluation: not in Audio Studio's list or MUSIC_DEFAULT_ORDER, and no
        # generate route names it yet. Install by id only.
        "listed": False,
    },
    {
        "id": "stable-audio-open",
        "name": "Stable Audio Open 1.0",
        "description": "Sound effects, ambience and music beds up to 47 s. 5.3 GB. Gated on Hugging Face.",
        "group": "fx",
        "hf_repo": "stabilityai/stable-audio-open-1.0",
        "license": model_license.STABILITY_COMMUNITY,
        "probe_file": "model_index.json",
        "ignore_patterns": ["model.ckpt", "model.safetensors", "vae_model.ckpt", "*.png"],
        "size_gb": 5.3,
        "gated": True,
        "terms_url": "https://huggingface.co/stabilityai/stable-audio-open-1.0",
        # The training-time ceiling; the sidecar's config.yaml audio_fx block sets the same.
        "max_duration_s": 47,
    },
    {
        "id": "stable-audio-3-medium",
        "name": "Stable Audio 3 Medium",
        "description": (
            "Instrumentals, stems, ambience and sound effects up to 5.5 minutes. "
            "Optional, and the sound and instrumental default once installed. Install downloads "
            "10.4 GB of weights and builds its own Python environment (about 6 GB more; on AMD, "
            "whose ROCm torch is larger, 22 GB). Linux x86_64 with an RTX 30-series or newer "
            "NVIDIA GPU, or an AMD GPU the ROCm build serves, such as the RX 7000 series. "
            "Gated on Hugging Face."
        ),
        "group": "fx",
        "hf_repo": "stabilityai/stable-audio-3-medium",
        "probe_file": "model_config.json",
        # The catalog names the files, the pinned revision, the folder under the repo
        # root the weights go to, the environment Install builds, the license and the limits.
        "required_files_catalog": SA3_CATALOG,
        "allow_patterns": _plugin_catalog(SA3_CATALOG)["files"],
        "local_weights": True,
        "environment_script": "scripts/setup_sa3.sh",
        # Sum of the catalog's files at the pinned revision (10,443,825,655 bytes, read 2026-11-28).
        "size_gb": 10.4,
        "gated": True,
        "terms_url": "https://huggingface.co/stabilityai/stable-audio-3-medium",
        # Installed only by its own Install button, never by "Install all missing".
        "optional": True,
    },
]

# The music model a request that names none gets, and the one the Audio page
# opens on: the first of these that is installed. With none installed it is
# MUSIC_CATALOG_DEFAULT, so a new machine is offered that model's Install.
MUSIC_DEFAULT_ORDER = ("ace-step-1.5", "ace-step", MINIMAX_MUSIC3_ID)
MUSIC_CATALOG_DEFAULT = "ace-step"


def default_music_model(installed_ids) -> str:
    """The default music model given the ids of the installed ones."""
    installed = set(installed_ids)
    return next((m for m in MUSIC_DEFAULT_ORDER if m in installed), MUSIC_CATALOG_DEFAULT)


# The same for sounds and instrumentals (/generate/fx). The sidecar runs
# FX_CATALOG_DEFAULT when a request names no model, so a new machine keeps
# Stable Audio Open until Stable Audio 3 Medium is installed.
FX_DEFAULT_ORDER = ("stable-audio-3-medium", "stable-audio-open")
FX_CATALOG_DEFAULT = "stable-audio-open"


def default_fx_model(installed_ids) -> str:
    """The default FX model given the ids of the installed ones."""
    installed = set(installed_ids)
    return next((m for m in FX_DEFAULT_ORDER if m in installed), FX_CATALOG_DEFAULT)



def _language_pack_rows() -> List[Dict[str, Any]]:
    """One optional row per Kokoro language pack in the plugin's voice list."""
    kokoro = next(e for e in AUDIO_FOUNDRY_MODELS if e["id"] == "kokoro")
    with (PLUGIN_SOURCE_DIR / kokoro["voice_catalog"]).open("r", encoding="utf-8") as fh:
        cat = json.load(fh)
    rows = []
    for pack_id, pack in cat["language_packs"].items():
        voices = sum(len(g["voices"]) for g in cat["groups"]
                     if cat["languages"][g["lang"]].get("pack") == pack_id)
        built = pack.get("builds_from_source")
        rows.append({
            "id": pack_id,
            "name": pack["name"],
            "description": (
                f"{pack['language']} for Kokoro: what its {voices} {pack['language']} voices "
                f"need to read text. {pack['download_mb']} MB download."
                + (" One package is compiled on this machine, which needs a C/C++ compiler."
                   if built else "")
            ),
            "group": "voice",
            # The pip packages the pack installs, not model weights.
            "license": pack.get("license"),
            "hf_repo": None,
            "probe_file": None,
            "language_pack": pack_id,
            "pack_catalog": kokoro["voice_catalog"],
            "size_gb": round(pack["download_mb"] / 1000, 2),
            "gated": False,
            # Its own Install button only: a stock install speaks the seven
            # languages that need nothing extra.
            "optional": True,
        })
    return rows


def _chatterbox_pack_rows() -> List[Dict[str, Any]]:
    """One optional row per Chatterbox Multilingual language pack, after that model's row."""
    cat = _plugin_catalog(CHATTERBOX_MTL_CATALOG)
    return [{
        "id": pack_id,
        "name": pack["name"],
        "description": (
            f"{pack['language']} for Chatterbox Multilingual: {pack['adds']}. "
            + (f"{pack['language']} is offered once this is installed. "
               if any(lang.get("pack") == pack_id and lang.get("pack_required", True)
                      for lang in cat["languages"].values())
               else f"Optional: {pack['language']} is offered without it. ")
            + f"{pack['download_mb']} MB download."
        ),
        "group": "voice",
        # The SPDX id when the pack records one, so model_license can read it;
        # otherwise the license's name.
        "license": pack["license"].get("spdx") or pack["license"]["name"],
        "hf_repo": None,
        "probe_file": None,
        "language_pack": pack_id,
        "pack_catalog": CHATTERBOX_MTL_CATALOG,
        "requires": "chatterbox-multilingual",
        "size_gb": round(pack["download_mb"] / 1000, 2),
        "gated": False,
        "optional": True,
    } for pack_id, pack in cat["language_packs"].items()]


AUDIO_FOUNDRY_MODELS[2:2] = _language_pack_rows()
_MTL_ROW = next(i for i, e in enumerate(AUDIO_FOUNDRY_MODELS) if e["id"] == "chatterbox-multilingual")
AUDIO_FOUNDRY_MODELS[_MTL_ROW + 1:_MTL_ROW + 1] = _chatterbox_pack_rows()

_download_lock = threading.Lock()
_download_epoch = 0
_download_state: Dict[str, Any] = {
    "is_downloading": False,
    "current_id": None,
    "progress": 0,
    "status": "idle",
    "speed_mbps": 0,
    "downloaded_gb": 0,
    "total_gb": 0,
    "error": None,
    "delegated": None,
}


def reset_download_state() -> None:
    """Test helper — clear the in-process download lock."""
    global _download_epoch
    with _download_lock:
        _download_epoch = 0
        _download_state.update({
            "is_downloading": False,
            "current_id": None,
            "progress": 0,
            "status": "idle",
            "speed_mbps": 0,
            "downloaded_gb": 0,
            "total_gb": 0,
            "error": None,
            "delegated": None,
            "updated_at": 0,
            "epoch": 0,
        })


def get_entry(model_id: str) -> Optional[Dict[str, Any]]:
    for row in AUDIO_FOUNDRY_MODELS:
        if row["id"] == model_id:
            return row
    if model_id == MINIMAX_MUSIC3_ID:
        return {"id": MINIMAX_MUSIC3_ID, "delegate": "video"}
    return None


def is_hub_cached(repo_id: str, probe_file: str) -> bool:
    """True when the file is in the local HF cache and whole
    (backend.utils.model_file_integrity)."""
    from backend.services.local_weights import cached_path
    from backend.utils.model_file_integrity import file_complete
    path = cached_path(repo_id, probe_file)
    return path is not None and file_complete(path)


def load_voice_catalog(relpath: str) -> Dict[str, Any]:
    """A JSON list shipped with the plugin (e.g. backends/kokoro_voices.json,
    backends/acestep_files.json)."""
    with (PLUGIN_SOURCE_DIR / relpath).open("r", encoding="utf-8") as fh:
        return json.load(fh)


_voice_consent_module = None


def voice_consent():
    """The plugin's voice-consent rules (plugins/audio_foundry/backends/voice_consent.py).

    Loaded from the checkout by path, like the voice catalog, so the backend
    proxy and the plugin that clones decide consent with the same code. The
    module is standard-library only.
    """
    global _voice_consent_module
    if _voice_consent_module is None:
        import importlib.util
        import sys

        name = "guaardvark_audio_foundry_voice_consent"
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN_SOURCE_DIR / "backends" / "voice_consent.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _voice_consent_module = module
    return _voice_consent_module


_saved_voices_module = None


def saved_voices():
    """The plugin's saved-voice rules (plugins/audio_foundry/backends/saved_voices.py):
    cloned voices addressed as ``clone:<clip>``. Loaded by path like the
    consent rules, and bound to this process's copy of them, so both raise the
    same ConsentRequired."""
    global _saved_voices_module
    if _saved_voices_module is None:
        import importlib.util
        import sys

        name = "guaardvark_audio_foundry_saved_voices"
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN_SOURCE_DIR / "backends" / "saved_voices.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        module.consent = voice_consent()
        _saved_voices_module = module
    return _saved_voices_module


def is_saved_voice_id(voice_id: Any) -> bool:
    """Whether ``voice_id`` has the shape of a saved voice (``clone:<clip>``)."""
    return saved_voices().is_saved_voice_id(voice_id)


# The last saved-voice list and the folder stamp it was read under.
_saved_voice_list: Optional[tuple] = None


def _references_stamp(folder) -> tuple:
    """Name, size and modified time of everything in the voice references
    folder: clips, consent records and name records alike."""
    try:
        with os.scandir(folder) as entries:
            return tuple(sorted(
                (e.name, e.stat(follow_symlinks=False).st_size, e.stat(follow_symlinks=False).st_mtime_ns)
                for e in entries))
    except OSError:
        return ()


def saved_voice_choices() -> List[Dict[str, Any]]:
    """The saved voices as ``{id, label, clip, source, saved_at}``, by name.
    Empty when none is saved or the folder cannot be read.

    Listing hashes every consented clip against its record, and a spoken
    reply asks several times per sentence, so the list is kept until a file
    in the folder changes. The plugin checks consent itself when it clones.
    """
    global _saved_voice_list
    try:
        module = saved_voices()
        folder = module.consent.references_dir()
        stamp = (str(folder), _references_stamp(folder))
        if _saved_voice_list is None or _saved_voice_list[0] != stamp:
            _saved_voice_list = (stamp, module.list_voices(folder))
        return [dict(voice) for voice in _saved_voice_list[1]]
    except Exception as e:  # noqa: BLE001 - a picker still lists the built-in voices
        logger.warning("saved voices unreadable: %s", e)
        return []


def saved_voice_ids() -> List[str]:
    return [v["id"] for v in saved_voice_choices()]


def known_voice_ids() -> List[str]:
    """Every id Audio Foundry speaks with: the built-in Kokoro voices and the
    saved voices. What a caller checks a stored or requested voice against."""
    return kokoro_voice_ids() + saved_voice_ids()


def voice_label(voice_id: str) -> str:
    """The name to show for a voice id; the id itself when it is not known."""
    if is_saved_voice_id(voice_id):
        for voice in saved_voice_choices():
            if voice["id"] == voice_id:
                return voice["label"]
        return voice_id
    for group in kokoro_catalog()["groups"]:
        for voice in group["voices"]:
            if voice["id"] == voice_id:
                return voice["label"]
    return voice_id


def chatterbox_multilingual_voices() -> Dict[str, Any]:
    """The ``chatterbox.multilingual`` part of the plugin's GET /voices, for when
    the plugin is not running. Whether a language's optional text package is in
    the plugin's environment is known only there, so it is reported as None; a
    language pack is judged by its Manage-models row."""
    entry = get_entry("chatterbox-multilingual")
    cat = load_voice_catalog(entry["required_files_catalog"])
    missing = missing_hub_files(entry)
    languages = []
    for code, lang in cat["languages"].items():
        pack_id = lang.get("pack")
        pack = cat["language_packs"][pack_id] if pack_id else None
        pack_installed = None
        required = bool(pack) and lang.get("pack_required", True)
        if pack:
            row = get_entry(pack_id)
            pack_installed = not (missing_venv_packages(row) or missing_pack_files(row))
        languages.append({
            "code": code,
            "label": lang["label"],
            "preprocessor": (lang.get("preprocessor") or {}).get("what"),
            "preprocessor_installed": None,
            "pack": {"id": pack_id, "name": pack["name"], "adds": pack["adds"],
                     "installed": pack_installed, "required": required} if pack else None,
            "available": pack_installed or not required,
        })
    return {
        "installed": not missing,
        "missing": missing,
        "install": {"id": entry["id"], "name": entry["name"]},
        "languages": languages,
    }


def chatterbox_turbo_info() -> Dict[str, Any]:
    """The ``chatterbox.turbo`` part of GET /voices when the plugin is stopped."""
    entry = get_entry("chatterbox-turbo")
    missing = missing_hub_files(entry)
    return {
        "installed": not missing,
        "missing": missing,
        "install": {"id": entry["id"], "name": entry["name"]},
    }


def kokoro_catalog() -> Dict[str, Any]:
    entry = next(e for e in AUDIO_FOUNDRY_MODELS if e["id"] == "kokoro")
    return load_voice_catalog(entry["voice_catalog"])


def kokoro_voice_ids() -> List[str]:
    """Voice ids the sidecar accepts for Kokoro, in catalog order."""
    return [v["id"] for g in kokoro_catalog()["groups"] for v in g["voices"]]


_kokoro_voices_module = None


def kokoro_voices():
    """The plugin's voice-list module (plugins/audio_foundry/backends/kokoro_voices.py),
    loaded from the checkout by path like the consent rules. Standard library only."""
    global _kokoro_voices_module
    if _kokoro_voices_module is None:
        import importlib.util
        import sys

        name = "guaardvark_audio_foundry_kokoro_voices"
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN_SOURCE_DIR / "backends" / "kokoro_voices.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _kokoro_voices_module = module
    return _kokoro_voices_module


_chatterbox_packs_module = None


def chatterbox_language_packs():
    """The plugin's Chatterbox language-pack module
    (plugins/audio_foundry/backends/chatterbox_language_packs.py), loaded from the
    checkout by path like the voice list. Standard library only."""
    global _chatterbox_packs_module
    if _chatterbox_packs_module is None:
        import importlib.util
        import sys

        name = "guaardvark_audio_foundry_chatterbox_language_packs"
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN_SOURCE_DIR / "backends" / "chatterbox_language_packs.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _chatterbox_packs_module = module
    return _chatterbox_packs_module


def _pack_of(entry: Dict[str, Any]) -> Dict[str, Any]:
    return load_voice_catalog(entry["pack_catalog"])["language_packs"][entry["language_pack"]]


def missing_pack_files(entry: Dict[str, Any]) -> List[str]:
    """Model files a language pack names that are not on this machine whole
    (absent or not their published size); [] for any other entry."""
    if not entry.get("language_pack"):
        return []
    return chatterbox_language_packs().missing_files(_pack_of(entry), REPO_ROOT)


def missing_language_packages(lang_code: str) -> List[str]:
    """Packages a Kokoro language needs that the plugin venv lacks.

    English follows ``missing_venv_packages``: nothing is reported before the
    venv exists. A language pack is missing until it is seen in the venv.
    """
    voices = kokoro_voices()
    is_pack = voices.language_pack(lang_code) is not None
    return [
        package for package in voices.language_packages(lang_code)
        if (venv_has_package(package) is not True if is_pack else venv_has_package(package) is False)
    ]


def kokoro_voice_groups() -> List[Dict[str, Any]]:
    """The Kokoro part of the plugin's GET /voices, for when the plugin is not
    running: each voice marked ``installed`` when its voice pack is in the
    local Hugging Face cache and ``language_installed`` when the plugin venv
    has what its language needs."""
    cat = kokoro_catalog()
    return kokoro_voices().voice_groups(
        lambda voice_id: is_hub_cached(cat["hf_repo"], cat["voice_file"].format(voice=voice_id)),
        missing_language_packages,
    )


def kokoro_voice_choices(installed_only: bool = True) -> List[Dict[str, str]]:
    """The Kokoro voices as ``{id, label, group}``, for a caller choosing one.

    With ``installed_only`` only voices whose pack is on this machine, in a
    language that is installed, are listed: Audio Foundry refuses a voice that
    is not installed rather than download it mid-generation.
    """
    cat = kokoro_catalog()
    choices = []
    for group in cat["groups"]:
        if installed_only and missing_language_packages(group["lang"]):
            continue
        for voice in group["voices"]:
            if installed_only and not is_hub_cached(
                    cat["hf_repo"], cat["voice_file"].format(voice=voice["id"])):
                continue
            choices.append({"id": voice["id"], "label": voice["label"], "group": group["label"]})
    return choices


def required_hub_files(entry: Dict[str, Any]) -> List[str]:
    """Every file of ``entry['hf_repo']`` that generation reads."""
    if entry.get("required_files_catalog"):
        return list(load_voice_catalog(entry["required_files_catalog"])["files"])
    if entry.get("voice_catalog"):
        cat = load_voice_catalog(entry["voice_catalog"])
        voices = [v["id"] for g in cat["groups"] for v in g["voices"]]
        return [cat["config_file"], cat["weights_file"]] + [
            cat["voice_file"].format(voice=v) for v in voices
        ]
    if entry.get("language_pack"):
        return []
    return list(entry.get("required_files") or [entry["probe_file"]])


def local_weights_dir(entry: Dict[str, Any]) -> Optional[Path]:
    """The checkpoints folder of a model whose weights live outside the HF cache, else None."""
    if not entry.get("local_weights"):
        return None
    cat = load_voice_catalog(entry["required_files_catalog"])
    return REPO_ROOT / cat["local_dir"] / "checkpoints"


def _hub_file_path(entry: Dict[str, Any], name: str) -> Optional[Path]:
    """Where a required file sits on this machine, or None when it is not here."""
    local = local_weights_dir(entry)
    if local is not None:
        return local / name
    from backend.services.local_weights import cached_path
    hit = cached_path(entry["hf_repo"], name)
    return Path(hit) if hit else None


def missing_hub_files(entry: Dict[str, Any]) -> List[str]:
    """Required files Install still has to fetch: absent, or there but not whole."""
    local = local_weights_dir(entry)
    if local is not None:
        from backend.utils.model_file_integrity import expect_size, file_complete
        # A catalog that asks for it has its published sizes checked, which catches
        # a cut-short file in a format with no length of its own (a .json, a pickle).
        cat = load_voice_catalog(entry["required_files_catalog"])
        if cat.get("verify_published_files"):
            for name, d in (cat.get("file_details") or {}).items():
                expect_size(local / name, d.get("bytes"))
        return [f for f in required_hub_files(entry) if not file_complete(local / f)]
    return [f for f in required_hub_files(entry) if not is_hub_cached(entry["hf_repo"], f)]


def incomplete_hub_files(entry: Dict[str, Any]) -> Dict[str, str]:
    """``{file: reason}`` for required files on disk but cut short or unreadable.
    A subset of missing_hub_files."""
    from backend.utils.model_file_integrity import file_incomplete
    incomplete = {}
    for name in required_hub_files(entry):
        path = _hub_file_path(entry, name)
        reason = file_incomplete(path) if path is not None else None
        if reason:
            incomplete[name] = reason
    return incomplete


def _discard_incomplete_hub_files(entry: Dict[str, Any]) -> None:
    """Remove required files that are on disk but not whole, so the download
    replaces them. A file in the HF cache is a link to a blob the hub would
    reuse as it is; the blob goes too."""
    for name in incomplete_hub_files(entry):
        path = _hub_file_path(entry, name)
        blob = Path(os.path.realpath(path))
        targets = [path]
        if blob != path and blob.parent.name == "blobs":
            targets.append(blob)
        for target in targets:
            try:
                target.unlink()
            except OSError as e:
                logger.warning("Could not remove %s: %s", target, e)


# The environment script writes the source commit it built from to this file in
# the venv as its last step; a catalog may name its own.
_ENV_MARKER = ".acestep15-source"


def environment_marker(cat: Dict[str, Any]) -> str:
    return cat.get("environment_marker") or _ENV_MARKER


def _read_environment_marker(cat: Dict[str, Any]) -> Optional[str]:
    try:
        return (PLUGIN_DIR / cat["environment"] / environment_marker(cat)).read_text(encoding="utf-8")
    except OSError:
        return None


@lru_cache(maxsize=1)
def _torch_build_module() -> Any:
    """plugins/audio_foundry/scripts/sa3_torch_build.py (stdlib only), which the
    environment script and the sidecar use for the same choice."""
    import importlib.util

    path = PLUGIN_SOURCE_DIR / "scripts" / "sa3_torch_build.py"
    spec = importlib.util.spec_from_file_location("audio_foundry_torch_build", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# A card swap means a reboot and so a fresh backend; the cache only spares the model
# list, which the Audio page polls, an nvidia-smi run per poll.
_GPU_CAPS_TTL_S = 300.0
_gpu_caps_cache: Dict[str, Any] = {}


def _gpu_caps() -> List[Any]:
    """The cards a torch build has to serve: every NVIDIA card's compute capability from
    nvidia-smi, else the gfx target of the AMD card models render on; [] when unknown."""
    now = time.monotonic()
    if _gpu_caps_cache and now - _gpu_caps_cache["at"] < _GPU_CAPS_TTL_S:
        return _gpu_caps_cache["caps"]
    caps = _torch_build_module().gpu_caps()
    _gpu_caps_cache.update(at=now, caps=caps)
    return caps


def _torch_catalog(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The entry's catalog when it lists torch builds per GPU architecture (Stable Audio 3
    Medium, ACE-Step 1.5), else None."""
    if not entry.get("environment_script"):
        return None
    cat = load_voice_catalog(entry["required_files_catalog"])
    return cat if cat.get("torch", {}).get("builds") else None


def card_refusal(entry: Dict[str, Any]) -> Optional[str]:
    """Why no torch build the entry's catalog lists can run on the cards in this machine,
    or None (also when no card is known). Install is refused with this reason
    before anything is fetched, and the model's row shows it."""
    cat = _torch_catalog(entry)
    if cat is None:
        return None
    caps = _gpu_caps()
    tb = _torch_build_module()
    if not caps or tb.choose(cat, caps) is not None:
        return None
    return tb.refusal(cat, entry["name"], caps)


def environment_card_note(entry: Dict[str, Any]) -> Optional[str]:
    """Why a built environment cannot run on the cards in this machine, or None.

    Only for an environment whose catalog lists torch builds per GPU architecture
    (Stable Audio 3 Medium, ACE-Step 1.5); the marker records the build Install chose,
    and a marker that records none means the lock's. Nothing is rebuilt or downloaded
    here: the model shows as not installed with this note, and its Install builds the
    environment again."""
    cat = _torch_catalog(entry)
    if cat is None:
        return None
    text = _read_environment_marker(cat)
    if text is None:
        return None
    tb = _torch_build_module()
    record = tb.read_marker(text)
    if record["commit"] != cat["source"]["commit"]:
        return None
    caps = _gpu_caps()
    fit = tb.card_fit(cat, record, caps)
    if fit == "other_card":
        return (f"{entry['name']} was installed for a different graphics card; "
                "reinstall it from Manage models.")
    if fit == "unsupported":
        return tb.refusal(cat, entry["name"], caps)
    return None


def missing_environment(entry: Dict[str, Any]) -> List[str]:
    """The model's own Python environment, when it has one and it is not built
    from the pinned source commit, or was built for cards this machine no longer has."""
    if not entry.get("environment_script"):
        return []
    cat = load_voice_catalog(entry["required_files_catalog"])
    venv = PLUGIN_DIR / cat["environment"]
    text = _read_environment_marker(cat)
    # The first line is the commit; Stable Audio 3's marker adds its torch build below.
    built_from = text.strip().splitlines()[0].strip() if text and text.strip() else None
    if ((venv / "bin" / "python").exists() and built_from == cat["source"]["commit"]
            and environment_card_note(entry) is None):
        return []
    return [f"{cat['environment']} (Python environment)"]


def superseded_files_present(entry: Dict[str, Any]) -> List[str]:
    """Files an earlier version of the entry's Install fetched that are still in its folder."""
    local = local_weights_dir(entry)
    if local is None:
        return []
    old = load_voice_catalog(entry["required_files_catalog"]).get("superseded_files") or {}
    return [name for name in old if (local / name).exists()]


def _url_requirement(package: str) -> Optional[str]:
    """The URL requirements-nodeps.txt pins ``package`` to, or None."""
    from packaging.requirements import Requirement

    path = PLUGIN_SOURCE_DIR / "requirements-nodeps.txt"
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].split(" --", 1)[0].strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        req = Requirement(line)
        if req.name.lower() == package.lower():
            return req.url
    return None


def venv_package_url(package: str) -> Optional[str]:
    """The URL the plugin venv's ``package`` was installed from (its PEP 610
    direct_url.json), "" when it came from a package index, None when the venv
    or the package is not there."""
    venv = PLUGIN_DIR / "venv"
    if plugin_venv_python() is None:
        return None
    site_dirs = list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages"))
    name = package.replace("-", "_")
    for d in site_dirs:
        for info in d.glob(f"{name}-*.dist-info"):
            record = info / "direct_url.json"
            if not record.is_file():
                return ""
            try:
                return json.loads(record.read_text(encoding="utf-8")).get("url") or ""
            except (OSError, ValueError):
                return ""
    return None


def stale_venv_build(entry: Dict[str, Any]) -> Optional[str]:
    """The package the entry needs at a pinned build when the plugin venv holds another
    build of it, else None. Before the venv exists nothing is reported, as for packages."""
    package = entry.get("venv_url_requirement")
    if not package:
        return None
    have = venv_package_url(package)
    if have is None:
        return None
    return package if have != _url_requirement(package) else None


def reinstall_note(entry: Dict[str, Any]) -> Optional[str]:
    """Why an install that used to work needs attention after the model moved on, or None.

    New weights are fetched by the model's Install; the package build is updated by the
    plugin's own start (start.sh and setup_venv.sh), which is also what a pull triggers."""
    if not entry.get("required_files_catalog"):
        return None
    missing_weights = missing_hub_files(entry) if superseded_files_present(entry) else []
    stale = stale_venv_build(entry)
    if missing_weights and stale:
        return (f"{entry['name']} has been updated: restart Audio Foundry so it updates its "
                f"{stale} package, then run Install again to fetch {missing_weights[0]}.")
    if missing_weights:
        return (f"{entry['name']} has been updated and reads new weights: run Install again "
                f"to fetch {missing_weights[0]}.")
    if stale:
        return (f"{entry['name']} needs a newer {stale} package: restart Audio Foundry and it "
                "updates itself.")
    return None


def missing_parts(model_id: str) -> List[str]:
    """What generation with ``model_id`` would lack: files, packages, environment."""
    entry = next((e for e in AUDIO_FOUNDRY_MODELS if e["id"] == model_id), None)
    if entry is None:
        return []
    return _missing_parts_of(entry)


def _missing_parts_of(entry: Dict[str, Any]) -> List[str]:
    """missing_parts for an entry, with those of the model it ``requires`` first."""
    required = missing_parts(entry["requires"]) if entry.get("requires") else []
    stale = stale_venv_build(entry)
    own = (missing_environment(entry) + missing_hub_files(entry)
           + [p["package"] for p in missing_venv_packages(entry)] + missing_pack_files(entry)
           + ([f"{stale} (pinned build)"] if stale else []))
    return list(dict.fromkeys(required + own))


# The text ACE-Step 1.5's DiT encodes (acestep/constants.py SFT_GEN_PROMPT, _format_lyrics).
# BPM, key and meter sit after the caption, so a long caption pushes them past the limit too.
_ACE15_TEXT_PROMPT = (
    "# Instruction\nFill the audio semantic mask based on the given conditions:\n\n"
    "# Caption\n{caption}\n\n# Metas\n"
    "- bpm: {bpm}\n- timesignature: {meter}\n- keyscale: {key}\n- duration: {seconds} seconds\n"
    "<|endoftext|>\n"
)
_ACE15_LYRIC_PROMPT = "# Languages\n{language}\n\n# Lyric\n{lyrics}<|endoftext|>"


@lru_cache(maxsize=1)
def _ace15_tokenizer(path: str) -> Any:
    from tokenizers import Tokenizer

    return Tokenizer.from_file(path)


def ace15_text_usage(caption: str, lyrics: str = "", bpm: Any = None, keyscale: str = "",
                     timesignature: str = "", duration_s: float = 60.0,
                     vocal_language: str = "") -> Optional[Dict[str, Dict[str, int]]]:
    """Tokens a song's text takes of what ACE-Step 1.5 reads, counted with its own
    tokenizer. The model drops the rest without a word. None before it is installed."""
    cat = json.loads((PLUGIN_SOURCE_DIR / "backends" / "acestep15_files.json").read_text(encoding="utf-8"))
    encoder = cat["text_encoder"]
    path = REPO_ROOT / cat["local_dir"] / "checkpoints" / encoder["tokenizer"]
    if not path.is_file():
        return None
    tokenizer = _ace15_tokenizer(str(path))
    text = _ACE15_TEXT_PROMPT.format(
        caption=caption or "", bpm=bpm or "N/A", meter=(timesignature or "").strip() or "N/A",
        key=(keyscale or "").strip() or "N/A", seconds=int(float(duration_s or 60)),
    )
    sung = _ACE15_LYRIC_PROMPT.format(language=(vocal_language or "").strip() or "unknown", lyrics=lyrics or "")
    return {
        "caption": {"tokens": len(tokenizer.encode(text).ids), "limit": int(encoder["caption_tokens"])},
        "lyrics": {"tokens": len(tokenizer.encode(sung).ids), "limit": int(encoder["lyrics_tokens"])},
    }


def environment_supported(entry: Dict[str, Any]) -> Optional[str]:
    """None when Install can build the entry's environment here, else the reason."""
    if not entry.get("environment_script"):
        return None
    import platform
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        return (f"{entry['name']} runs on Linux x86_64 with an NVIDIA or AMD GPU; "
                f"this machine is {platform.system()} {platform.machine()}.")
    return card_refusal(entry)


def plugin_venv_python() -> Optional[Path]:
    """The Audio Foundry venv interpreter, or None before the plugin's first start."""
    for rel in ("venv/bin/python", "venv/Scripts/python.exe"):
        candidate = PLUGIN_DIR / rel
        if candidate.exists():
            return candidate
    return None


def venv_has_package(package: str) -> Optional[bool]:
    """Whether the plugin venv has ``package`` installed; None when there is no venv.

    Looks for the package's .dist-info, which is what importlib.metadata (and
    so spaCy's is_package, and the sidecar's own check) finds.
    """
    venv = PLUGIN_DIR / "venv"
    if plugin_venv_python() is None:
        return None
    site_dirs = list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages"))
    name = package.replace("-", "_")
    return any(any(d.glob(f"{name}-*.dist-info")) for d in site_dirs)


def required_venv_packages(entry: Dict[str, Any]) -> List[Dict[str, str]]:
    """Python packages generation needs in the plugin venv: {package, wheel},
    or {package, requirements} for a language pack (one file for the pack) and
    for a direct-download entry whose catalog names ``venv_requirements``."""
    if entry.get("language_pack"):
        pack = load_voice_catalog(entry["pack_catalog"])["language_packs"][entry["language_pack"]]
        return [{"package": name, "requirements": pack["requirements"]} for name in pack["packages"]]
    if entry.get("direct_download"):
        extra = load_voice_catalog(entry["required_files_catalog"]).get("venv_requirements")
        return [{"package": name, "requirements": extra["requirements"]} for name in extra["packages"]] if extra else []
    if not entry.get("voice_catalog"):
        return []
    g2p = load_voice_catalog(entry["voice_catalog"]).get("english_g2p")
    return [{"package": g2p["package"], "wheel": g2p["wheel"]}] if g2p else []


def missing_venv_packages(entry: Dict[str, Any]) -> List[Dict[str, str]]:
    """Required packages the plugin venv lacks.

    Before the plugin's first start there is no venv to check or install into,
    so nothing is reported missing; once it exists, a missing package makes
    the model show as not installed and Install adds it. A language pack is
    nothing but packages, so it counts as missing until the venv has them.
    """
    if entry.get("language_pack"):
        return [p for p in required_venv_packages(entry) if venv_has_package(p["package"]) is not True]
    return [p for p in required_venv_packages(entry) if venv_has_package(p["package"]) is False]


def hf_token_present() -> bool:
    from backend.services.user_model_families import hf_token_present as _present
    return _present()


def plugin_snapshot() -> Dict[str, Any]:
    """audio_foundry enable/run state. Never starts the plugin."""
    try:
        from backend.plugins.plugin_base import PluginStatus
        from backend.plugins.plugin_manager import get_plugin_manager

        pm = get_plugin_manager()
        status = pm.get_status("audio_foundry")
        value = status.value if hasattr(status, "value") else str(status)
        running = status == PluginStatus.RUNNING
        enabled = bool(pm.is_effectively_enabled("audio_foundry"))
        return {"running": running, "enabled": enabled, "status": value}
    except Exception as e:
        logger.debug("audio_foundry plugin snapshot failed: %s", e)
        return {"running": False, "enabled": False, "status": "unknown"}


def _minimax_row() -> Dict[str, Any]:
    from backend.api.batch_video_generation_api import (
        _check_model_downloaded,
        _missing_check_files,
        _resolve_download_plan,
    )
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    info = VIDEO_MODEL_REGISTRY[MINIMAX_MUSIC3_ID]
    plan = _resolve_download_plan(MINIMAX_MUSIC3_ID)
    ready = all(_check_model_downloaded(eid) for eid in plan)
    size = round(sum(VIDEO_MODEL_REGISTRY[eid]["size_gb"] for eid in plan), 2)
    missing = _missing_check_files(MINIMAX_MUSIC3_ID) if not ready else []
    return {
        "id": MINIMAX_MUSIC3_ID,
        "name": info["name"],
        "description": (
            f"{info['description']} Installs into ComfyUI — same files as Manage Video Models."
        ),
        "group": "music",
        "hf_repo": info["hf_repo"],
        "probe_file": None,
        "size_gb": size,
        "gated": False,
        "terms_url": None,
        "installed": ready,
        "delegate": "video",
        "removable": False,
        # The song's upper limit (the node's max_duration): the model can end earlier.
        "max_duration_s": info.get("max_clip_s"),
        "missing_files": missing,
        **license_fields(MINIMAX_MUSIC3_ID),
    }


def max_duration_s(entry: Dict[str, Any]) -> Optional[float]:
    """Longest piece the model makes, declared next to it (entry or catalog)."""
    if entry.get("max_duration_s"):
        return float(entry["max_duration_s"])
    if entry.get("required_files_catalog"):
        limits = load_voice_catalog(entry["required_files_catalog"]).get("limits") or {}
        if limits.get("max_duration_s"):
            return float(limits["max_duration_s"])
    return None


def _catalog_license(entry: Dict[str, Any]) -> Dict[str, Any]:
    block = {}
    if entry.get("required_files_catalog"):
        block = load_voice_catalog(entry["required_files_catalog"]).get("license") or {}
    elif entry.get("language_pack"):
        block = _pack_of(entry).get("license") or {}
    return block if isinstance(block, dict) else {}


def license_info(entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """{name, url, note} of the license the model list prints: the entry's
    plain name, or its catalog's block."""
    block = _catalog_license(entry)
    named = entry.get("license") if isinstance(entry.get("license"), str) else None
    return {
        "name": named or block.get("name"),
        "url": block.get("url"),
        "note": block.get("note"),
    }


def license_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """``entry`` as model_license reads it: its name and its license, the
    entry's own or its files catalog's block."""
    licence = entry.get("license") or _catalog_license(entry) or None
    return {"name": entry.get("name") or entry.get("id"), "license": licence}


def license_entries():
    """``(entry, name)`` for every Audio Foundry model and language pack, as the Commercial-safe models gates
    hand them to model_license. model_license builds its index of licenses
    that can be acknowledged from this."""
    for entry in AUDIO_FOUNDRY_MODELS:
        yield license_entry(entry), entry["name"]


def commercial_block_reason(model_id: str) -> Optional[str]:
    """Why Commercial-safe models refuses ``model_id``, or None.

    None whenever the setting is off and for an id this table does not hold.
    MiniMax Music 3 is a video-registry entry and that record decides; a
    model that runs on another's parts (``requires``) is as usable as those.
    """
    if not model_license.commercial_safe_enabled():
        return None
    if model_id == MINIMAX_MUSIC3_ID:
        from backend.services import video_model_registry as vmr
        return vmr.commercial_block_reason(model_id)
    entry = next((e for e in AUDIO_FOUNDRY_MODELS if e["id"] == model_id), None)
    if not entry:
        return None
    pairs = [(license_entry(entry), entry["name"])]
    parent = next((e for e in AUDIO_FOUNDRY_MODELS if e["id"] == entry.get("requires")), None)
    if parent:
        pairs.append((license_entry(parent), parent["name"]))
    return model_license.first_block_reason(pairs)


def license_fields(model_id: str) -> Dict[str, Any]:
    """model_license.license_fields for a model list row."""
    if model_id == MINIMAX_MUSIC3_ID:
        from backend.services import video_model_registry as vmr
        return vmr.license_fields(model_id)
    entry = next((e for e in AUDIO_FOUNDRY_MODELS if e["id"] == model_id), None) or {"id": model_id}
    fields = model_license.license_fields(license_entry(entry), entry.get("name") or model_id)
    reason = commercial_block_reason(model_id)
    fields.update(model_license.block_fields(reason))
    return fields


def vram_note(entry: Dict[str, Any]) -> Optional[str]:
    """What the model holds on the GPU, from the measurement its catalog records."""
    vram = None
    if entry.get("required_files_catalog"):
        vram = load_voice_catalog(entry["required_files_catalog"]).get("vram")
    if not vram:
        return entry.get("vram_note")
    # A model that shares the card (a voice) says what it holds rather than that it takes it all.
    lead = "Takes the whole GPU while it runs" if vram.get("exclusive", True) else "Holds on the GPU while loaded"
    if not vram.get("measured"):
        return (f"{lead}: about {vram['reserve_mb'] / 1000:.1f} GB "
                f"on a {vram['card']}, an estimate not yet measured.")
    return (f"{lead}: {vram['reserve_mb'] / 1000:.1f} GB at peak, "
            f"measured on a {vram['card']}.")


def _hub_row(entry: Dict[str, Any]) -> Dict[str, Any]:
    missing = _missing_parts_of(entry)
    installed = not missing
    licence = license_info(entry)
    return {
        "id": entry["id"],
        "name": entry["name"],
        "description": entry["description"],
        "group": entry["group"],
        "hf_repo": entry["hf_repo"],
        "probe_file": entry["probe_file"],
        "size_gb": entry["size_gb"],
        "gated": bool(entry.get("gated")),
        "terms_url": entry.get("terms_url"),
        "license": licence["name"],
        "license_url": licence["url"],
        "license_note": licence["note"],
        **license_fields(entry["id"]),
        "max_duration_s": max_duration_s(entry),
        "vram_note": vram_note(entry),
        "optional": bool(entry.get("optional")),
        # A Kokoro language add-on rather than a model of its own.
        "language_pack": bool(entry.get("language_pack")),
        # Manage models offers Remove (backend/services/audio_foundry_removal.py).
        "removable": not entry.get("language_pack"),
        "installed": installed,
        "delegate": None,
        "missing_files": missing,
        "incomplete_files": {} if installed else incomplete_hub_files(entry),
        # Set when the environment was built for graphics cards this machine no longer has,
        # when no torch build the model can use serves the card here, or when an earlier
        # install of a model that has since moved on needs a reinstall.
        "environment_note": None if installed else (
            environment_card_note(entry) or card_refusal(entry) or reinstall_note(entry)),
    }


def _listed(entry: Dict[str, Any]) -> bool:
    """Whether Manage models shows the entry: not one marked unlisted, and not
    one that serves a feature that is switched off."""
    if not entry.get("listed", True):
        return False
    if entry.get("listed_with") == "sing_in_voice":
        from backend.services import sing_in_voice
        return sing_in_voice.enabled()
    return True


def list_models() -> Dict[str, Any]:
    models = [_hub_row(e) for e in AUDIO_FOUNDRY_MODELS if _listed(e)]
    try:
        models.append(_minimax_row())
    except Exception as e:
        logger.warning("MiniMax Music 3 row failed: %s", e)
    installed = [m["id"] for m in models if m["installed"]]
    defaults = {"music": default_music_model(installed), "fx": default_fx_model(installed)}
    return {"plugin": plugin_snapshot(), "models": models, "defaults": defaults}


def installed_default_music_model() -> str:
    """default_music_model() for this machine, checking no further than it has to."""
    def _installed(model_id: str) -> bool:
        # A default never lands on a model Commercial-safe models refuses.
        if commercial_block_reason(model_id):
            return False
        if model_id != MINIMAX_MUSIC3_ID:
            return not missing_parts(model_id)
        try:
            return bool(_minimax_row()["installed"])
        except Exception as e:
            logger.warning("MiniMax Music 3 install check failed: %s", e)
            return False

    return next((m for m in MUSIC_DEFAULT_ORDER if _installed(m)), MUSIC_CATALOG_DEFAULT)


def installed_default_fx_model() -> str:
    """default_fx_model() for this machine, checking no further than it has to."""
    return next(
        (m for m in FX_DEFAULT_ORDER if not commercial_block_reason(m) and not missing_parts(m)),
        FX_CATALOG_DEFAULT,
    )


def generation_block_reason(kind: str, model: Optional[str] = None) -> Optional[str]:
    """Why Commercial-safe models refuses a "music", "fx" or "voice" request, or None.

    ``model`` is the one the request names. Without one, music and sound run
    their catalog default in the sidecar, so that model is the one checked;
    a voice request lets the sidecar choose among the installed engines and
    is refused only when the setting leaves it none.
    """
    if not model_license.commercial_safe_enabled():
        return None
    if model:
        return commercial_block_reason(model)
    if kind == "music":
        return commercial_block_reason(MUSIC_CATALOG_DEFAULT)
    if kind == "fx":
        return commercial_block_reason(FX_CATALOG_DEFAULT)
    engines = [e for e in AUDIO_FOUNDRY_MODELS
               if e.get("group") == "voice" and not e.get("language_pack")]
    reasons = [commercial_block_reason(e["id"]) for e in engines]
    return reasons[0] if reasons and all(reasons) else None


def download_status() -> Dict[str, Any]:
    with _download_lock:
        st = dict(_download_state)
    if st.get("delegated") == "video":
        return _video_status_as_audio(st)
    return {"success": True, **{k: v for k, v in st.items() if k != "delegated"}}


def _video_status_as_audio(fallback: Dict[str, Any]) -> Dict[str, Any]:
    from backend.api import batch_video_generation_api as video_api

    with video_api._video_model_download_lock:
        vs = dict(video_api._video_model_download_status)
    return {
        "success": True,
        "is_downloading": bool(vs.get("is_downloading")),
        "current_id": vs.get("current_model") or fallback.get("current_id"),
        "progress": vs.get("progress") or 0,
        "status": vs.get("status") or "idle",
        "speed_mbps": vs.get("speed_mbps") or 0,
        "downloaded_gb": vs.get("downloaded_gb") or 0,
        "total_gb": vs.get("total_gb") or fallback.get("total_gb") or 0,
        "error": vs.get("error"),
        # The video downloader's run, so a reader of both routes counts it once.
        "delegated_to": "video",
    }


def _hf_repo_cache_dir(repo_id: str) -> Path:
    from backend.services.local_weights import hf_repo_cache_dir
    return hf_repo_cache_dir(repo_id)


def _dir_bytes(d: Path) -> int:
    total = 0
    if not d.exists():
        return 0
    # snapshots/<rev>/ holds symlinks into blobs/; count each blob once.
    for f in d.rglob("*"):
        try:
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def start_download(model_id: str) -> tuple:
    """Start an Install. Returns (payload_dict, http_status)."""
    global _download_epoch

    entry = get_entry(model_id)
    if not entry:
        return {"success": False, "error": f"unknown model id: {model_id}"}, 400

    blocked = commercial_block_reason(model_id)
    if blocked:
        return {"success": False, "error": str(blocked), "error_kind": "license_not_commercial",
                "license": model_license.refusal_details(blocked)}, 409

    # download_status(), not the raw state: a MiniMax Install hands the run to
    # the video downloader and never clears its own is_downloading, so the
    # raw flag would refuse every later Install until the backend restarts.
    st = download_status()
    if st.get("is_downloading"):
        return {
            "success": False,
            "error": f"already downloading {st.get('current_id')}",
        }, 409

    if entry.get("delegate") == "video" or model_id == MINIMAX_MUSIC3_ID:
        return _start_minimax_download()

    hub_entry = next(e for e in AUDIO_FOUNDRY_MODELS if e["id"] == model_id)
    if hub_entry.get("gated") and not hf_token_present():
        terms = hub_entry.get("terms_url") or f"https://huggingface.co/{hub_entry['hf_repo']}"
        return {
            "success": False,
            "error": (
                f"{hub_entry['name']} is gated on Hugging Face. "
                f"1) Accept terms at {terms}. "
                "2) Set HF_TOKEN in .env and restart the backend."
            ),
        }, 400

    if not missing_parts(model_id):
        return {
            "success": True,
            "already_installed": True,
            "id": model_id,
        }, 200

    required = hub_entry.get("requires")
    if required and missing_parts(required):
        return {
            "success": False,
            "needs_install": required,
            "error": f"Install {get_entry(required)['name']} first; {hub_entry['name']} runs on its parts.",
        }, 400

    unsupported = environment_supported(hub_entry)
    if unsupported:
        return {"success": False, "error": unsupported}, 400

    refused = install_network_refusal(hub_entry)
    if refused is not None:
        return refused.to_dict(), na.HTTP_STATUS

    with _download_lock:
        _download_epoch += 1
        epoch = _download_epoch
        _download_state.update({
            "is_downloading": True,
            "current_id": model_id,
            "progress": 0,
            "status": "starting",
            "speed_mbps": 0,
            "downloaded_gb": 0,
            "total_gb": float(hub_entry["size_gb"]),
            "error": None,
            "delegated": None,
            "updated_at": time.time(),
            "epoch": epoch,
        })

    threading.Thread(
        target=_run_install,
        args=(hub_entry, epoch),
        daemon=True,
        name=f"audio-foundry-dl-{model_id}",
    ).start()
    return {"success": True, "status": "started", "id": model_id}, 200


def install_network_refusal(entry: Dict[str, Any]) -> Optional[na.NetworkAccessBlocked]:
    """Why Network Access stops ``entry``'s Install, or None. Weights come
    from the Hub; a missing environment or package comes from PyPI and the
    environment script's sources, which need the internet, as do a language
    pack's files (GitHub releases and the Hub). A direct_download entry's
    files come from the addresses its catalog names, so those are checked."""
    if missing_environment(entry) or missing_venv_packages(entry) or missing_pack_files(entry):
        try:
            na.require_mode(na.INTERNET, "model-install")
        except na.NetworkAccessBlocked as exc:
            return exc
    missing = missing_hub_files(entry)
    if missing and entry.get("direct_download"):
        details = load_voice_catalog(entry["required_files_catalog"])["file_details"]
        for name in missing:
            refused = na.check(details[name]["url"], "model-install")
            if refused is not None:
                return refused
        return None
    if missing:
        return na.check(na.hugging_face_url(), "model-install")
    return None


def _start_minimax_download() -> tuple:
    from backend.api.batch_video_generation_api import start_video_model_download

    resp, status = start_video_model_download(MINIMAX_MUSIC3_ID)
    body = resp.get_json() if hasattr(resp, "get_json") else {}
    if body.get("code") == na.CODE:
        return body, status
    if status == 409:
        err = (body.get("error") or {}).get("message") or body.get("error") or "already downloading"
        return {"success": False, "error": err}, 409
    if status != 200 or not body.get("success"):
        err = (body.get("error") or {}).get("message") or body.get("error") or "download failed"
        return {"success": False, "error": err}, status or 500

    data = body.get("data") or {}
    message = (body.get("message") or data.get("message") or "").lower()
    if data.get("already_installed") or "already installed" in message:
        return {"success": True, "already_installed": True, "id": MINIMAX_MUSIC3_ID}, 200

    with _download_lock:
        _download_state.update({
            "is_downloading": True,
            "current_id": MINIMAX_MUSIC3_ID,
            "progress": 0,
            "status": "starting",
            "speed_mbps": 0,
            "downloaded_gb": 0,
            "total_gb": float((_minimax_row() or {}).get("size_gb") or 11.09),
            "error": None,
            "delegated": "video",
            "updated_at": time.time(),
        })
    return {"success": True, "status": "started", "id": MINIMAX_MUSIC3_ID}, 200


class VenvInstallFailed(RuntimeError):
    """pip could not add a package to the plugin venv (not a Hugging Face error)."""


class EnvironmentBuildFailed(VenvInstallFailed):
    """A model's own Python environment could not be built."""


def build_model_environment(entry: Dict[str, Any]) -> None:
    """Run the entry's environment script; its output goes to logs/<id>_install.log."""
    script = PLUGIN_SOURCE_DIR / entry["environment_script"]
    log_path = REPO_ROOT / "logs" / f"{entry['id']}_install.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # The backend's own interpreter settings must not leak into the build.
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    try:
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.run(
                ["bash", str(script)], stdout=log, stderr=subprocess.STDOUT,
                cwd=str(REPO_ROOT), env=env, timeout=_ENV_BUILD_TIMEOUT_SECONDS,
            )
    except subprocess.TimeoutExpired as e:
        raise EnvironmentBuildFailed(
            f"Building the {entry['name']} environment took over "
            f"{_ENV_BUILD_TIMEOUT_SECONDS // 60} minutes and was stopped. See {log_path}."
        ) from e
    except OSError as e:
        raise EnvironmentBuildFailed(f"Could not run {script.name}: {e}") from e
    if proc.returncode != 0:
        lines = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        reason = next((ln.split("FAILED:", 1)[1].strip() for ln in reversed(lines) if "FAILED:" in ln),
                      lines[-1] if lines else f"exit {proc.returncode}")
        raise EnvironmentBuildFailed(
            f"Building the {entry['name']} environment failed: {reason}. Full log: {log_path}"
        )
    if missing_environment(entry):
        raise EnvironmentBuildFailed(
            f"{script.name} finished but the {entry['name']} environment is not complete. See {log_path}."
        )


def pip_install_into_plugin_venv(wheel: str) -> None:
    """``pip install --no-deps <wheel>`` with the plugin venv's interpreter.

    --no-deps: the wheel is a data package, and a resolver pass here could
    move torch or diffusers off the versions start.sh settled on. The wheel
    URL carries its sha256, which pip checks.
    """
    python = plugin_venv_python()
    if python is None:
        raise VenvInstallFailed(
            "Audio Foundry has no venv yet; start the plugin once, then Install again"
        )
    try:
        proc = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-deps", "--disable-pip-version-check", wheel],
            capture_output=True, text=True, timeout=_PIP_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VenvInstallFailed(f"pip could not run in the Audio Foundry venv: {e}") from e
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise VenvInstallFailed(f"pip could not install {wheel.split('#', 1)[0]}: {tail}")


def pip_install_requirements_into_plugin_venv(requirements: Path) -> None:
    """``pip install --no-deps --require-hashes -r <file>`` with the plugin venv's interpreter.

    The file pins every package it names with the sha256 of each release file,
    so pip installs exactly those or stops. --no-deps for the reason above.
    """
    python = plugin_venv_python()
    if python is None:
        raise VenvInstallFailed(
            "Audio Foundry has no venv yet; start the plugin once, then Install again"
        )
    try:
        proc = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-deps", "--require-hashes",
             "--disable-pip-version-check", "-r", str(requirements)],
            capture_output=True, text=True, timeout=_PIP_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VenvInstallFailed(f"pip could not run in the Audio Foundry venv: {e}") from e
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise VenvInstallFailed(f"pip could not install {requirements.name}: {tail}")


def _expected_sha256(entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """``{file: sha256}`` the entry's catalog records, or {} when it records none."""
    if entry.get("voice_catalog"):
        cat = load_voice_catalog(entry["voice_catalog"])
        expected = {cat["weights_file"]: cat.get("weights_sha256")}
        for group in cat["groups"]:
            for voice in group["voices"]:
                expected[cat["voice_file"].format(voice=voice["id"])] = voice.get("sha256")
        return expected
    if entry.get("required_files_catalog"):
        cat = load_voice_catalog(entry["required_files_catalog"])
        if not cat.get("verify_published_files"):
            return {}
        return {name: d.get("sha256") for name, d in (cat.get("file_details") or {}).items()}
    return {}


def checksum_mismatches(entry: Dict[str, Any]) -> List[str]:
    """Files whose sha256 differs from the one the entry's catalog records."""
    expected = _expected_sha256(entry)
    if not expected:
        return []
    import hashlib

    wrong = []
    for name, digest in expected.items():
        path = _hub_file_path(entry, name)
        if not digest or path is None or not path.is_file():
            continue
        sha = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                sha.update(block)
        if sha.hexdigest() != digest:
            wrong.append(name)
    return wrong


_PACK_READ_TIMEOUT_SECONDS = 60


def download_pack_file(url: str, dest: Path, size: int, sha256: str, on_bytes=None) -> None:
    """Fetch one language-pack file to ``dest``, checked against its published size and sha256.

    It is written under a .part name and renamed only once both match, so an
    interrupted or altered download never sits under the name generation reads.
    """
    import hashlib
    import urllib.request

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    got = 0
    try:
        with urllib.request.urlopen(url, timeout=_PACK_READ_TIMEOUT_SECONDS) as resp, part.open("wb") as out:
            for block in iter(lambda: resp.read(1024 * 1024), b""):
                out.write(block)
                digest.update(block)
                got += len(block)
                if on_bytes is not None:
                    on_bytes(len(block))
        if got != size:
            raise RuntimeError(f"{dest.name} arrived as {got} bytes; its release says {size}. Click Install to retry.")
        if digest.hexdigest() != sha256:
            raise RuntimeError(f"{dest.name} does not match its published checksum. Click Install to retry.")
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def _install_pack_files(entry: Dict[str, Any], on_bytes=None) -> None:
    """Download the pack files missing here; an archive is unpacked into its folder."""
    import shutil
    import zipfile

    pack = _pack_of(entry)
    folder = REPO_ROOT / pack["local_dir"]
    missing = set(missing_pack_files(entry))
    for name, spec in (pack.get("files") or {}).items():
        target = spec.get("unpack_to")
        wanted = [f"{target}/{inner}" for inner in spec["unpacked"]] if target else [name]
        if not missing.intersection(wanted):
            continue
        dest = folder / name
        download_pack_file(spec["url"], dest, int(spec["bytes"]), spec["sha256"], on_bytes)
        if target:
            staging = folder / f".{target}.unpacking"
            shutil.rmtree(staging, ignore_errors=True)
            with zipfile.ZipFile(dest) as archive:
                archive.extractall(staging)
            shutil.rmtree(folder / target, ignore_errors=True)
            os.replace(staging, folder / target)
            dest.unlink()


class DirectDownloadFailed(RuntimeError):
    """A file fetched from the address its catalog names did not arrive whole."""


_DIRECT_CONNECT_TIMEOUT_S = 15
_DIRECT_READ_TIMEOUT_S = 60


def download_direct_files(entry: Dict[str, Any], folder: Path, stopped=None) -> None:
    """Fetch the entry's missing files, each from ``file_details[name]["url"]`` in its catalog.

    A file is written as ``<name>.part`` and takes its name only once its length and
    sha256 match the catalog, so a cut-short or altered download is never read as
    the model. ``stopped`` is asked between blocks and ends the fetch when true.
    """
    import hashlib

    import requests

    details = load_voice_catalog(entry["required_files_catalog"])["file_details"]
    for name in missing_hub_files(entry):
        spec = details[name]
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        sha = hashlib.sha256()
        size = 0
        try:
            with requests.get(spec["url"], stream=True,
                              timeout=(_DIRECT_CONNECT_TIMEOUT_S, _DIRECT_READ_TIMEOUT_S)) as response:
                response.raise_for_status()
                with open(part, "wb") as fh:
                    for block in response.iter_content(chunk_size=1024 * 1024):
                        if stopped is not None and stopped():
                            raise DirectDownloadFailed(f"The download of {name} was stopped.")
                        fh.write(block)
                        sha.update(block)
                        size += len(block)
                        if size > int(spec["bytes"]):
                            break
            if size != int(spec["bytes"]) or sha.hexdigest() != spec["sha256"]:
                raise DirectDownloadFailed(
                    f"{name} from {spec['url']} is not the file this install expects "
                    f"({size} bytes; {spec['bytes']} with sha256 {spec['sha256'][:12]}… expected). "
                    "Click Install to fetch it again."
                )
            os.replace(part, target)
        except requests.RequestException as e:
            raise DirectDownloadFailed(f"Could not download {name} from {spec['url']}: {e}") from e
        finally:
            try:
                part.unlink()
            except OSError:
                pass


def _run_pack_install(entry: Dict[str, Any], epoch: int) -> None:
    """Install thread for a language pack: one pip run, then any model files it names."""
    def _update(**kw) -> None:
        with _download_lock:
            if _download_state.get("epoch") == epoch:
                _download_state.update(kw)
                _download_state["updated_at"] = time.time()

    try:
        _update(status="installing")
        for requirements in sorted({p["requirements"] for p in missing_venv_packages(entry)}):
            pip_install_requirements_into_plugin_venv(PLUGIN_SOURCE_DIR / requirements)
        leftover = missing_venv_packages(entry)
        if leftover:
            raise VenvInstallFailed(
                f"pip finished but {leftover[0]['package']} is still not in the Audio Foundry venv"
            )
        if missing_pack_files(entry):
            total = sum(int(f["bytes"]) for f in (_pack_of(entry).get("files") or {}).values()) or 1
            done = {"bytes": 0, "started": time.time()}

            def _progress(n: int) -> None:
                done["bytes"] += n
                elapsed = max(time.time() - done["started"], 0.1)
                _update(status="downloading", progress=min(int(done["bytes"] * 100 / total), 99),
                        downloaded_gb=round(done["bytes"] / 1024**3, 2),
                        speed_mbps=round(done["bytes"] / 1024**2 / elapsed, 1))

            _update(status="downloading")
            _install_pack_files(entry, _progress)
            still = missing_pack_files(entry)
            if still:
                raise RuntimeError(f"Install of {entry['name']} finished but {still[0]} is still missing")
        _update(progress=100, downloaded_gb=float(entry["size_gb"]), status="completed",
                is_downloading=False)
        logger.info("Audio Foundry language pack installed: %s", entry["id"])
    except Exception as e:
        logger.error("Audio Foundry language pack install failed: %s", e, exc_info=True)
        _update(status="failed", error=str(e), progress=0, is_downloading=False)
    finally:
        _update(is_downloading=False)


def _run_install(entry: Dict[str, Any], epoch: int) -> None:
    """Install thread: the model's own environment when it has one, the repo
    snapshot (or, for a direct_download entry, the files at the addresses its
    catalog names) when files are missing, then venv packages."""
    if entry.get("language_pack"):
        _run_pack_install(entry, epoch)
        return
    os.environ.setdefault(_HF_XET_ENV, "1")
    repo_id = entry["hf_repo"]
    local = local_weights_dir(entry)
    dest = local if local is not None else _hf_repo_cache_dir(repo_id)
    dest.mkdir(parents=True, exist_ok=True)
    direct = bool(entry.get("direct_download"))
    if direct:
        # A .part left by a killed install would count as progress already made.
        for stale in dest.rglob("*.part"):
            try:
                stale.unlink()
            except OSError:
                pass
    baseline = _dir_bytes(dest)
    total_bytes = int(float(entry["size_gb"]) * 1024**3) or 1
    started = time.time()
    stalled = threading.Event()
    last_repo = repo_id

    def _is_current() -> bool:
        return _download_state.get("epoch") == epoch

    def _update(**kw) -> bool:
        with _download_lock:
            if not _is_current():
                return False
            _download_state.update(kw)
            _download_state["updated_at"] = time.time()
            return True

    stop_monitor = threading.Event()

    def _monitor() -> None:
        last_bytes = -1
        last_change = time.time()
        while not stop_monitor.is_set():
            try:
                downloaded = max(0, _dir_bytes(dest) - baseline)
                now = time.time()
                if downloaded != last_bytes:
                    last_bytes = downloaded
                    last_change = now
                elif (now - last_change) > _DOWNLOAD_STALL_SECONDS:
                    stalled.set()
                    # is_downloading stays True until the worker exits (finally
                    # below), so a retry cannot start a second snapshot_download
                    # into the same cache directory.
                    _update(
                        status="failed",
                        progress=0,
                        error=(
                            f"Download stalled — no progress for {_DOWNLOAD_STALL_SECONDS}s. "
                            "Check your network and click Install to retry."
                        ),
                    )
                    stop_monitor.set()
                    break
                elapsed = max(now - started, 0.1)
                speed = (downloaded / (1024 * 1024)) / elapsed
                pct = min(int((downloaded / max(total_bytes, 1)) * 100), 99)
                _update(
                    status="downloading",
                    progress=pct,
                    speed_mbps=round(speed, 1),
                    downloaded_gb=round(downloaded / 1024**3, 2),
                )
            except Exception:
                pass
            stop_monitor.wait(1.0)

    monitor = threading.Thread(target=_monitor, daemon=True)

    def _stop_monitor() -> None:
        stop_monitor.set()
        if monitor.ident is not None:
            monitor.join(timeout=2)

    try:
        if missing_environment(entry):
            # Before the monitor starts: the build writes nothing under dest,
            # which the monitor would report as a stall.
            _update(status="installing")
            build_model_environment(entry)
        _update(status="downloading")
        started = time.time()
        monitor.start()
        fetched = bool(missing_hub_files(entry))
        if fetched and direct:
            _discard_incomplete_hub_files(entry)
            download_direct_files(entry, local, stopped=stalled.is_set)
        elif fetched:
            from huggingface_hub import snapshot_download

            _discard_incomplete_hub_files(entry)

            pinned: Dict[str, Any] = {}
            if local is not None:
                cat = load_voice_catalog(entry["required_files_catalog"])
                pinned = {"revision": cat.get("hf_revision"),
                          "local_dir": str(local / cat.get("hf_subdir", ""))}
            snapshot_download(
                repo_id=repo_id,
                allow_patterns=entry.get("allow_patterns"),
                ignore_patterns=entry.get("ignore_patterns"),
                **pinned,
            )
        still_missing = missing_hub_files(entry)
        if still_missing:
            raise RuntimeError(
                f"Download of {entry['id']} finished but {still_missing[0]} is still missing"
            )
        # A direct download is checked against its sha256 before it takes its name.
        corrupt = checksum_mismatches(entry) if fetched and not direct else []
        if corrupt:
            raise RuntimeError(
                f"Download of {entry['id']} finished but {corrupt[0]} does not match its "
                "published checksum. Click Install to fetch it again."
            )
        if stalled.is_set():
            return
        # The monitor watches the download folder only. Stop it here so a quiet
        # pip run is not reported as a stall, and so a late progress tick cannot
        # overwrite the final "completed".
        _stop_monitor()
        missing_packages = missing_venv_packages(entry)
        for pkg in missing_packages:
            if "wheel" in pkg:
                _update(status="downloading", progress=99)
                pip_install_into_plugin_venv(pkg["wheel"])
        for requirements in sorted({p["requirements"] for p in missing_packages if "requirements" in p}):
            _update(status="downloading", progress=99)
            pip_install_requirements_into_plugin_venv(PLUGIN_SOURCE_DIR / requirements)
        leftover = missing_venv_packages(entry)
        if leftover:
            raise VenvInstallFailed(
                f"pip finished but {leftover[0]['package']} is still not in the Audio Foundry venv"
            )
        _update(
            progress=100,
            downloaded_gb=float(entry["size_gb"]),
            status="completed",
            is_downloading=False,
        )
        logger.info("Audio Foundry model downloaded: %s", entry["id"])
    except Exception as e:
        logger.error("Audio Foundry download failed: %s", e, exc_info=True)
        if not stalled.is_set():
            from backend.services.video_model_registry import classify_hf_download_error
            _update(
                status="failed",
                error=(str(e) if isinstance(e, (VenvInstallFailed, DirectDownloadFailed))
                       else classify_hf_download_error(e, repo_id=last_repo)),
                progress=0,
                is_downloading=False,
            )
    finally:
        _stop_monitor()
        with _download_lock:
            if _download_state.get("epoch") == epoch and _download_state.get("is_downloading"):
                _download_state["is_downloading"] = False
                _download_state["updated_at"] = time.time()
