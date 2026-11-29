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

An ``instance_prompt`` or ``trigger_phrase`` is one trained phrase, commas and
all ("in the style of TOK, watercolor"), and is kept whole. Only the
``trigger_word(s)`` fields, which authors pack with a list ("Pixel Art,
PixArFK"), are split on commas.

The words are shown to the person and never added to a prompt automatically;
nothing here edits a prompt.
"""

from __future__ import annotations

import json
import re
from typing import Iterable, Optional

MAX_TRIGGER_WORDS = 8
# Longer than this is a sample prompt, not a trigger.
MAX_TRIGGER_CHARS = 80

CARD_FIELDS = ("instance_prompt", "trigger_word", "trigger_words", "trigger_phrase", "trigger_phrases")
# Header keys, compared on the last dotted segment with any "ss_" prefix dropped.
_HEADER_FIELDS = frozenset({
    "trigger_word", "trigger_words", "trigger_phrase", "trigger_phrases",
    "instance_prompt", "activation_text",
})
# Fields whose one string is often a comma-separated list of triggers.
_LIST_FIELDS = frozenset({"trigger_word", "trigger_words", "trigger_phrases"})
_PLACEHOLDERS = frozenset({
    "none", "null", "nil", "n/a", "na", "nan", "tbd", "todo", "no", "false", "unknown",
    "no trigger", "no trigger word", "no trigger words", "not needed", "not required",
})


def normalize_trigger_words(*sources, split_commas: bool = False) -> list:
    """A short de-duplicated list of trimmed trigger strings from ``sources``.

    Each source is a string, a list of strings, or a JSON list in a string.
    Lines are separate triggers; with ``split_commas`` so are the parts of a
    comma-separated string. The first spelling of a word wins; at most
    ``MAX_TRIGGER_WORDS``.
    """
    out: list = []
    seen: set = set()
    separators = r"[,\n]" if split_commas else r"\n"
    for value in _flatten(sources):
        for part in re.split(separators, value):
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
    return normalize_trigger_words(*(
        normalize_trigger_words(card.get(name), split_commas=name in _LIST_FIELDS) for name in CARD_FIELDS
    ))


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
            values.append(normalize_trigger_words(value, split_commas=name in _LIST_FIELDS))
    return normalize_trigger_words(*values)


def hf_header_trigger_words(hf_repo: str, filename: str, revision: str = "main") -> list:
    """``header_trigger_words`` for a .safetensors file on the Hub.

    Uses ``text_encoder_check.hf_header``, the header read the Look-up and Add
    checks already make, so it adds no request of its own. Empty when the
    header cannot be read (gated repo, network); trigger words are shown when
    known and never required.
    """
    from backend.services.text_encoder_check import hf_header

    header = hf_header(hf_repo, filename or "", revision)
    return header_trigger_words(header[1]) if header else []
