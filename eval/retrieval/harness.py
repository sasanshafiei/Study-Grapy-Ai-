"""Offline evaluation of AI-1 retrieval (capstone: P@3, R@5, ablation, latency, abstention threshold).

Everything that decides the ranking is the production code: chunking (app.ai1.chunking), the text the
bi-encoder embeds (app.ai1.indexing.embedding_input) and `app.ai1.retrieval.rank`. Only storage is replaced:
chunks and vectors live in memory, and dense similarity is the cosine of normalized vectors (what pgvector's
1 - (a <=> b) computes in retrieve_index_chunks). No database and no network.

Two model sets:
- "real": the configured embedding and reranker models (needs the approved model downloads);
- "smoke": hashed bag-of-words vectors and a term-overlap reranker. Smoke numbers check the plumbing only;
  they are not a quality result and must never be reported as one.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SERVICE = HERE.parents[1] / "services" / "ai-service"
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))

from app.ai1.chunking import chunk_sections  # noqa: E402
from app.ai1.indexing import embedding_input  # noqa: E402
from app.ai1.retrieval import FINAL_K, MODES, rank  # noqa: E402
from app.ai1.store import StoredChunk  # noqa: E402
from app.ai1.text import normalize_ws, terms  # noqa: E402

DATA = HERE / "data"
COURSE = "00000000-0000-4000-8000-00000000e7a1"
_IDS = uuid.UUID("5f1d6c0e-7a1b-4c2d-9e3f-00000000e7a1")


def doc_uuid(doc_id: str) -> str:
    """Stable UUID for a corpus document id ("c1"): CE's validators require UUID ids, as in the database."""
    return str(uuid.uuid5(_IDS, f"document/{doc_id}"))


class SmokeEmbedder:
    """Hashed, stemmed bag of words (384 dims, L2-normalized). Plumbing checks only."""

    name, version, dim, max_tokens = "smoke/hash", "1", 384, 120

    def count_tokens(self, texts):
        return [len(t.split()) for t in texts]

    def _vector(self, text):
        v = np.zeros(self.dim)
        for t in terms(text):
            v[int.from_bytes(hashlib.sha256(t.encode()).digest()[:4], "big") % self.dim] += 1.0
        if not v.any():
            v[0] = 1.0
        return v / np.linalg.norm(v)

    def embed_passages(self, texts):
        return np.stack([self._vector(t) for t in texts])

    embed_queries = embed_passages


class SmokeReranker:
    name = "smoke/overlap"

    def score(self, query, passages):
        q = set(terms(query))
        return [len(q & set(terms(p))) / max(len(q), 1) * 10 - 5 for p in passages]


def load_models(kind: str):
    if kind == "smoke":
        return SmokeEmbedder(), SmokeReranker()
    from app.ai1 import config, models

    settings = config.load()
    return (models.SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_revision, settings.device),
            models.CrossEncoderReranker(settings.reranker_model, settings.reranker_revision, settings.device))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def corpus_documents(corpus: dict) -> list[tuple[dict, list[dict]]]:
    """(document, sections) in the shape of a studygraph.index/1 request."""
    out = []
    for d in corpus["documents"]:
        document = {"id": d["id"], "title": d["title"], "origin": d["origin"]}
        if "pages" in d:
            sections = [{"ordinal": i, "locator": {"page": i + 1}, "text": t} for i, t in enumerate(d["pages"])]
        else:
            sections = [{"ordinal": i, "locator": {"level": 0 if h is None else 2, "heading": h, "anchor": h}, "text": t}
                        for i, (h, t) in enumerate(d["sections"])]
        out.append((document, sections))
    return out


@dataclasses.dataclass
class Index:
    chunks: list[StoredChunk]
    vectors: np.ndarray  # (n, dim), normalized


def build_index(corpus: dict, embedder) -> Index:
    chunks, inputs = [], []
    for document, sections in corpus_documents(corpus):
        by_ordinal = {s["ordinal"]: s for s in sections}
        for k, c in enumerate(chunk_sections(sections, embedder.count_tokens, embedder.max_tokens)):
            chunks.append(StoredChunk(str(uuid.uuid5(_IDS, f"chunk/{document['id']}/{k}")), doc_uuid(document["id"]),
                                      COURSE, document["origin"], c.text,
                                      c.locator, embedder.name, embedder.version, (), None))
            inputs.append(embedding_input(document, by_ordinal[c.section_ordinal], c.text))
    vectors = np.asarray(embedder.embed_passages(inputs), dtype=np.float64)
    return Index(chunks, vectors)


