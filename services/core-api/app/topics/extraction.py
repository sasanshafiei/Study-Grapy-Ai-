"""Topic extraction (REQ-036): a course's indexed class material -> new topics and their query candidates.

Trigger (TOPIC_EXTRACTION_ENABLED, on worker-maintenance and worker-index):
1. `sweep` runs in the dispatch tick (worker-maintenance, database only, no upstream call). It computes, per course,
   a digest over the course's indexed CLASS documents and the content digests of their committed index generations
   (`material_digest`), and compares it with topic_extractions. A course is due when its material changed since the
   last attempt, when it was never extracted, or when a failed attempt of the same material is due for a retry
   (at most TOPIC_EXTRACTION_MAX_FAILURES in a row). Harvested (external) documents are never part of the material.
   A due course is reserved (claimed_until) and one message {"course_id"} is published to the index queue. Several
   uploads indexed close together therefore cause one extraction, and unchanged material is never extracted again.
2. `run_course` runs on worker-index (it already holds AI_SERVICE_URL/TOKEN): it reads the material again, skips if
   it was already handled, probes the AI service (pinned, non-mock), sends identifiers and digests only, verifies
   the reply and writes it. Uploads are never blocked: upload, parse and index jobs do not wait for any of this.

Verification (any violation rejects the whole reply; nothing is stored):
- the rules of app/topics/protocol.verify_response (protocol, mock, request/course echo, pinned model, limits,
  names, 3..5 context-free-screened candidates, evidence shape, evidence only in listed documents);
- every evidence chunk belongs to that document of this course, the document is still an indexed class document,
  and the chunk is part of its committed index generation whose content digest is the one CE sent (a re-index
  after the request makes new chunk ids, so stale evidence is caught here: `stale_evidence`).

Writer (one transaction): app/topics/catalogue.import_topics locks the course row FOR NO KEY UPDATE, matches names
with topic_key and inserts only new topics (origin 'extracted'); existing topics, their ids, names, mastery data,
questions, attempts and approved queries are never touched. A topic gets the reply's candidates only if it has none
yet, so a topic never has more than 5 and repeated extraction never rewrites them. A candidate that fails the
course-context screen (course code, join code, a member's name) is not stored. The outcome row is written in the
same transaction.

Outcomes: `extracted`; `insufficient_material` (422 from the AI service: not retried until the material changes);
`failed` with a fixed code (`content_changed` 409, `stale_evidence`, `mock_response`, `foreign_course`,
`ai_not_ready`, `upstream_timeout`, ...), retried after TOPIC_EXTRACTION_RETRY_SECONDS.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass

import anyio
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..chat.client import ChatUpstreamError
from ..config import Settings
from ..harvest import queries
from . import catalogue, protocol
from .client import AiTopicsClient

log = logging.getLogger(__name__)

# The material of one course, or of every course: indexed class documents with a committed generation.
# The digest is recomputed in Python by material_digest() from the same rows (tests compare both).
_MATERIAL_CTE = """
    SELECT d.course_id, count(*) AS documents,
           encode(sha256(convert_to(string_agg(d.id::text || ':' || g.content_digest, ',' ORDER BY d.id), 'UTF8')),
                  'hex') AS digest
    FROM documents d JOIN index_generations g ON g.document_id = d.id AND g.course_id = d.course_id
    WHERE d.origin = 'class' AND d.status = 'indexed' AND d.course_id IS NOT NULL
    GROUP BY d.course_id
"""
_DUE = text(f"""
    WITH material AS ({_MATERIAL_CTE})
    SELECT m.course_id, m.digest FROM material m LEFT JOIN topic_extractions e ON e.course_id = m.course_id
    WHERE (e.course_id IS NULL OR e.material_digest <> m.digest OR e.outcome = 'pending'
           OR (e.outcome = 'failed' AND e.failures < :max_failures AND e.next_attempt_at <= now()))
      AND (e.claimed_until IS NULL OR e.claimed_until <= now())
    ORDER BY e.updated_at NULLS FIRST, m.course_id
    LIMIT :batch
""")
_RESERVE = text("""
    INSERT INTO topic_extractions (course_id, material_digest, outcome, claimed_until)
    VALUES (:c, :digest, 'pending', now() + :lease * interval '1 second')
    ON CONFLICT (course_id) DO UPDATE SET claimed_until = EXCLUDED.claimed_until, updated_at = now()
    WHERE topic_extractions.claimed_until IS NULL OR topic_extractions.claimed_until <= now()
    RETURNING course_id
