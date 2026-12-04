"""Numbered passages for prompts, and verbatim quotes built from sentence ids.

The model never types a quote. It names a passage number and sentence ids; the quote is then cut from the
stored chunk text, so every quote is an exact excerpt (CE re-checks it against the database). Passage text
is escaped and wrapped as data: instructions inside a passage have no special standing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .retrieval import Ranked
from .text import has_forbidden_controls, normalize_ws, sentence_spans, support

MAX_QUOTE_CHARS = 500
MIN_QUOTE_CHARS = 20


@dataclass
class Passage:
    number: int
    ranked: Ranked
    spans: list[tuple[int, int]]

    @property
    def chunk(self):
        return self.ranked.chunk

    def sentence(self, index: int) -> str:
        s, e = self.spans[index]
        return self.chunk.text[s:e]


def make_passages(items: list[Ranked]) -> list[Passage]:
    passages = []
    for n, item in enumerate(items, start=1):
        spans = sentence_spans(item.chunk.text) or [(0, len(item.chunk.text))]
        passages.append(Passage(n, item, spans))
    return passages


def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def locator_label(locator: dict) -> str:
    if "page" in locator:
        return f"page {locator['page']}"
    if "slide" in locator:
        return f"slide {locator['slide']}"
    return f"section {locator.get('section') or locator.get('heading') or ''}".strip()


def render(passages: list[Passage]) -> str:
    blocks = []
    for p in passages:
        lines = [f'<passage n="{p.number}" origin="{p.chunk.origin}" location="{_escape(locator_label(p.chunk.locator))}">']
        for i in range(len(p.spans)):
            lines.append(f'<s id="{i + 1}">{_escape(p.sentence(i))}</s>')
        lines.append("</passage>")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def quote(p: Passage, sentence_ids: list[int], min_chars: int = MIN_QUOTE_CHARS) -> str | None:
    """A verbatim quote covering the named sentences (contiguous), bounded to 500 characters."""
    text = p.chunk.text
    indices = sorted({i - 1 for i in sentence_ids if isinstance(i, int) and 1 <= i <= len(p.spans)})
    if not indices:
        return None
    first, last = indices[0], indices[-1]
    start, end = p.spans[first][0], p.spans[last][1]
    if end - start > MAX_QUOTE_CHARS:
        end = p.spans[first][1]
    if end - start > MAX_QUOTE_CHARS:
        cut = text.rfind(" ", start, start + MAX_QUOTE_CHARS)
        end = cut if cut > start else start + MAX_QUOTE_CHARS
    # Too short to verify: extend with the following sentences while the quote stays within bounds.
    k = last
    while len(normalize_ws(text[start:end])) < min_chars and k + 1 < len(p.spans) \
            and p.spans[k + 1][1] - start <= MAX_QUOTE_CHARS:
        k += 1
        end = p.spans[k][1]
    value = text[start:end].strip()
    if has_forbidden_controls(value):  # CE would reject the whole response for one such quote
        return None
    if len(normalize_ws(value)) < min(min_chars, len(normalize_ws(text))):
        return None
    if min_chars and len(normalize_ws(value)) < min_chars and len(normalize_ws(text)) >= min_chars:
        return None
    return value


def best_sentence(p: Passage, claim: str, language: str) -> int:
    """1-based id of the passage sentence that shares the most content terms with the claim."""
    scores = [support(claim, p.sentence(i), language) for i in range(len(p.spans))]
    return max(range(len(scores)), key=lambda i: (scores[i], -i)) + 1