def candidates(index: Index, query_vector: np.ndarray, origins=("class", "external")) -> list[StoredChunk]:
    dense = index.vectors @ np.asarray(query_vector, dtype=np.float64)
    return [dataclasses.replace(c, dense=float(s)) for c, s in zip(index.chunks, dense) if c.origin in origins]


def relevant(chunk: StoredChunk, evidence: dict) -> bool:
    return chunk.document_id == doc_uuid(evidence["document"]) and normalize_ws(evidence["text"]) in normalize_ws(chunk.text)


def score_question(items, gold: dict) -> dict:
    ranked = [i.chunk for i in items]
    rel = [any(relevant(c, e) for e in gold["evidence"]) for c in ranked]
    covered = [any(relevant(c, e) for c in ranked[:5]) for e in gold["evidence"]]
    first = next((k for k, r in enumerate(rel, start=1) if r), None)
    return {"p@3": sum(rel[:3]) / 3, "hit@3": float(any(rel[:3])), "r@5": sum(covered) / len(covered),
            "mrr": 0.0 if first is None else 1.0 / first}


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))] if ordered else 0.0


def evaluate(index: Index, embedder, reranker, gold: list[dict], unanswerable: list[dict], language="english") -> dict:
    per_mode: dict[str, list[dict]] = {m: [] for m in MODES}
    best_answerable, best_unanswerable = [], []
    for item in gold + unanswerable:
        started = time.perf_counter()
        qv = embedder.embed_queries([item["question"]])[0]
        embed_ms = (time.perf_counter() - started) * 1000
        pool = candidates(index, qv)
        for mode in MODES:
            t0 = time.perf_counter()
            result = rank(item["question"], pool, reranker if mode == "hybrid_rerank" else None, mode=mode,
                          language=language, final_k=FINAL_K)
            latency = embed_ms + (time.perf_counter() - t0) * 1000
            if mode == "hybrid_rerank":
                (best_answerable if "evidence" in item else best_unanswerable).append(result.best_rerank)
            if "evidence" in item:
                per_mode[mode].append({"id": item["id"], "origin": item["origin"], "latency_ms": latency,
                                       **score_question(result.items, item)})
    summary = {}
    for mode, rows in per_mode.items():
        summary[mode] = {}
        for group in ("all", "class", "external"):
            subset = [r for r in rows if group == "all" or r["origin"] == group]
            summary[mode][group] = {m: round(statistics.fmean(r[m] for r in subset), 4)
                                    for m in ("p@3", "hit@3", "r@5", "mrr")} | {"n": len(subset)}
        lat = [r["latency_ms"] for r in rows]
        summary[mode]["latency_ms"] = {"p50": round(percentile(lat, 0.5), 2), "p95": round(percentile(lat, 0.95), 2)}
    return {"modes": summary, "abstention": abstention_threshold(best_answerable, best_unanswerable),
            "per_question": per_mode}


def abstention_threshold(answerable: list[float], unanswerable: list[float]) -> dict:
    """The AI1_MIN_RERANK_SCORE candidate that best separates answerable from unanswerable questions."""
    scores = sorted({s for s in answerable + unanswerable if s is not None})
    best = {"threshold": None, "balanced_accuracy": 0.0}
    for t in scores:
        tpr = sum(s is not None and s >= t for s in answerable) / max(len(answerable), 1)
        tnr = sum(s is None or s < t for s in unanswerable) / max(len(unanswerable), 1)
        if (tpr + tnr) / 2 > best["balanced_accuracy"]:
            best = {"threshold": round(t, 4), "balanced_accuracy": round((tpr + tnr) / 2, 4),
                    "answerable_kept": round(tpr, 4), "unanswerable_abstained": round(tnr, 4)}
    return best


def markdown(report: dict, title: str) -> str:
    lines = [f"# {title}", "", "| mode | scope | P@3 | Hit@3 | R@5 | MRR | n |", "|---|---|---|---|---|---|---|"]
    for mode, groups in report["modes"].items():
        for group in ("all", "class", "external"):
            g = groups[group]
            lines.append(f"| {mode} | {group} | {g['p@3']:.3f} | {g['hit@3']:.3f} | {g['r@5']:.3f} | {g['mrr']:.3f} | {g['n']} |")
    lines += ["", "| mode | latency p50 (ms) | latency p95 (ms) |", "|---|---|---|"]
    lines += [f"| {m} | {g['latency_ms']['p50']} | {g['latency_ms']['p95']} |" for m, g in report["modes"].items()]
    a = report["abstention"]
    lines += ["", f"Abstention: best AI1_MIN_RERANK_SCORE candidate {a['threshold']} "
                  f"(balanced accuracy {a['balanced_accuracy']}).", ""]
    return "\n".join(lines)
