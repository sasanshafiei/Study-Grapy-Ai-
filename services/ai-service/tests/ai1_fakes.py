"""Deterministic test doubles for AI-1. They exercise wiring and invariants, not model quality."""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import threading
from dataclasses import dataclass, field

import numpy as np

from app.ai1.text import terms


def _store():
    # Resolved at call time: other test modules re-import `app`, and the routes under test must catch the
    # same StoreError class that these fakes raise.
    return importlib.import_module("app.ai1.store")


def StoreError(status, code, retryable):  # noqa: N802 - stands in for the class
    return _store().StoreError(status, code, retryable)


def StoredChunk(*args):  # noqa: N802
    return _store().StoredChunk(*args)


def _bucket(term: str) -> int:
    return int.from_bytes(hashlib.sha256(term.encode()).digest()[:4], "big") % 384


class HashEmbedder:
    """Hashed bag of stemmed words, L2-normalized: similar wording gives similar vectors."""

    name = "test/hash-embedder"
    version = "1"
    dim = 384
    max_tokens = 120

    def count_tokens(self, texts):
        return [len(t.split()) for t in texts]

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(384)
        for t in terms(text):
            v[_bucket(t)] += 1.0
        if not v.any():
            v[0] = 1.0
        return v / np.linalg.norm(v)

    def embed_passages(self, texts):
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, 384))

    def embed_queries(self, texts):
        return self.embed_passages(texts)


class LexicalReranker:
    name = "test/lexical-reranker"

    def score(self, query, passages):
        q = set(terms(query))
        return [float(len(q & set(terms(p)))) - 1.0 for p in passages]


@dataclass
class FakeDocument:
    course_id: str
    origin: str
    sections: list[dict]  # [{"ordinal", "locator", "text"}]
    status: str = "pending"
    claim: bool = True


@dataclass
class FakeDatabase:
    """In-memory model of revision 0009's writer and reader rules (not a substitute for the DB tests)."""

    documents: dict[str, FakeDocument] = field(default_factory=dict)
    generations: dict[str, dict] = field(default_factory=dict)
    chunks: list[dict] = field(default_factory=list)
    commits: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    @staticmethod
    def expected_key(ident) -> str:
        return hashlib.sha256("\0".join(("studygraph.index/1", ident.document_id, ident.course_id,
                                         ident.content_digest)).encode()).hexdigest()

    def call(self, ident, model, version, chunks):
        with self.lock:
            doc = self.documents.get(ident.document_id)
            if doc is None:
                raise StoreError(422, "unknown_document", False)
            if doc.course_id != ident.course_id:
                raise StoreError(409, "course_mismatch", False)
            if ident.idempotency_key != self.expected_key(ident):
                raise StoreError(400, "inconsistent_request", False)
            gen = self.generations.get(ident.document_id)
            if gen:
                if gen["key"] != ident.idempotency_key:
                    raise StoreError(409, "generation_conflict", False)
                return gen["count"], True
            if chunks is None:
                return None
            if doc.status != "pending":
                raise StoreError(409, "document_not_writable", False)
            if not doc.claim:
                raise StoreError(409, "no_live_index_claim", True)
            if len(doc.sections) != ident.section_count:
                raise StoreError(409, "source_sections_changed", False)
            by_ordinal = {s["ordinal"]: s for s in doc.sections}
            for c in chunks:
                section = by_ordinal.get(c["section_ordinal"])
                if section is None or c["text"] not in section["text"] or not c["text"].strip():
                    raise StoreError(422, "invalid_index_evidence", False)
                loc = section["locator"]
                expected = loc if "page" in loc else {"section": re.sub(r"[\x00-\x1f\x7f-\x9f]", " ",
                                                      loc["heading"] or "Introduction").strip(" ")[:40]}
                if c["locator"] != expected or len(c["embedding"]) != 384:
                    raise StoreError(422, "invalid_index_evidence", False)
            if {c["section_ordinal"] for c in chunks} != set(by_ordinal):
                raise StoreError(422, "invalid_index_evidence", False)
            self.generations[ident.document_id] = {"key": ident.idempotency_key, "count": len(chunks),
                                                   "model": model, "version": version}
            for n, c in enumerate(chunks):
                self.chunks.append({**c, "id": f"{len(self.chunks):08d}-0000-4000-8000-000000000000",
                                    "document_id": ident.document_id, "course_id": doc.course_id,
                                    "origin": doc.origin, "model": model, "version": version})
            self.commits += 1
            return len(chunks), False


class FakeWriter:
    def __init__(self, db: FakeDatabase) -> None:
        self.db = db
        self.lookups = 0

    def lookup(self, ident):
        self.lookups += 1
        return self.db.call(ident, None, None, None)

    def commit(self, ident, model, version, chunks):
        json.dumps(chunks, allow_nan=False)  # what the real writer sends must be valid JSON
        result = self.db.call(ident, model, version, chunks)
        if result is None:
            raise StoreError(500, "index_failed", False)
        return result


def stored(chunk_id, text, origin="class", document_id=None, course_id="c", dense=None, locator=None,
           topic_ids=(), model="test/hash-embedder", version="1"):
    return StoredChunk(chunk_id, document_id or f"doc-{chunk_id}", course_id, origin, text,
                       locator or {"page": 1}, model, version, tuple(topic_ids), dense)