""")
_RELEASE = text("UPDATE topic_extractions SET claimed_until = NULL, updated_at = now() WHERE course_id = :c")
_DOCUMENTS = text("""
    SELECT d.id, g.content_digest
    FROM documents d JOIN index_generations g ON g.document_id = d.id AND g.course_id = d.course_id
    WHERE d.course_id = :c AND d.origin = 'class' AND d.status = 'indexed'
    ORDER BY d.id
    LIMIT :limit
""")
_STATE = text("""
    SELECT material_digest, outcome, failures, next_attempt_at <= now() AS due
    FROM topic_extractions WHERE course_id = :c
""")
_EVIDENCE = text("""
    SELECT c.id, c.document_id, g.content_digest
    FROM chunks c
    JOIN index_generations g
        ON (g.document_id, g.course_id, g.idempotency_key) = (c.document_id, c.course_id, c.generation_key)
    JOIN documents d ON d.id = c.document_id AND d.course_id = c.course_id
    WHERE c.id = ANY(CAST(:ids AS uuid[])) AND c.course_id = :c AND c.origin = 'class'
      AND d.origin = 'class' AND d.status = 'indexed'
""")
_HAS_CANDIDATES = text("SELECT DISTINCT topic_id FROM topic_query_candidates WHERE topic_id = ANY(CAST(:t AS uuid[]))")
_INSERT_CANDIDATE = text("""
    INSERT INTO topic_query_candidates (course_id, topic_id, position, query_text, topic_name, model_name, model_version)
    VALUES (:c, :t, :position, :q, :name, :model_name, :model_version)
    ON CONFLICT DO NOTHING
""")
_DONE = text("""
    INSERT INTO topic_extractions (course_id, material_digest, outcome, model_name, model_version, topics_created,
                                   topics_matched, extracted_at)
    VALUES (:c, :digest, :outcome, :model_name, :model_version, :created, :matched,
            CASE WHEN :extracted THEN now() END)
    ON CONFLICT (course_id) DO UPDATE SET
        material_digest = EXCLUDED.material_digest, outcome = EXCLUDED.outcome, failures = 0, error_code = NULL,
        claimed_until = NULL, next_attempt_at = now(), model_name = EXCLUDED.model_name,
        model_version = EXCLUDED.model_version, topics_created = EXCLUDED.topics_created,
        topics_matched = EXCLUDED.topics_matched,
        extracted_at = coalesce(EXCLUDED.extracted_at, topic_extractions.extracted_at), updated_at = now()
""")
_FAILED = text("""
    INSERT INTO topic_extractions (course_id, material_digest, outcome, failures, error_code, next_attempt_at)
    VALUES (:c, :digest, 'failed', :first, :code, now() + :delay * interval '1 second')
    ON CONFLICT (course_id) DO UPDATE SET
        failures = CASE WHEN :permanent THEN EXCLUDED.failures
                        WHEN topic_extractions.material_digest = EXCLUDED.material_digest
                             AND topic_extractions.outcome IN ('failed', 'pending') THEN topic_extractions.failures + 1
                        ELSE 1 END,
        material_digest = EXCLUDED.material_digest, outcome = 'failed', error_code = EXCLUDED.error_code,
        claimed_until = NULL, next_attempt_at = EXCLUDED.next_attempt_at, updated_at = now()
