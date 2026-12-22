"""Text helpers shared by chunking, sparse retrieval, citation quotes and the grounding checks.

Every span returned here is an exact (start, end) slice of the input, so chunks and quotes built from
spans are verbatim excerpts of the source text (the database proof and CE's quote check rely on it).
"""

from __future__ import annotations

import re
import threading
import unicodedata

# A sentence ends at . ! ? (optionally followed by closing quotes/brackets) before whitespace, at a blank
# line, or before a bullet that starts a new line. Single line breaks inside a paragraph (PDF hard wraps,
# which CE's normalizer keeps) do not end a sentence.
_BOUNDARY = re.compile(
    r"(?<=[.!?])[\"'”’)]*\s+"           # sentence punctuation then whitespace
    r"|\n[ \t]*\n\s*"                               # blank line
    r"|\n(?=[ \t]*(?:[-*•▪●–]|\d{1,2}[.)])\s)"  # new line starting a list item
)
_WHITESPACE = re.compile(r"\s+")
_WORD = re.compile(r"\w+", re.UNICODE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# Small closed-class list; content words carry the retrieval and grounding signal.
STOPWORDS = frozenset("""
a an the and or but if then else of to in on at by for with from into onto over under about as is are was were
be been being am do does did done doing have has had having it its it's this that these those there here
which who whom whose what when where why how not no nor so than too very can could should would may might
must shall will just also only both each few more most other some such own same any all i you he she we they
me him her us them my your his our their yes ve ll re s t d m o y
""".split())


def normalize_ws(value: str) -> str:
    """Whitespace normalization identical to CE's quote matching (app/chat/verify.py)."""
    return _WHITESPACE.sub(" ", value).strip()


def normalize_compare(value: str) -> str:
    """CE's comparison form for uniqueness and leak checks (app/quiz/protocol.py)."""
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", value).casefold()).strip()


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Non-empty sentence spans covering the text, each trimmed of surrounding whitespace."""
    spans = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        spans.append((start, match.start()))
        start = match.end()
    spans.append((start, len(text)))
    result = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            result.append((s, e))
    return result


def word_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Whitespace-delimited word spans inside text[start:end], as absolute offsets."""
    return [(start + m.start(), start + m.end()) for m in re.finditer(r"\S+", text[start:end])]


def section_label(heading: str | None) -> str:
    """Chunk locator label for section-based documents, exactly as revision 0009's verifier computes it:
    left(btrim(regexp_replace(coalesce(heading, 'Introduction'), '[[:cntrl:]]', ' ', 'g')), 40)."""
    value = _CONTROLS.sub(" ", heading if heading is not None else "Introduction")
    return value.strip(" ")[:40]


_STEMMERS = threading.local()


def _stemmer(language: str):
    """One stemmer per thread and language: a snowballstemmer object keeps the word being stemmed in its own
    attributes, so sharing one between threads (retrieval for several topics runs in parallel worker threads)
    raises IndexError or returns wrong stems."""
    import snowballstemmer  # lazy: chunking and offsets need no stemmer (CE's DB test loads this module)

    stemmers = _STEMMERS.__dict__
    if language not in stemmers:
        try:
            stemmers[language] = snowballstemmer.stemmer(language)
        except KeyError:
            stemmers[language] = snowballstemmer.stemmer("english")
    return stemmers[language]


def terms(text: str, language: str = "english", keep_stopwords: bool = False) -> list[str]:
    """Lower-cased, stemmed word tokens for BM25 and lexical grounding."""
    words = [w.casefold() for w in _WORD.findall(unicodedata.normalize("NFKC", text))]
    if not keep_stopwords:
        words = [w for w in words if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]
    return _stemmer(language).stemWords(words)


def numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in _NUMBER.findall(text)}


def support(claim: str, evidence: str, language: str = "english") -> float:
    """Share of the claim's content terms that occur in the evidence (0..1); 1.0 for a claim without terms."""
    claim_terms = set(terms(claim, language))
    if not claim_terms:
        return 1.0
    evidence_terms = set(terms(evidence, language))
    return len(claim_terms & evidence_terms) / len(claim_terms)


def has_forbidden_controls(value: str) -> bool:
    """CE's rule: controls other than newline/tab, C1 controls and lone surrogates are not valid text."""
    return any((ord(ch) < 32 and ch not in "\n\t") or 0x7F <= ord(ch) <= 0x9F or 0xD800 <= ord(ch) <= 0xDFFF
               for ch in value)


def strip_forbidden_controls(value: str) -> str:
    return "".join(" " if ((ord(ch) < 32 and ch not in "\n\t") or 0x7F <= ord(ch) <= 0x9F
                           or 0xD800 <= ord(ch) <= 0xDFFF) else ch for ch in value)
