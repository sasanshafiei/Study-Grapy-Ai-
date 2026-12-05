"""Real studygraph.index/1: validate, chunk, embed, commit one generation through the restricted writer.

Order (docs/ai-indexing-integration.md §6, §8):
1. Schema + semantic validation, including both recomputed digests and the header key.
2. Replay lookup (NULL chunks) in a short transaction: an existing generation returns the original count
   with replayed=true and nothing is computed or written.
3. Chunk and embed outside any transaction.
4. One short transaction: commit_index_generation(...) writes the generation, every chunk and its vector,
   and verifies the evidence before it returns. HTTP 200 is sent only after that COMMIT.
CE remains the publication authority: chunks stay invisible to retrieval until CE verifies and publishes.
"""

from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from . import wire
from .chunking import chunk_sections
from .models import EMBEDDING_DIM, Embedder
from .store import Identity, IndexWriter

PROTOCOL = "studygraph.index/1"


class IndexRejected(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.retryable = status, code, message, retryable


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def content_digest(payload: dict) -> str:
    return hashlib.sha256(canonical({k: payload[k] for k in ("protocol", "document", "sections")})).hexdigest()


def idempotency_key(document_id: str, course_id: str, digest: str) -> str:
    return hashlib.sha256("\0".join((PROTOCOL, document_id, course_id, digest)).encode()).hexdigest()


# Proposed (docs/ai1-contract-proposals.md, item 1): CE may list the course topics; chunks are then tagged.
MAX_TOPICS_PER_CHUNK = 5
# The published IndexRequest widened to the OpenStax attribution CE actually sends (WP-6: revision_id null plus a
# git blob revision_key; the shared OpenAPI predates WP-6) and to the proposed optional `topics` (wire.py).
request_schema = wire.index_request_schema


def check_semantics(payload: dict, header_keys: list[str]) -> Identity:
    document, sections = payload["document"], payload["sections"]
    digest = content_digest(payload)
    key = idempotency_key(document["id"], document["course_id"], digest)
    if digest != payload["content_digest"] or key != payload["idempotency_key"] or header_keys != [key]:
        raise IndexRejected(400, "inconsistent_request", "Digest and both copies of the key must match the content.")
    if [s["ordinal"] for s in sections] != list(range(len(sections))):
        raise IndexRejected(422, "invalid_request", "Section ordinals must start at zero without gaps.")
    if "locator_scheme" in document:
        if any(s["locator"]["level"] == 0 for s in sections[1:]):
            raise IndexRejected(422, "invalid_request", "Only the first section may be the unnamed lead.")
    else:
        pages = [s["locator"]["page"] for s in sections]
        if any(b <= a for a, b in zip(pages, pages[1:])):
            raise IndexRejected(422, "invalid_request", "Page numbers must strictly increase.")
        if document["page_count"] is not None and pages[-1] > document["page_count"]:
            raise IndexRejected(422, "invalid_request", "A page lies beyond the page count.")
    return Identity(document["id"], document["course_id"], key, digest, len(sections))


def receipt(payload: dict, ident: Identity, chunk_count: int, replayed: bool) -> dict:
    return {"protocol": PROTOCOL, "status": "indexed", "document_id": ident.document_id,
            "course_id": ident.course_id, "content_digest": ident.content_digest,
            "idempotency_key": ident.idempotency_key, "section_count": ident.section_count,
            "chunk_count": chunk_count, "replayed": replayed}


def lookup(writer: IndexWriter, payload: dict, ident: Identity) -> dict | None:
    found = writer.lookup(ident)
    return None if found is None else receipt(payload, ident, found[0], True)


def embedding_input(document: dict, section: dict, text: str) -> str:
    """What the bi-encoder sees: title and heading give context; the stored chunk text stays verbatim."""
    parts = [document["title"].strip()]
    heading = section["locator"].get("heading") if "page" not in section["locator"] else None
    if heading:
        parts.append(heading.strip())
    return " | ".join(parts) + "\n" + text


def tag_topics(rows: list[dict], topics: list[dict], reranker, min_score: float) -> None:
    """Tag each chunk with the listed topics whose cross-encoder score (topic name against chunk text) reaches
    min_score, best MAX_TOPICS_PER_CHUNK first. The database only accepts topics of the chunk's own course."""
    names = {t["topic_id"]: t["name"] for t in topics}  # a repeated topic id counts once
    found: list[list[tuple[float, str]]] = [[] for _ in rows]
    texts = [r["text"] for r in rows]
    for topic_id, name in names.items():
        for i, score in enumerate(reranker.score(name, texts)):
            if score >= min_score:
                found[i].append((score, topic_id))
    for row, scored in zip(rows, found):
        row["topic_ids"] = [t for _, t in sorted(scored, reverse=True)[:MAX_TOPICS_PER_CHUNK]]


def build_chunks(payload: dict, embedder: Embedder, reranker=None, min_topic_score: float = 0.0) -> list[dict]:
    sections = payload["sections"]
    chunks = chunk_sections(sections, embedder.count_tokens, embedder.max_tokens)
    by_ordinal = {s["ordinal"]: s for s in sections}
    vectors = embedder.embed_passages(
        [embedding_input(payload["document"], by_ordinal[c.section_ordinal], c.text) for c in chunks])
    vectors = np.asarray(vectors, dtype=np.float64)
    if vectors.shape != (len(chunks), EMBEDDING_DIM) or not np.isfinite(vectors).all():
        raise IndexRejected(500, "embedding_failed", "The embedding model returned unusable vectors.", True)
    rows = []
    for chunk, vector in zip(chunks, vectors):
        norm = float(np.linalg.norm(vector))
        if not math.isfinite(norm) or norm <= 1e-6:
            raise IndexRejected(500, "embedding_failed", "The embedding model returned a zero vector.", True)
        rows.append({"section_ordinal": chunk.section_ordinal, "text": chunk.text, "locator": chunk.locator,
                     "embedding": [float(f"{x:.7g}") for x in vector]})
    if {r["section_ordinal"] for r in rows} != set(by_ordinal):
        raise IndexRejected(500, "index_failed", "Every section needs at least one chunk.")
    if payload.get("topics") and reranker is not None:
        tag_topics(rows, payload["topics"], reranker, min_topic_score)
    return rows


def commit(writer: IndexWriter, payload: dict, ident: Identity, embedder: Embedder, rows: list[dict]) -> dict:
    count, replayed = writer.commit(ident, embedder.name, embedder.version, rows)
    return receipt(payload, ident, count, replayed)