class FakeReader:
    """Plays retrieve_index_chunks: published chunks of one course and the requested origins only."""

    def __init__(self, embedder, rows: list, published=None) -> None:
        self.embedder, self.rows, self.calls = embedder, rows, []
        self.published = published

    def load(self, course_id, origins, query_vector, model, version):
        self.calls.append((course_id, tuple(origins)))
        out = []
        for r in self.rows:
            if r.course_id != course_id or r.origin not in origins:
                continue
            if self.published is not None and r.document_id not in self.published:
                continue
            dense = None
            if r.model_name == model and r.model_version == version:
                dense = float(np.dot(self.embedder.embed_passages([r.text])[0], query_vector))
            out.append(StoredChunk(r.chunk_id, r.document_id, r.course_id, r.origin, r.text, r.locator,
                                   r.model_name, r.model_version, r.topic_ids, dense))
        return out


def index_request(document_id, course_id, sections, *, origin="class", title="Biology", page_count=None,
                  section_doc=False, attribution=None):
    """A studygraph.index/1 request built the way CE builds it (canonical JSON digest, derived key)."""
    document = {"id": document_id, "course_id": course_id, "origin": origin, "kind": "pdf" if not section_doc else "article",
                "title": title, "url": None if not section_doc else "https://example.org/a", "licence": None if not section_doc else "CC BY 4.0",
                "language": "en", "source_sha256": None,
                "page_count": (page_count or len(sections)) if not section_doc else None}
    if section_doc:
        document["locator_scheme"] = "section"
        document["attribution"] = attribution or {
            "provider": "wikipedia", "page_id": 12, "revision_id": 17, "revision_url": "https://example.org/a?rev=17",
            "canonical_url": "https://example.org/a", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "Example authors."}
    if section_doc:
        secs = [{"ordinal": i, "locator": {"level": 0 if i == 0 else 2, "heading": h, "anchor": h}, "text": t}
                for i, (h, t) in enumerate(sections)]
    else:
        secs = [{"ordinal": i, "locator": {"page": p}, "text": t} for i, (p, t) in enumerate(sections)]
    body = {"protocol": "studygraph.index/1", "document": document, "sections": secs}
    canon = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(canon).hexdigest()
    key = hashlib.sha256("\0".join(("studygraph.index/1", document_id, course_id, digest)).encode()).hexdigest()
    return {**body, "content_digest": digest, "idempotency_key": key}


class DbReader:
    """retrieve_index_chunks over FakeDatabase: published (indexed) documents of one course, requested origins."""

    def __init__(self, db: FakeDatabase) -> None:
        self.db = db

    def load(self, course_id, origins, query_vector, model, version):
        out = []
        for c in self.db.chunks:
            doc = self.db.documents[c["document_id"]]
            if c["course_id"] != course_id or c["origin"] not in origins or doc.status != "indexed":
                continue
            dense = None
            if c["model"] == model and c["version"] == version:
                dense = float(np.dot(np.asarray(c["embedding"]), np.asarray(query_vector)))
            out.append(StoredChunk(c["id"], c["document_id"], c["course_id"], c["origin"], c["text"], c["locator"],
                                   c["model"], c["version"], tuple(c.get("topic_ids") or ()), dense))
        return out


PASSAGE = re.compile(r'<passage n="(\d+)" origin="(\w+)"[^>]*>\n(.*?)\n</passage>', re.S)
SENTENCE = re.compile(r'<s id="(\d+)">(.*?)</s>')


def passages_in(user: str) -> list[tuple[int, str, list[str]]]:
    """(number, origin, sentences) of the passages a prompt shows the model."""
    return [(int(n), origin, [t for _, t in SENTENCE.findall(body)]) for n, origin, body in PASSAGE.findall(user)]


def slots_in(user: str) -> list[dict]:
    out = []
    for line in user.splitlines():
        m = re.match(r"slot (\d+): type=(\w+) \([^)]*\), difficulty=(\w+)(?:, bloom=(\w+))?(?:, target=(TRUE|FALSE))?", line)
        if m:
            out.append({"slot": int(m.group(1)), "type": m.group(2), "difficulty": m.group(3),
                        "target": None if m.group(5) is None else m.group(5) == "TRUE"})
    return out


class ScriptedLLM:
    """Stands in for app.ai1.llm.LLM: `script(system, user, schema)` returns the JSON object. No network."""

    model = "test-llm"

    def __init__(self, script) -> None:
        self.script, self.calls = script, []

    async def complete_json(self, *, system, user, schema, effort, max_tokens=8000):
        from app.ai1.llm import Completion

        self.calls.append({"system": system, "user": user, "effort": effort})
        data = self.script(system, user, schema)
        if isinstance(data, Exception):
            raise data
        from jsonschema import Draft202012Validator

        errors = list(Draft202012Validator(schema).iter_errors(data))  # the real clients refuse these too
        assert not errors, f"scripted output does not match the request schema: {errors[0].message}"
        return Completion(data, self.model, 1000, 200, 5)