""")


@dataclass
class TopicsContext:
    session_factory: sessionmaker[Session]
    settings: Settings
    client: AiTopicsClient


@dataclass(frozen=True)
class SweepResult:
    published: int
    released: int
    skipped: str | None = None


@dataclass(frozen=True)
class WriteResult:
    created: int
    matched: int
    candidates: int
    dropped: int  # candidates refused by the course-context screen


def material_digest(documents: list[tuple[uuid.UUID, str]]) -> str:
    """The same value as the SQL in _MATERIAL_CTE: sha256 over "id:content_digest" joined by "," in id order."""
    joined = ",".join(f"{document_id}:{digest}" for document_id, digest in sorted(documents))
    return hashlib.sha256(joined.encode()).hexdigest()


# --- dispatch tick (worker-maintenance, database only) -----------------------------------------------------------


def sweep(session_factory: sessionmaker[Session], publisher, settings: Settings) -> SweepResult:
    """Reserve courses whose class material changed (or whose failed attempt is due) and publish one message each."""
    if not settings.topic_extraction_enabled:
        return SweepResult(0, 0, "topic_extraction_disabled")
    try:
        room = settings.dispatch_max_queue_depth - publisher.index_queue_depth()
    except Exception as exc:  # noqa: BLE001 - PublishError or any broker failure: try again next tick
        log.warning("topics_sweep_skipped reason=broker_unavailable error=%s", type(exc).__name__)
        return SweepResult(0, 0, "broker_unavailable")
    if room <= 0:
        return SweepResult(0, 0, "queue_full")
    with session_factory() as session:
        due = session.execute(
            _DUE, {"max_failures": settings.topic_extraction_max_failures, "batch": min(settings.dispatch_batch_size, room)}
        ).all()
        reserved = [
            row.course_id for row in due
            if session.execute(_RESERVE, {"c": row.course_id, "digest": row.digest,
                                          "lease": settings.index_lease_seconds}).first() is not None
        ]  # fmt: skip
        session.commit()
    for index, course_id in enumerate(reserved):
        try:
            publisher.publish_topics(course_id)
        except Exception as exc:  # noqa: BLE001
            with session_factory() as session:
                for unpublished in reserved[index:]:
                    session.execute(_RELEASE, {"c": unpublished})
                session.commit()
            log.warning("topics_sweep_interrupted published=%d error=%s", index, type(exc).__name__)
            return SweepResult(index, len(reserved) - index)
        log.info("dispatch_published kind=topics course_id=%s source=sweep", course_id)
    return SweepResult(len(reserved), 0)


# --- one course (worker-index) -----------------------------------------------------------------------------------


def run_course(course_id: uuid.UUID, ctx: TopicsContext) -> str:
    """Extract the topics of one course if its material needs it. Returns a fixed outcome code (safe to log)."""
    s = ctx.settings
    if not s.topic_extraction_enabled:
        return "disabled"
    with ctx.session_factory() as session:
        documents = [(row.id, row.content_digest)
                     for row in session.execute(_DOCUMENTS, {"c": course_id, "limit": protocol.MAX_DOCUMENTS + 1})]
        state = session.execute(_STATE, {"c": course_id}).one_or_none()
        session.rollback()
    if not documents:
        _release(ctx, course_id)
        return "no_material"
    digest = material_digest(documents)
    if state is not None and state.material_digest == digest:
        if state.outcome in ("extracted", "insufficient_material"):
            _release(ctx, course_id)
            return "unchanged"
        if state.outcome == "failed" and (state.failures >= s.topic_extraction_max_failures or not state.due):
            _release(ctx, course_id)
            return "backoff"
    if len(documents) > protocol.MAX_DOCUMENTS:
        return _fail(ctx, course_id, digest, "too_many_documents", permanent=True)

    request = protocol.build_request(course_id, documents, s.topic_extraction_max_topics,
                                     s.topic_extraction_queries_per_topic)  # fmt: skip
    try:
        reply = anyio.run(_call, ctx.client, request, course_id)
    except protocol.Rejected as exc:
        return _fail(ctx, course_id, digest, exc.code)
    code = protocol.error_code(reply.body)
    if reply.status == 422 and code == "insufficient_material":
        _record_done(ctx, course_id, digest, "insufficient_material", WriteResult(0, 0, 0, 0))
        log.info("topics_insufficient_material course_id=%s documents=%d", course_id, len(documents))
        return "insufficient_material"
    if reply.status == 409 and code == "content_changed":
        return _fail(ctx, course_id, digest, "content_changed")
    if reply.status != 200:
        return _fail(ctx, course_id, digest, f"http_{reply.status}")
    try:
        topics = protocol.verify_response(request, reply.body)
        with ctx.session_factory() as session:
            result = write(session, course_id, dict(documents), digest, topics)
            session.commit()
    except protocol.Rejected as exc:
        log.warning("topics_reply_rejected course_id=%s code=%s", course_id, exc.code)
        return _fail(ctx, course_id, digest, exc.code)
    except SQLAlchemyError as exc:
        log.warning("topics_write_failed course_id=%s error=%s", course_id, type(exc).__name__)
        return _fail(ctx, course_id, digest, "database_error")
    log.info("topics_extracted course_id=%s documents=%d topics=%d created=%d matched=%d candidates=%d dropped=%d",
             course_id, len(documents), len(topics), result.created, result.matched, result.candidates,
             result.dropped)  # fmt: skip
    return "extracted"


async def _call(client: AiTopicsClient, request: dict, course_id: uuid.UUID):
    """Probe (cached) then POST once; any failure is a fixed Rejected code."""
    capabilities = await client.capabilities()
    if not capabilities.ready:
        raise protocol.Rejected("ai_not_ready")
    if len(request["documents"]) > capabilities.max_documents:
        raise protocol.Rejected("too_many_documents")
    request["max_topics"] = min(request["max_topics"], capabilities.max_topics)
    request["max_queries_per_topic"] = min(request["max_queries_per_topic"], capabilities.max_queries)
    try:
        return await client.extract(request, course_id)
    except ChatUpstreamError as exc:
        raise protocol.Rejected("upstream_timeout" if exc.code in ("deadline", "timeout") else "upstream_error") from None


def write(session: Session, course_id: uuid.UUID, sent: dict[uuid.UUID, str], digest: str,
          topics: list[protocol.ExtractedTopic]) -> WriteResult:  # fmt: skip
    """Store a verified reply in the caller's transaction (the caller commits). Rejected if evidence is stale."""
    try:
        imported = catalogue.import_topics(session, course_id, [t.name for t in topics], dry_run=False,
                                           origin="extracted")  # fmt: skip
    except catalogue.CatalogueError:
        raise protocol.Rejected("course_missing") from None
    _check_evidence(session, course_id, sent, topics)
    stored = {catalogue.topic_key(name): (topic_id, name) for topic_id, name in imported.created}
    stored.update({catalogue.topic_key(name): (match.topic_id, match.name) for name, match in imported.matched})
    has_candidates = set(session.execute(
        _HAS_CANDIDATES, {"t": [str(topic_id) for topic_id, _ in stored.values()]}).scalars())  # fmt: skip
    context = queries.course_context(session, course_id)
    rows, dropped = [], 0
    for topic in topics:
        topic_id, name = stored[catalogue.topic_key(topic.name)]
        if topic_id in has_candidates:
            continue  # never rewritten: the first extraction's candidates stay
        position = 0
        for query in topic.query_candidates:
            try:
                queries.screen(query, context)
            except queries.QueryRefused:
                dropped += 1
                continue
            position += 1
            rows.append({"c": course_id, "t": topic_id, "position": position, "q": query, "name": name,
                         "model_name": protocol.MODEL_NAME, "model_version": protocol.MODEL_VERSION})  # fmt: skip
    for row in rows:
        session.execute(_INSERT_CANDIDATE, row)
    result = WriteResult(len(imported.created), len(imported.matched), len(rows), dropped)
    session.execute(_DONE, {"c": course_id, "digest": digest, "outcome": "extracted", "extracted": True,
                            "model_name": protocol.MODEL_NAME, "model_version": protocol.MODEL_VERSION,
                            "created": result.created, "matched": result.matched})  # fmt: skip
    return result


