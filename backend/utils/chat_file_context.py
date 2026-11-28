"""Which stored files chat may quote whole, and in what order.

``documents.content`` is the file's text only for files that are text on disk.
A PDF or Office file's text exists only as the passages the indexer extracted
into the vector index; rows written before the indexer stopped storing those
formats can still hold the file's raw bytes decoded as UTF-8.
"""

import os
from typing import Dict, List, Optional, Sequence, Tuple

from backend.utils import file_kinds

_SAMPLE_CHARS = 4096
# Share of replacement and control characters in the sample above which stored
# content is treated as decoded binary. Measured on a 29-row library: every
# text row (.md .txt .csv .py) had 0, every PDF/DOCX byte dump 12% or more.
_BINARY_SHARE = 0.01
_BINARY_MAGIC = ("%PDF-", "PK\x03\x04", "\x7fELF", "\ufffdPNG")


def is_parsed_format(filename: str) -> bool:
    """PDF and Office formats: read through the document parser, never as text."""
    return os.path.splitext(filename or "")[1].lower() in file_kinds.PARSED_DOCUMENT_EXTENSIONS


def looks_like_text(content: str) -> bool:
    sample = content[:_SAMPLE_CHARS]
    if sample.startswith(_BINARY_MAGIC):
        return False
    noise = sum(1 for ch in sample if ch == "\ufffd" or (ch < " " and ch not in "\t\n\r\f"))
    return noise <= len(sample) * _BINARY_SHARE


def has_stored_text(filename: str) -> bool:
    """Whether a file of this name can have its text in ``documents.content``."""
    if is_parsed_format(filename):
        return False
    return file_kinds.kind_of(filename or "") not in (file_kinds.MEDIA, file_kinds.BUILD_ARTIFACT)


def stored_text(filename: str, content: Optional[str]) -> Optional[str]:
    """``content`` when it is the file's readable text, else None."""
    if not content or not has_stored_text(filename) or not looks_like_text(content):
        return None
    return content


def retrieval_ranks(results: Sequence[dict]) -> Dict[str, int]:
    """Best position of each source file in the retriever's ranked results."""
    ranks: Dict[str, int] = {}
    for position, result in enumerate(results or []):
        metadata = result.get("metadata") or {}
        name = metadata.get("source_filename") or metadata.get("source_document")
        if name and name not in ranks:
            ranks[name] = position
    return ranks


def is_named(match_reasons: Sequence[str]) -> bool:
    """The question spells out the file's name, not just a word from it."""
    return "exact_filename" in match_reasons or "base_name" in match_reasons


def rank_candidates(candidates: List[dict], ranks: Dict[str, int]) -> List[dict]:
    """Order matched files by relevance to the question.

    Each candidate carries ``filename``, ``match_score`` and ``match_reasons``.
    Named files lead, then files the retriever found passages in (best passage
    first), then the filename score. The sort is stable, so equal candidates
    keep the order they arrived in.
    """
    def key(candidate: dict) -> Tuple[int, int, float]:
        return (
            0 if is_named(candidate["match_reasons"]) else 1,
            ranks.get(candidate["filename"], len(ranks) + 1),
            -candidate["match_score"],
        )
    return sorted(candidates, key=key)


def order_context(file_chunks: List[dict], entity_chunks: List[dict], document_chunks: List[dict],
                  prompt_slots: int = 3) -> List[dict]:
    """Merge whole-file context with retrieved passages.

    Files the user named always lead, and when there are any, no other file
    does. Otherwise a file leads only when the retriever also found passages in
    it, and only while a retrieved passage still fits in the first
    ``prompt_slots`` chunks, the ones the prompt is built from. Everything else
    follows the passages. With no passages at all, files lead as the only
    context there is.
    """
    if not document_chunks:
        return file_chunks + entity_chunks
    leading = [c for c in file_chunks if c.get("metadata", {}).get("named")]
    if not leading:
        room = max(0, prompt_slots - 1 - len(entity_chunks))
        leading = [c for c in file_chunks if c.get("metadata", {}).get("retrieved")][:room]
    trailing = [c for c in file_chunks if not any(c is lead for lead in leading)]
    return leading + entity_chunks + document_chunks + trailing
