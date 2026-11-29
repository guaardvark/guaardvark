"""Trigger words a LoRA's author declared, read at Look-up and kept on its catalog entry.

Two places name them explicitly:

  the model card    ``instance_prompt`` (written by the diffusers DreamBooth/LoRA
                    trainers and the Hub's LoRA card templates), or a
                    ``trigger_word(s)`` / ``trigger_phrase`` field
  the file header   ``__metadata__`` keys that name a trigger: ``trigger_word``,
                    ``trigger_phrase``, ``instance_prompt``, also under a namespace
                    (``modelspec.trigger_phrase``) or with kohya's ``ss_`` prefix

Kohya's ``ss_tag_frequency`` and ``ss_dataset_dirs`` are caption statistics, not a
declared trigger, and are not read. Card templates fill ``instance_prompt`` with
placeholders ("none", "--preview"); those are dropped.

The words are shown to the person, who inserts one into the prompt with a click;
nothing here edits a prompt.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

MAX_TRIGGER_WORDS = 8
# Longer than this is a sample prompt, not a trigger.
MAX_TRIGGER_CHARS = 80

CARD_FIELDS = ("instance_prompt", "trigger_word", "trigger_words", "trigger_phrase", "trigger_phrases")
# Header keys, compared on the last dotted segment with any "ss_" prefix dropped.
_HEADER_FIELDS = frozenset({
    "trigger_word", "trigger_words", "trigger_phrase", "trigger_phrases",
    "instance_prompt", "activation_text",
})
_PLACEHOLDERS = frozenset({
    "none", "null", "nil", "n/a", "na", "nan", "tbd", "todo", "no", "false", "unknown",
    "no trigger", "no trigger word", "no trigger words", "not needed", "not required",
})


def normalize_trigger_words(*sources) -> list:
    """A short de-duplicated list of trimmed trigger strings from ``sources``.

    Each source is a string, a list of strings, or a JSON list in a string. A
    string holding several comma-separated triggers ("Pixel Art, PixArFK") is
    split. The first spelling of a word wins; at most ``MAX_TRIGGER_WORDS``.
    """
    out: list = []
    seen: set = set()
    for value in _flatten(sources):
        for part in re.split(r"[,\n]", value):
            word = part.strip().strip("\"'`").strip()
            word = word.rstrip(".").strip()
            if not _is_trigger(word):
                continue
            key = word.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(word)
            if len(out) >= MAX_TRIGGER_WORDS:
                return out
    return out


def _flatten(values) -> Iterable[str]:
    for value in values:
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            yield from _flatten(value)
        elif isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = None
                if isinstance(parsed, list):
                    yield from _flatten(parsed)
                    continue
            yield text


def _is_trigger(word: str) -> bool:
    if not word or len(word) > MAX_TRIGGER_CHARS:
        return False
    if word.casefold() in _PLACEHOLDERS:
        return False
    # "--preview" and other command-line flags left in card templates.
    if word.startswith("-"):
        return False
    return any(ch.isalnum() for ch in word)


def card_trigger_words(card) -> list:
    """Trigger words from a model card's data (a dict or a ModelCardData)."""
    if card is None:
        return []
    if not isinstance(card, dict):
        to_dict = getattr(card, "to_dict", None)
        card = to_dict() if callable(to_dict) else {k: getattr(card, k, None) for k in CARD_FIELDS}
    return normalize_trigger_words(*(card.get(name) for name in CARD_FIELDS))


def header_trigger_words(metadata: Optional[dict]) -> list:
    """Trigger words from a safetensors ``__metadata__`` dict."""
    if not isinstance(metadata, dict):
        return []
    values = []
    for key, value in metadata.items():
        name = str(key).lower().rsplit(".", 1)[-1]
        if name.startswith("ss_"):
            name = name[len("ss_"):]
        if name in _HEADER_FIELDS:
            values.append(value)
    return normalize_trigger_words(*values)


def hf_header_trigger_words(hf_repo: str, filename: str, revision: str = "main") -> list:
    """``header_trigger_words`` for a .safetensors file on the Hub, reading only its header.

    Empty when the header cannot be read (gated repo, network); trigger words
    are shown when known and never required.
    """
    if not filename or not filename.lower().endswith(".safetensors"):
        return []
    try:
        from huggingface_hub import HfApi

        meta = HfApi().parse_safetensors_file_metadata(hf_repo, filename, revision=revision)
    except Exception as e:  # noqa: BLE001 — an unread header means no words, not an error
        logger.info("Could not read the header metadata of %s/%s: %s", hf_repo, filename, e)
        return []
    return header_trigger_words(getattr(meta, "metadata", None))