def _check_evidence(session: Session, course_id: uuid.UUID, sent: dict[uuid.UUID, str],
                    topics: list[protocol.ExtractedTopic]) -> None:  # fmt: skip
    """Every evidence chunk is in the committed generation (with the sent digest) of an indexed class document."""
    evidence = [e for topic in topics for e in topic.evidence]  # every item: two topics may cite one chunk
    ids = sorted({str(e.chunk_id) for e in evidence})
    found = {row.id: row for row in session.execute(_EVIDENCE, {"ids": ids, "c": course_id})}
    for item in evidence:
        row = found.get(item.chunk_id)
        if row is None or row.document_id != item.document_id or row.content_digest != sent.get(item.document_id):
            raise protocol.Rejected("stale_evidence")


def _record_done(ctx: TopicsContext, course_id: uuid.UUID, digest: str, outcome: str, result: WriteResult) -> None:
    with ctx.session_factory() as session:
        session.execute(_DONE, {"c": course_id, "digest": digest, "outcome": outcome, "extracted": outcome == "extracted",
                                "model_name": protocol.MODEL_NAME, "model_version": protocol.MODEL_VERSION,
                                "created": result.created, "matched": result.matched})  # fmt: skip
        session.commit()


def _fail(ctx: TopicsContext, course_id: uuid.UUID, digest: str, code: str, *, permanent: bool = False) -> str:
    s = ctx.settings
    try:
        with ctx.session_factory() as session:
            session.execute(_FAILED, {
                "c": course_id, "digest": digest, "code": code, "permanent": permanent,
                "first": s.topic_extraction_max_failures if permanent else 1, "delay": s.topic_extraction_retry_seconds,
            })  # fmt: skip
            session.commit()
    except SQLAlchemyError as exc:  # the claim expires; the next tick decides
        log.warning("topics_failure_unrecorded course_id=%s code=%s error=%s", course_id, code, type(exc).__name__)
    log.warning("topics_failed course_id=%s code=%s", course_id, code)
    return "failed"


def _release(ctx: TopicsContext, course_id: uuid.UUID) -> None:
    with ctx.session_factory() as session:
        session.execute(_RELEASE, {"c": course_id})
        session.commit()
