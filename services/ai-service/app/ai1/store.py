"""PostgreSQL access through the two restricted routines of revision 0009, and nothing else.

- `studygraph_ai_indexer` may only EXECUTE public.commit_index_generation(...).
- `studygraph_ai_retriever` may only EXECUTE public.retrieve_index_chunks(course, origins).

No table is read or written directly. Each call opens its own short connection and transaction, so a
commit is complete (and visible to CE's publication check) before HTTP 200 is sent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Sequence

import psycopg
from psycopg import errors

COMMIT_SQL = """
SELECT chunk_count, replayed FROM public.commit_index_generation(
    %(document)s::uuid, %(course)s::uuid, %(key)s, %(digest)s, %(sections)s::integer,
    %(model)s, %(version)s, CAST(%(chunks)s AS jsonb))
"""

# Dense similarity is computed in PostgreSQL (pgvector cosine distance) only for chunks embedded with the
# query's model and revision; other rows keep a NULL dense score and still take part in sparse ranking.
RETRIEVE_SQL = """
SELECT r.id::text, r.document_id::text, r.course_id::text, r.origin::text, r.text, r.locator, r.model_name::text,
       r.model_version::text, r.topic_ids::text[],
       CASE WHEN r.model_name = %(model)s AND r.model_version = %(version)s
            THEN 1 - (r.embedding OPERATOR(public.<=>) %(query)s::public.vector) END AS dense
FROM public.retrieve_index_chunks(%(course)s::uuid, %(origins)s::text[]) AS r
"""

# Definer-routine exceptions (RAISE EXCEPTION '<code>') -> (HTTP status, wire code, retryable).
ROUTINE_ERRORS = {
    "course_mismatch": (409, "course_mismatch", False),
    "generation_conflict": (409, "generation_conflict", False),
    "inconsistent_request": (400, "inconsistent_request", False),
    "document_not_writable": (409, "document_not_writable", False),
    "no_live_index_claim": (409, "no_live_index_claim", True),
    "source_sections_changed": (409, "source_sections_changed", False),
    "invalid_index_chunk": (422, "invalid_index_evidence", False),
    "invalid_index_evidence": (422, "invalid_index_evidence", False),
}


class StoreError(Exception):
    """Safe, mapped database outcome. Never carries driver diagnostics, SQL, vectors or passages."""

    def __init__(self, status: int, code: str, retryable: bool) -> None:
        super().__init__(code)
        self.status, self.code, self.retryable = status, code, retryable


def _map(exc: Exception) -> StoreError:
    if isinstance(exc, errors.RaiseException):
        message = (exc.diag.message_primary or "").strip()
        if message in ROUTINE_ERRORS:
            return StoreError(*ROUTINE_ERRORS[message])
        return StoreError(500, "index_failed", False)
    if isinstance(exc, errors.NoDataFound):
        return StoreError(422, "unknown_document", False)
    if isinstance(exc, (errors.LockNotAvailable, errors.QueryCanceled, errors.SerializationFailure,
                        errors.DeadlockDetected)):
        return StoreError(409, "in_progress", True)
    if isinstance(exc, (errors.InsufficientPrivilege, errors.InvalidAuthorizationSpecification,
                        errors.InvalidPassword)):
        return StoreError(503, "database_unauthorized", True)
    if isinstance(exc, (errors.IntegrityError, errors.DataError)):
        return StoreError(422, "invalid_index_evidence", False)
    if isinstance(exc, psycopg.OperationalError):
        return StoreError(503, "database_unavailable", True)
    return StoreError(500, "database_error", True)


def _connect(dsn: str, statement_timeout_ms: int, lock_timeout_ms: int) -> psycopg.Connection:
    return psycopg.connect(dsn, connect_timeout=5, application_name="studygraph-ai1",
                           options=f"-c statement_timeout={statement_timeout_ms} -c lock_timeout={lock_timeout_ms}")


@dataclass(frozen=True)
class Identity:
    document_id: str
    course_id: str
    idempotency_key: str
    content_digest: str
    section_count: int


def commit_params(ident: Identity, model: str | None, version: str | None, chunks: list[dict] | None) -> dict:
    """Parameters of COMMIT_SQL. NULL model, version and chunks ask the routine for a replay lookup only."""
    return {"document": ident.document_id, "course": ident.course_id, "key": ident.idempotency_key,
            "digest": ident.content_digest, "sections": ident.section_count, "model": model, "version": version,
            "chunks": None if chunks is None else json.dumps(chunks, separators=(",", ":"), allow_nan=False)}


def call_commit(conn: psycopg.Connection, params: dict) -> tuple[int, bool] | None:
    """One routine call in a transaction (a savepoint when the caller already holds one)."""
    try:
        with conn.transaction():
            row = conn.execute(COMMIT_SQL, params).fetchone()
    except psycopg.Error as exc:
        raise _map(exc) from None
    return None if row is None or row[0] is None else (int(row[0]), bool(row[1]))


class IndexWriter:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _call(self, params: dict) -> tuple[int, bool] | None:
        try:
            with _connect(self._dsn, 120_000, 10_000) as conn:
                return call_commit(conn, params)
        except psycopg.Error as exc:  # connecting or closing
            raise _map(exc) from None

    def lookup(self, ident: Identity) -> tuple[int, bool] | None:
        """Cheap replay lookup (NULL chunks): the committed count, or None when no generation exists yet."""
        return self._call(commit_params(ident, None, None, None))

    def commit(self, ident: Identity, model: str, version: str, chunks: list[dict]) -> tuple[int, bool]:
        result = self._call(commit_params(ident, model, version, chunks))
        if result is None:
            raise StoreError(500, "index_failed", False)
        return result


@dataclass(frozen=True)
class StoredChunk:
    chunk_id: str
    document_id: str
    course_id: str
    origin: str
    text: str
    locator: dict
    model_name: str
    model_version: str
    topic_ids: tuple[str, ...]
    dense: float | None


def vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in vector) + "]"


def read_chunks(conn: psycopg.Connection, course_id: str, origins: Sequence[str], query_vector: Sequence[float],
                model: str, version: str) -> list[StoredChunk]:
    params = {"course": course_id, "origins": list(origins), "query": vector_literal(query_vector),
              "model": model, "version": version}
    try:
        rows = conn.execute(RETRIEVE_SQL, params).fetchall()
    except psycopg.Error as exc:
        raise _map(exc) from None
    # Defence in depth: the routine already filters by course and origin; never trust a row that disagrees.
    allowed = set(origins)
    return [StoredChunk(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], tuple(r[8] or ()),
                        None if r[9] is None else float(r[9]))
            for r in rows if r[2] == course_id and r[3] in allowed]


class ChunkReader:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def load(self, course_id: str, origins: Sequence[str], query_vector: Sequence[float], model: str,
             version: str) -> list[StoredChunk]:
        try:
            with _connect(self._dsn, 10_000, 2_000) as conn:
                conn.read_only = True
                return read_chunks(conn, course_id, origins, query_vector, model, version)
        except psycopg.Error as exc:
            raise _map(exc) from None
