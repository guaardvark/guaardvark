"""Phonemes for written English lines, one run per request.

Runs INSIDE plugins/audio_foundry/venv/, the only environment that has a grapheme-to-phoneme
package (misaki, which arrives with Kokoro). The backend starts it by path with that venv's
interpreter; it needs no running Audio Foundry service and no GPU.

stdin:  {"lines": ["a written line", ...]}
stdout: {"g2p": "misaki", "version": "<installed version>",
         "lines": [{"line": "a written line", "tokens": [["word", "phonemes or null"], ...]}]}
        or {"error": "<one sentence>"} with exit status 3.

It never downloads. misaki's G2P fetches the spaCy English pack when that pack is missing, so
the script refuses before building G2P when the pack is not installed. No fallback phonemizer
is given, so a word outside misaki's lexicon comes back with null phonemes and the caller
decides what to do with it.
"""
from __future__ import annotations

import json
import os
import sys

LANGUAGE_PACK = "en_core_web_sm"


def refusal(pack_installed: bool) -> str | None:
    """None when the run may go ahead, else the reason it must not."""
    if pack_installed:
        return None
    return f"The English language pack ({LANGUAGE_PACK}) is not installed in the Audio Foundry environment."


def rows(lines: list[str], g2p) -> list[dict]:
    """Each line with its tokens as [text, phonemes], phonemes None where the lexicon has none."""
    out = []
    for line in lines:
        _, tokens = g2p(line)
        out.append({"line": line, "tokens": [[token.text, token.phonemes] for token in tokens]})
    return out


def _installed(distribution: str) -> bool:
    from importlib import metadata
    try:
        metadata.distribution(distribution)
    except metadata.PackageNotFoundError:
        return False
    return True


def _fail(sentence: str) -> int:
    print(json.dumps({"error": sentence}))
    return 3


def main() -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        lines = [str(line) for line in json.load(sys.stdin)["lines"]]
    except (ValueError, KeyError, TypeError):
        return _fail('The phoneme script expects {"lines": [...]} on its input.')
    if not _installed("misaki"):
        return _fail("The phoneme package (misaki) is not installed in the Audio Foundry environment.")
    # The same check misaki makes before it downloads the pack (spacy.util.is_package).
    reason = refusal(_installed(LANGUAGE_PACK))
    if reason:
        return _fail(reason)
    from importlib import metadata
    try:
        from misaki import en
        g2p = en.G2P(trf=False, british=False, fallback=None)
        result = rows(lines, g2p)
    except Exception as exc:  # the parent falls back to spelling on any failure here
        return _fail(f"The phoneme package could not read the lines ({type(exc).__name__}: {exc}).")
    print(json.dumps({"g2p": "misaki", "version": metadata.version("misaki"), "lines": result},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
