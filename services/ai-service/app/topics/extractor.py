"""Deterministic topic extraction over a course's indexed class chunks (studygraph-topics 0.2.1).

No LLM, no embeddings, no state: the same chunks give the same topics, names, queries and evidence.

1. Candidates. Each sentence is split into runs of words with only spaces between them (punctuation ends a
   run). A run is cut at closed-class words and common verbs, except "of" inside a phrase ("law of
   segregation"). Every 1..4-word slice that starts and ends with a content word is a candidate, keyed by
   its stems, so "Enzymes" and "enzyme" are one candidate.
2. Signals. How often the candidate occurs and in how many chunks; whether it is the subject a sentence
   opens with ("Ribosomes build proteins"), and whether that sentence defines it ("ATP is the main energy
   currency"; a passive "Water is split" does not); whether the text names it ("a region called the
   nucleoid", "known as"); whether a section heading (the chunk locator of section-based documents) names
   it. A heading backs only a phrase the body text uses, so a bare label such as "History" is not a topic.
   An -s word inside the opening phrase is its verb ("The Golgi apparatus packages proteins").
3. Selection. A single word needs one of the naming signals; frequency alone would make "water" a topic.
   A word that mostly occurs inside a longer candidate is absorbed by it ("membrane" by "plasma membrane"),
   and one that heads several specific terms ranks below them ("plants" below "C4 plants", "CAM plants").
   Candidates are ranked by score; one that shares half its stems with a chosen topic is skipped, so the
   map does not list one idea twice.
4. Output. The name keeps the casing the text uses mid-sentence (DNA, Golgi apparatus) and otherwise is
   sentence case. Queries are the name and the name with each concept it shares a sentence with; looser
   company, then "explained" and "overview", only fill up to the protocol's minimum of three. All are screened
   like core-api screens them. Evidence is the chunks that use the name most.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

from . import lexicon, protocol

MODEL_NAME = "studygraph-topics"
MODEL_VERSION = "0.2.1"
MAX_WORDS = 4
EVIDENCE_PER_TOPIC = 3

_TOKEN = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)
_LABEL_NUMBER = re.compile(r"[ \t]+\d")
_DETERMINERS = frozenset("the a an this these those each every all most some many its their our your".split())


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    text: str
    locator: dict


@dataclass(frozen=True)
class Topic:
    name: str
    query_candidates: tuple[str, ...]
    evidence: tuple[tuple[str, str], ...]  # (document_id, chunk_id)


@dataclass
class _Candidate:
    key: tuple[str, ...]
    occurrences: int = 0
    subject: int = 0
    heading: int = 0
    chunks: Counter = field(default_factory=Counter)
    forms: list = field(default_factory=lambda: [])  # per word: Counter of mid-sentence surface forms
    sentences: set = field(default_factory=set)
    defined: int = 0

    @property
    def words(self) -> int:
        return sum(1 for s in self.key if s != "of")


def _stemmer():
    # Per thread, like app/ai1/text.py: a snowballstemmer object is not thread-safe and extractions run in
    # worker threads (two courses can be extracted at the same time).
    from ..ai1.text import _stemmer as stemmer

    return stemmer("english")


@lru_cache(maxsize=1)
def _generic_stems() -> frozenset:
    return frozenset(_stemmer().stemWords(lexicon.GENERIC))


@lru_cache(maxsize=1)
def _verb_stems() -> frozenset:
    return frozenset(_stemmer().stemWords(lexicon.VERBS))


@lru_cache(maxsize=65536)
def _stem(word: str) -> str:
    folded = word.casefold()
    return _stemmer().stemWord(lexicon.IRREGULAR_PLURALS.get(folded, folded))


def _clean(token: str) -> str:
    token = token.replace("’", "'")
    if token.endswith("'s"):
        token = token[:-2]
    return token.strip("'-")


@lru_cache(maxsize=65536)
def _is_content(word: str) -> bool:
    folded = word.casefold()
    if len(folded) < 2 or folded in lexicon.STOP or folded.isdigit():
        return False
    if folded.endswith("ly") and len(folded) > 4 and folded not in {"family", "assembly", "anomaly", "supply"}:
        return False
    return _stem(folded) not in _verb_stems() or folded in lexicon.ADJ_NOUNS


@lru_cache(maxsize=65536)
def _is_head(word: str) -> bool:
    """A content word that may end a candidate (not an adjective or a past participle)."""
    folded = word.casefold()
    if folded.endswith("ed") and folded not in lexicon.ED_NOUNS:
        return False
    return _is_content(word) and (folded in lexicon.ADJ_NOUNS or not folded.endswith(lexicon.ADJ_SUFFIX))


def _runs(text: str) -> list[list[tuple[str, int]]]:
    """Runs of (word, start offset) separated only by whitespace."""
    runs, current, last_end = [], [], None
    for match in _TOKEN.finditer(text):
        word = _clean(match.group())
        if not word:
            continue
        if current and (last_end is None or text[last_end:match.start()].strip()):
            runs.append(current)
            current = []
        current.append((word, match.start()))
        last_end = match.end()
    if current:
        runs.append(current)
    return runs


def _segments(run: list[tuple[str, int]], verbs: frozenset = frozenset()) -> list[list[tuple[str, int]]]:
    """Cut a run at non-content words (and at the offsets in `verbs`), keeping "of" between content words."""
    segments, current = [], []
    for i, (word, start) in enumerate(run):
        inner_of = (word.casefold() == "of" and current and i + 1 < len(run) and _is_content(run[i + 1][0]))
        if (_is_content(word) and start not in verbs) or inner_of:
            current.append((word, start))
        else:
            if current:
                segments.append(current)
            current = []
    if current:
        segments.append(current)
    return segments


def _slices(segment):
    for i in range(len(segment)):
        for j in range(i + 1, min(len(segment), i + MAX_WORDS + 1) + 1):
            words = segment[i:j]
            if (words[0][0].casefold() == "of" or not _is_head(words[-1][0])
                    or sum(1 for w, _ in words if w.casefold() != "of") > MAX_WORDS):
                continue
            yield i, words


def _sentences(text: str) -> list[str]:
    from ..ai1.text import sentence_spans  # AI-1's splitter, so topics and citations see the same sentences

    return [text[s:e] for s, e in sentence_spans(text)]


def _heading_phrases(chunk: Chunk) -> list[list[tuple[str, int]]]:
    """The phrases a section heading names: whole segments only ("C4 plants", never "plants")."""
    label = chunk.locator.get("section") if isinstance(chunk.locator, dict) else None
    if not isinstance(label, str):
        return []
    phrases = []
    for run in _runs(label):
        for segment in _segments(run):
            if len(segment) <= MAX_WORDS and _is_head(segment[-1][0]) and segment[0][0].casefold() != "of":
                phrases.append(segment)
    return phrases


def _opening(runs) -> tuple[list[tuple[str, int]], tuple[str, int] | None, frozenset]:
    """The subject a sentence opens with, the word after it, and the offset of a verb wrongly inside it.

    "The cell theory states that ..." opens with "cell theory": a final -s word followed by that/the/a/...
    is the predicate's verb, not part of the noun phrase.
    """
    if not runs:
        return [], None, frozenset()
    run = list(runs[0])
    while run and run[0][0].casefold() in _DETERMINERS:
        run = run[1:]
    subject = []
    for word, start in run:
        if not _is_content(word):
            break
        subject.append((word, start))
    verbs = frozenset()
    for i in range(1, len(subject) - 1):
        word, before = subject[i][0].casefold(), subject[i - 1][0].casefold()
        if _singular_verb(word) and not _plural_noun(before):
            verbs = frozenset({subject[i][1]})
            subject = subject[:i + 1]
            break
    after = run[len(subject)] if len(subject) < len(run) else None
    last = subject[-1][0].casefold() if subject else ""
    before = subject[-2][0].casefold() if len(subject) >= 2 else ""
    if verbs or (len(subject) >= 2 and after is not None and after[0].casefold() in lexicon.AFTER_VERB
                 and (_singular_verb(last) or (_plural_noun(before) and not last.endswith("s")))):
        verbs = verbs | {subject[-1][1]}
        after, subject = subject[-1], subject[:-1]
    return subject, after, verbs


def _s_form(word: str) -> bool:
    """A word that ends in an inflectional -s (verb "packages", noun "proteins"), not "gas" or "physics"."""
    return (len(word) > 3 and word.endswith("s") and not word.endswith(lexicon.S_NOT_INFLECTED)
            and word not in lexicon.S_NOUNS)


def _singular_verb(word: str) -> bool:
    return _s_form(word)


def _plural_noun(word: str) -> bool:
    return _s_form(word) or word in lexicon.IRREGULAR_PLURALS


def _record(candidates, words, order, sentence_id):
    key = tuple(_stem(w) for w, _ in words)
    cand = candidates.get(key)
    if cand is None:
        cand = candidates[key] = _Candidate(key, forms=[Counter() for _ in words])
    cand.occurrences += 1
    cand.chunks[order] += 1
    cand.sentences.add(sentence_id)
    for slot, (word, start) in enumerate(words):
        # Sentence-initial capitals say nothing about a word's case; an acronym does.
        if start != 0 or (word.isupper() and len(word) > 1):
            cand.forms[slot][word] += 1
    return cand


def _named_terms(run) -> set[tuple[str, ...]]:
    """"a region called the nucleoid", "known as the Calvin cycle": the text names a term."""
    terms = set()
    folded = [w.casefold() for w, _ in run]
    for i, word in enumerate(folded):
        if word in lexicon.NAMING or (word == "as" and i and folded[i - 1] in {"known", "referred"}):
            rest = run[i + 1:]
            while rest and rest[0][0].casefold() in _DETERMINERS:
                rest = rest[1:]
            term = []
            for w, st in rest:
                if not _is_content(w):
                    break
                term.append((w, st))
            if 1 <= len(term) <= MAX_WORDS and _is_head(term[-1][0]):
                terms.add(tuple(_stem(w) for w, _ in term))
    return terms


def _following(runs, word) -> str | None:
    for run in runs:
        for i, item in enumerate(run):
            if item == word:
                return run[i + 1][0].casefold() if i + 1 < len(run) else None
    return None


def _participle(word: str) -> bool:
    """"is released", "are made": a passive predicate, not a definition."""
    return word.endswith("ed") or word in lexicon.PARTICIPLES


def _credit_subject(candidates, runs, subject, after) -> None:
    key = tuple(_stem(w) for w, _ in subject) if 1 <= len(subject) <= MAX_WORDS else None
    if key not in candidates or not _is_head(subject[-1][0]):
        return
    cand = candidates[key]
    if after is None or after[0].casefold() not in lexicon.DEFINING:
        cand.subject += 1  # "Ribosomes build proteins"
        return
    following = _following(runs, after)
    if following is None or not _participle(following):
        cand.subject += 1
        cand.defined += 1  # "ATP is the main energy currency"
    elif cand.words > 1:
        cand.subject += 1  # "The electron transport chain is located ..."; not "Water is split"


def _label(sentence: str, subject, after) -> bool:
    """A subject whose word run stops at a number labels a heading ("Week 1 notes", "Chapter 2"), it opens no sentence.

    PDF headings rarely end with a full stop, so the splitter joins them to the next sentence.
    """
    if after is not None or not subject:
        return False
    word, start = subject[-1]
    return _LABEL_NUMBER.match(sentence, start + len(word)) is not None


def _collect(chunks: list[Chunk]) -> dict[tuple[str, ...], _Candidate]:
    candidates: dict[tuple[str, ...], _Candidate] = {}
    sentence_id = 0
    for order, chunk in enumerate(chunks):
        for sentence in _sentences(chunk.text):
            sentence_id += 1
            runs = _runs(sentence)
            subject, after, verbs = _opening(runs)
            terms = set()
            for run in runs:
                for segment in _segments(run, verbs):
                    for _, words in _slices(segment):
                        _record(candidates, words, order, sentence_id)
                terms |= _named_terms(run)
            if not _label(sentence, subject, after):
                _credit_subject(candidates, runs, subject, after)
            for key in terms:
                if key in candidates:
                    candidates[key].defined += 1
        # A heading backs a phrase the text uses; a section label alone ("History", "Mechanism") is not a topic.
        for key in {tuple(_stem(w) for w, _ in phrase) for phrase in _heading_phrases(chunk)}:
            if key in candidates:
                candidates[key].heading += 1
    return candidates


def _score(cand: _Candidate, total_chunks: int, categories: frozenset = frozenset()) -> float:
    spread = len(cand.chunks)
    score = 0.5 * cand.occurrences + spread + 2.0 * cand.subject + 4.0 * cand.defined + 3.0 * cand.heading
    score *= 1 + 0.5 * (cand.words - 1)
    if cand.words == 1 and total_chunks >= 6 and spread / total_chunks > 0.3:
        score *= 0.5  # a word in a third of all chunks is the course itself ("cell" in biology), not a topic
    if cand.key in categories:
        score *= 0.5  # "plants" heads "C4 plants" and "CAM plants": the specific terms are the topics
    return score


def _categories(pool: list[_Candidate]) -> frozenset:
    heads = Counter(c.key[-1] for c in pool if c.words > 1)
    return frozenset(c.key for c in pool if c.words == 1 and heads[c.key[0]] >= 2)


def _eligible(cand: _Candidate) -> bool:
    generic = _generic_stems()
    if cand.words == 1 and (cand.key[0] in generic or len(cand.key[0]) < 3):
        return False
    if all(s in generic or s == "of" for s in cand.key):
        return False
    named = cand.subject + cand.defined + cand.heading
    if cand.words == 1:  # frequency alone would make "water" and "molecules" topics: a single word must be named
        return named >= 1
    return cand.occurrences >= 2 or named >= 1


def _contains(longer: tuple[str, ...], shorter: tuple[str, ...]) -> bool:
    n = len(shorter)
    return any(longer[i:i + n] == shorter for i in range(len(longer) - n + 1))


def _absorbed(cand: _Candidate, pool: list[_Candidate]) -> bool:
    """True when most occurrences of the candidate are inside one longer eligible candidate."""
    inside = max((c.occurrences for c in pool if len(c.key) > len(cand.key) and _contains(c.key, cand.key)),
                 default=0)
    return inside >= 0.6 * cand.occurrences


def _name_words(cand: _Candidate) -> list[str]:
    words = []
    for slot, stem in enumerate(cand.key):
        forms = cand.forms[slot]
        cased = [(n, w) for w, n in forms.items() if w != w.casefold()]
        if cased and sum(n for n, _ in cased) >= sum(forms.values()) / 2:
            words.append(sorted(cased, key=lambda x: (-x[0], x[1]))[0][1])
        elif forms:
            words.append(sorted(forms.items(), key=lambda x: (-x[1], x[0]))[0][0].casefold())
        else:  # seen only sentence-initially
            words.append(stem)
    return words


def _surface(cand: _Candidate, chunks: list[Chunk]) -> list[str]:
    """Name words; a word only ever seen sentence-initially takes its most common lower-case surface form."""
    words = _name_words(cand)
    if all(cand.forms[i] for i in range(len(words))):
        return words
    seen: Counter = Counter()
    pattern = re.compile(r"(?i)(?<!\w)" + r"\s+".join(r"[\w'’-]+" for _ in cand.key) + r"(?!\w)")
    for order in sorted(cand.chunks):
        for match in pattern.finditer(chunks[order].text):
            tokens = match.group().split()
            if tuple(_stem(_clean(t)) for t in tokens) == cand.key:
                seen[tuple(_clean(t) for t in tokens)] += 1
    if seen:
        best = sorted(seen.items(), key=lambda x: (-x[1], x[0]))[0][0]
        words = [w if cand.forms[i] else (best[i] if best[i].isupper() and len(best[i]) > 1 else best[i].casefold())
                 for i, w in enumerate(words)]
    return words


def _sentence_case(words: list[str]) -> str:
    name = " ".join(words)
    return name[:1].upper() + name[1:]


def extract(chunks: list[Chunk], max_topics: int, max_queries: int) -> list[Topic]:
    """Topics of the given chunks, best first. Chunk order must already be canonical (see `canonical_order`)."""
    if not chunks:
        return []
    candidates = _collect(chunks)
    pool = [c for c in candidates.values() if _eligible(c)]
    pool = [c for c in pool if not _absorbed(c, pool)]
    total = len(chunks)
    categories = _categories(pool)
    ranked = sorted(pool, key=lambda c: (-_score(c, total, categories), -c.words, c.key))

    chosen: list[tuple[_Candidate, list[str]]] = []
    for cand in ranked:
        stems = {s for s in cand.key if s != "of"}
        if any(_overlaps(stems, {s for s in c.key if s != "of"}) for c, _ in chosen):
            continue
        words = _surface(cand, chunks)
        name = _sentence_case(words)
        if protocol.query_problem(name) or not protocol.NAME_CHARS[0] <= len(name) <= protocol.NAME_CHARS[1]:
            continue
        if any(protocol.compare_key(name) == protocol.compare_key(_sentence_case(w)) for _, w in chosen):
            continue
        chosen.append((cand, words))
        if len(chosen) == max_topics:
            break

    topics = []
    for cand, words in chosen:
        queries = _queries(cand, words, chosen, pool, chunks, max_queries)
        if len(queries) < protocol.MIN_QUERIES:
            continue
        topics.append(Topic(_sentence_case(words), tuple(queries), _evidence(cand, chunks)))
    return topics


def _overlaps(a: set, b: set) -> bool:
    """Half of the smaller stem set is shared: "plasma membrane" vs "membrane proteins" do not overlap,
    "enzyme activity" vs "enzyme activity rate" do."""
    shared = len(a & b)
    return shared > 0 and shared * 2 >= min(len(a), len(b)) + (1 if min(len(a), len(b)) > 1 else 0)


def _co_terms(cand: _Candidate, chosen, pool, chunks) -> tuple[list[list[str]], list[list[str]]]:
    """Concepts this one appears with, as words, best first, in two groups.

    Close: other topics and multi-word candidates that share a sentence with it ("induced fit model active
    site"). Loose: those that share only a chunk, then single words that share a sentence; a single word that
    is not a topic narrows a search least ("enzyme human")."""
    stems = set(cand.key)
    topics = {id(c): w for c, w in chosen}
    close, loose, seen = [], [], set()
    for other in [c for c, _ in chosen] + pool:
        if other is cand or id(other) in seen or stems & set(other.key) or other.words > 3:
            continue
        seen.add(id(other))
        specific = id(other) in topics or other.words >= 2
        sentences = len(cand.sentences & other.sentences)
        shared = len(set(cand.chunks) & set(other.chunks))
        if shared == 0 or (not specific and sentences == 0):
            continue
        rank = (specific, sentences, shared, id(other) in topics, other.occurrences, tuple(reversed(other.key)))
        (close if specific and sentences else loose).append((rank, other))
    words = lambda group: [topics.get(id(o)) or _surface(o, chunks) for _, o in sorted(group, key=lambda r: r[0],
                                                                                       reverse=True)]  # fmt: skip
    return words(close), words(loose)


def _queries(cand, words, chosen, pool, chunks, max_queries) -> list[str]:
    """The name, then the name with each closely related concept. Looser concepts, and last the study phrasing
    "explained", are used only to reach the protocol's minimum: phrasings written for web search
    ("worked example", "practice questions") mostly find unrelated pages in an encyclopedia (eval/harvest)."""
    base = " ".join(words)
    close, loose = _co_terms(cand, chosen, pool, chunks)
    preferred = [base] + [f"{base} {' '.join(co)}" for co in close]
    fill = [f"{base} {' '.join(co)}" for co in loose] + [f"{base} explained", f"{base} overview"]
    queries, seen = [], set()
    for options, limit in ((preferred, max_queries), (fill, protocol.MIN_QUERIES)):
        for query in options:
            if len(queries) >= limit:
                break
            key = protocol.compare_key(query)
            if key in seen or protocol.query_problem(query):
                continue
            seen.add(key)
            queries.append(query)
    return queries


def _evidence(cand: _Candidate, chunks: list[Chunk]) -> tuple[tuple[str, str], ...]:
    ranked = sorted(cand.chunks.items(), key=lambda x: (-x[1], x[0]))[:EVIDENCE_PER_TOPIC]
    return tuple((chunks[order].document_id, chunks[order].chunk_id) for order, _ in ranked)


def _locator_key(locator) -> tuple:
    if isinstance(locator, dict) and isinstance(locator.get("page"), int):
        return (0, locator["page"], "")
    label = locator.get("section") if isinstance(locator, dict) else None
    return (1, 0, label if isinstance(label, str) else "")


def canonical_order(chunks: list[Chunk]) -> list[Chunk]:
    """Order that does not depend on the database's row order or on chunk ids (new on every re-index)."""
    return sorted(chunks, key=lambda c: (c.document_id, _locator_key(c.locator),
                                         unicodedata.normalize("NFC", c.text), c.chunk_id))
