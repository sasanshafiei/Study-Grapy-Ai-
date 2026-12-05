"""Hybrid retrieval over the authorized chunks of one course (capstone p.6, steps 2-5).

1. Four ranked lists: dense and sparse (BM25) over class chunks, dense and sparse over external chunks.
   Dense similarity comes from pgvector for chunks embedded with the query's model and revision.
2. Weighted reciprocal rank fusion: RRF(d) = sum_i w_i / (60 + rank_i(d)), class lists weighted 1.5.
3. Cross-encoder reranking of the fused top 30.
4. Keep 8 with a quota: at least 3 class chunks when any were reranked, at most 3 external chunks.

The candidate set is whatever `retrieve_index_chunks(course, origins)` returns, so course isolation,
publication state, source visibility and origin scope are enforced by the database before ranking.
`rank` is pure (no I/O) so the evaluation harness and tests run the exact production ordering.
"""

from __future__ import annotations

import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

from .models import ModelHub, Reranker
from .store import ChunkReader, StoredChunk
from .text import terms

RRF_K = 60
CLASS_WEIGHT = 1.5
EXTERNAL_WEIGHT = 1.0
LIST_DEPTH = 50
RERANK_TOP = 30
FINAL_K = 8
MIN_CLASS = 3
MAX_EXTERNAL = 3
MODES = ("dense", "sparse", "hybrid", "hybrid_rerank")
BM25_K1 = 1.2
BM25_B = 0.75


@dataclass
class Ranked:
    chunk: StoredChunk
    score: float  # the score that ordered this list (dense, BM25, RRF or cross-encoder)
    rrf: float = 0.0
    rerank: float | None = None


@dataclass
class RetrievalResult:
    items: list[Ranked]
    best_rerank: float | None = None
    considered: int = 0
    lists: dict = field(default_factory=dict)


class _TermCache:
    """Chunk rows are insert-once, so a chunk id's stemmed terms never change."""

    def __init__(self, limit: int = 100_000) -> None:
        self._data: OrderedDict[tuple[str, str], list[str]] = OrderedDict()
        self._limit = limit
        self._lock = threading.Lock()

    def get(self, chunk: StoredChunk, language: str) -> list[str]:
        key = (chunk.chunk_id, language)
        with self._lock:
            found = self._data.get(key)
            if found is not None:
                self._data.move_to_end(key)
                return found
        value = terms(chunk.text, language)
        with self._lock:
            self._data[key] = value
            if len(self._data) > self._limit:
                self._data.popitem(last=False)
        return value


TERM_CACHE = _TermCache()


def bm25_scores(query: str, chunks: Sequence[StoredChunk], language: str) -> np.ndarray:
    """Okapi BM25 over the candidate chunks, with Lucene's always-positive IDF, log(1 + (N - n + .5) / (n + .5)).

    The classic Okapi IDF is zero or negative for a term found in half of a small corpus, which would hide exact
    lexical matches in a course with only a few chunks. A chunk that shares no query term scores exactly 0.
    """
    corpus = [TERM_CACHE.get(c, language) for c in chunks]
    query_terms = list(dict.fromkeys(terms(query, language)))
    scores = np.zeros(len(chunks))
    if not chunks or not query_terms:
        return scores
    n_docs = len(corpus)
    avg_len = max(sum(len(d) for d in corpus) / n_docs, 1e-9)
    frequencies = [Counter(d) for d in corpus]
    for term in query_terms:
        containing = sum(1 for f in frequencies if term in f)
        if not containing:
            continue
        idf = float(np.log(1.0 + (n_docs - containing + 0.5) / (containing + 0.5)))
        for i, f in enumerate(frequencies):
            tf = f.get(term, 0)
            if tf:
                norm = BM25_K1 * (1.0 - BM25_B + BM25_B * len(corpus[i]) / avg_len)
                scores[i] += idf * tf * (BM25_K1 + 1.0) / (tf + norm)
    return scores


