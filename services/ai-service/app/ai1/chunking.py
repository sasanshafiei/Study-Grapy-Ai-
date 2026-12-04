"""Deterministic, source-preserving chunking.

Each chunk is a contiguous slice of exactly one section's text (revision 0009 checks
`position(chunk.text in section.text) > 0`), carries that section's ordinal, and copies the section locator
(page documents) or the verifier's section label (section documents). Sentences are packed up to a token
target with a small sentence overlap; a sentence longer than the model limit is split at word boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from .text import section_label, sentence_spans, word_spans

CHUNKER_VERSION = "sg-chunk-1"
TARGET_TOKENS = 300
OVERLAP_TOKENS = 50


@dataclass(frozen=True)
class Chunk:
    section_ordinal: int
    text: str
    locator: dict
    start: int  # character offsets inside the section text, for tests and diagnostics
    end: int


def chunk_locator(locator: dict) -> dict:
    if "page" in locator:
        return {"page": locator["page"]}
    return {"section": section_label(locator.get("heading"))}


def _units(text: str, count_tokens: Callable[[Sequence[str]], list[int]], max_tokens: int, target: int):
    """(start, end, tokens) units: sentences, with oversized sentences split into word windows."""
    spans = sentence_spans(text)
    counts = count_tokens([text[s:e] for s, e in spans])
    units = []
    for (s, e), n in zip(spans, counts):
        if n <= max_tokens:
            units.append((s, e, n))
            continue
        words = word_spans(text, s, e)
        word_counts = count_tokens([text[a:b] for a, b in words])
        window_start, last_end, total = None, s, 0
        for (a, b), k in zip(words, word_counts):
            if window_start is not None and total + k > target:
                units.append((window_start, last_end, total))
                window_start, total = None, 0
            if window_start is None:
                window_start = a
            total += k
            last_end = b
        if window_start is not None:
            units.append((window_start, last_end, total))
    return units


def chunk_section(text: str, count_tokens: Callable[[Sequence[str]], list[int]], max_tokens: int,
                  target: int = TARGET_TOKENS, overlap: int = OVERLAP_TOKENS) -> list[tuple[int, int]]:
    target = min(target, max_tokens)
    units = _units(text, count_tokens, max_tokens, target)
    chunks: list[tuple[int, int]] = []
    i = 0
    while i < len(units):
        j, total = i, 0
        while j < len(units) and (j == i or total + units[j][2] <= target):
            total += units[j][2]
            j += 1
        chunks.append((units[i][0], units[j - 1][1]))
        if j >= len(units):
            break
        # Start the next chunk a few sentences back (overlap), always moving forward, and only as far back
        # as still leaves room for the unit that did not fit (otherwise chunks would repeat without progress).
        k, carried = j, 0
        while (k - 1 > i and carried + units[k - 1][2] <= overlap
               and carried + units[k - 1][2] + units[j][2] <= target):
            k -= 1
            carried += units[k][2]
        i = k
    return chunks


def chunk_sections(sections: Sequence[dict], count_tokens: Callable[[Sequence[str]], list[int]],
                   max_tokens: int) -> list[Chunk]:
    result = []
    for section in sections:
        text = section["text"]
        locator = chunk_locator(section["locator"])
        spans = chunk_section(text, count_tokens, max_tokens)
        if not spans:  # cannot happen for schema-valid (non-blank) sections; keep every section covered anyway
            stripped = text.strip()
            start = text.index(stripped)
            spans = [(start, start + len(stripped))]
        for s, e in spans:
            result.append(Chunk(section["ordinal"], text[s:e], dict(locator), s, e))
    return result