def _ranked(indices: list[int], values: np.ndarray, positive_only: bool) -> list[int]:
    picked = [i for i in indices if not np.isnan(values[i]) and (values[i] > 0 or not positive_only)]
    return sorted(picked, key=lambda i: (-values[i], i))[:LIST_DEPTH]


def rank(query: str, chunks: Sequence[StoredChunk], reranker: Reranker | None, *, mode: str = "hybrid_rerank",
         language: str = "english", final_k: int = FINAL_K, quota: bool = True) -> RetrievalResult:
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode}")
    chunks = list(chunks)
    if not chunks:
        return RetrievalResult([], None, 0)
    dense = np.array([np.nan if c.dense is None else c.dense for c in chunks], dtype=np.float64)
    sparse = bm25_scores(query, chunks, language)
    everyone = list(range(len(chunks)))

    if mode == "dense":
        order = _ranked(everyone, dense, positive_only=False)[:final_k]
        return RetrievalResult([Ranked(chunks[i], float(dense[i])) for i in order], None, len(chunks))
    if mode == "sparse":
        order = _ranked(everyone, sparse, positive_only=True)[:final_k]
        return RetrievalResult([Ranked(chunks[i], float(sparse[i])) for i in order], None, len(chunks))

    by_origin = {o: [i for i in everyone if chunks[i].origin == o] for o in ("class", "external")}
    lists = {
        "dense_class": (_ranked(by_origin["class"], dense, False), CLASS_WEIGHT),
        "sparse_class": (_ranked(by_origin["class"], sparse, True), CLASS_WEIGHT),
        "dense_external": (_ranked(by_origin["external"], dense, False), EXTERNAL_WEIGHT),
        "sparse_external": (_ranked(by_origin["external"], sparse, True), EXTERNAL_WEIGHT),
    }
    fused: dict[int, float] = {}
    for order, weight in lists.values():
        for position, i in enumerate(order, start=1):
            fused[i] = fused.get(i, 0.0) + weight / (RRF_K + position)
    fused_order = sorted(fused, key=lambda i: (-fused[i], i))
    summary = {name: len(order) for name, (order, _) in lists.items()}

    if mode == "hybrid":
        items = [Ranked(chunks[i], fused[i], rrf=fused[i]) for i in fused_order[:final_k]]
        return RetrievalResult(items, None, len(chunks), summary)

    top = fused_order[:RERANK_TOP]
    if reranker is None:
        raise ValueError("hybrid_rerank needs a reranker")
    scores = reranker.score(query, [chunks[i].text for i in top])
    reranked = sorted(zip(top, scores), key=lambda pair: (-pair[1], pair[0]))
    items = [Ranked(chunks[i], s, rrf=fused[i], rerank=s) for i, s in reranked]
    best = items[0].rerank if items else None
    selected = apply_quota(items, final_k) if quota else items[:final_k]
    return RetrievalResult(selected, best, len(chunks), summary)


def apply_quota(items: list[Ranked], final_k: int = FINAL_K) -> list[Ranked]:
    """At least MIN_CLASS class chunks when they exist, at most MAX_EXTERNAL external ones; score order kept."""
    selected = [r for r in items if r.chunk.origin == "class"][:MIN_CLASS]
    chosen = {id(r) for r in selected}
    for r in items:
        if len(selected) >= final_k:
            break
        if id(r) in chosen:
            continue
        if r.chunk.origin == "external" and sum(1 for s in selected if s.chunk.origin == "external") >= MAX_EXTERNAL:
            continue
        selected.append(r)
        chosen.add(id(r))
    return sorted(selected, key=lambda r: -r.score)


class Retriever:
    def __init__(self, reader: ChunkReader, hub: ModelHub, language: str) -> None:
        self._reader, self._hub, self._language = reader, hub, language

    def search(self, course_id: str, origins: Sequence[str], query: str, final_k: int = FINAL_K) -> RetrievalResult:
        embedder, reranker = self._hub.get()
        vector = embedder.embed_queries([query])[0]
        chunks = self._reader.load(course_id, origins, vector, embedder.name, embedder.version)
        return rank(query, chunks, reranker, mode="hybrid_rerank", language=self._language, final_k=final_k)
