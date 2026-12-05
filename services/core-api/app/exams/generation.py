"""AI exam drafts from an exam's blueprint (M9-A2), over the PROPOSED studygraph.exam/1 profile.

docs/ai1-contract-proposals.md item 4 and docs/ai1-provider.md describe exam/1; it is not in the shared contract,
so EXAM_GENERATION_ENABLED stays off by default and this path is only for an environment that runs the AI-1 real
provider. The adapter adds no new storage, review or export logic:

1. The owning professor asks for drafts for some or all rows of an exam's blueprint (topic, type, difficulty,
   Bloom level, count). Rows without a topic, type or difficulty cannot be generated and are reported as skipped.
2. core-api sends one exam/1 request (class material only) and checks the COMPLETE response before anything is
   stored: exact shapes and echoes, one question per requested slot and criteria, every draft through the bank's
   own parse_question and check_references, every citation verified against the course's indexed class chunks
   (the quiz's verify_question_citations). One failure rejects the whole response; nothing is repaired.
3. Each draft is then created through bank.create_question, so it is an ordinary unapproved bank question
   (status "draft", audited, counted against the bank limit). Approval, fill-from-blueprint, finalization and
   export are the existing endpoints, unchanged; nothing is approved or added to an exam here.

Drafts and answer keys live only in the professor-only question bank: students cannot read bank questions, and
AI retrieval reads indexed course chunks only, never questions.
"""

from __future__ import annotations

import json
import logging
import time
import types
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from sqlalchemy import text

from ..chat.client import CapabilityCache, ChatUpstreamError, _parse_json
from ..config import Settings
from ..errors import ApiError
from ..quiz.access import short_tx
from ..quiz.client import INSUFFICIENT_EVIDENCE, PROBE_MAX_RESPONSE_BYTES, AiQuizClient, refusal_code
from ..quiz.protocol import ProposedCitation, QuizCapabilities, canonical_uuid
from ..quiz.protocol import validate_capabilities as validate_quiz_capabilities
from ..quiz.provenance import VerificationFailed, verify_question_citations
from . import bank
from .access import exam_not_found, require_exam_owner
from .validation import QuestionContent, invalid_blueprint, parse_question

log = logging.getLogger(__name__)

PROTOCOL = "studygraph.exam/1"
CAPABILITIES_PATH = "/ai/v1/exam/capabilities"
GENERATE_PATH = "/ai/v1/exam/generate"
USER_AGENT = "studygraph-core-api/exam-client"
MAX_QUESTIONS = 50  # per request (exam/1)
RESPONSE_KEYS = frozenset({"protocol", "request_id", "course_id", "scope", "mock", "grounded", "model", "questions"})
CITATION_KEYS = frozenset({"chunk_id", "document_id", "origin", "locator", "quote"})


class ProtocolViolation(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def unavailable() -> ApiError:
    return ApiError(503, "exam_generation_unavailable", "Generating exam questions is not available right now.")


# --- the AI client: the quiz client's transport, exam/1 paths and deadlines ------------------------------------


class AiExamClient(AiQuizClient):
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        super().__init__(settings, transport=transport, clock=clock)
        self.cache = CapabilityCache(settings.quiz_capabilities_cache_seconds, clock=clock)

    def __repr__(self) -> str:
        return f"AiExamClient(url={self._url}, token={'set' if self._token else 'unset'})"

    def _headers(self, *, json_body: bool) -> dict[str, str]:
        headers = super()._headers(json_body=json_body)
        headers["User-Agent"] = USER_AGENT
        headers["X-StudyGraph-Protocol"] = PROTOCOL
        return headers

    def _new_client(self) -> httpx.AsyncClient:
        s = self._settings
        timeout = httpx.Timeout(connect=s.quiz_connect_timeout_seconds, read=s.exam_generate_deadline_seconds,
                                write=s.quiz_read_timeout_seconds, pool=s.quiz_connect_timeout_seconds)  # fmt: skip
        return httpx.AsyncClient(transport=self._transport, trust_env=False, follow_redirects=False, timeout=timeout,
                                 limits=httpx.Limits(max_connections=1, max_keepalive_connections=0), http2=False)  # fmt: skip

    async def capabilities(self) -> QuizCapabilities:  # type: ignore[override]
        cached = self.cache.get(self._cache_key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        try:
            response = await self._exchange("GET", CAPABILITIES_PATH, None,
                                            deadline=self._settings.quiz_probe_deadline_seconds,
                                            max_bytes=PROBE_MAX_RESPONSE_BYTES)  # fmt: skip
            body = _parse_json(response) if response.status == 200 else None
            result = validate_capabilities(response.status, body)
        except ChatUpstreamError as exc:
            result = QuizCapabilities(False, f"probe_{exc.code}")
        self.cache.put(self._cache_key, result)  # type: ignore[arg-type]
        return result

    async def generate(self, payload: dict) -> object:
        """POST once (never retried). Parsed JSON of a 200, else ChatUpstreamError."""
        s = self._settings
        body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        response = await self._exchange("POST", GENERATE_PATH, body, deadline=s.exam_generate_deadline_seconds,
                                        max_bytes=s.quiz_max_response_bytes * 4,
                                        usage_course=payload.get("course_id"))  # fmt: skip
        if response.status == 422 and refusal_code(response) == INSUFFICIENT_EVIDENCE:
            raise ChatUpstreamError(INSUFFICIENT_EVIDENCE)
        if response.status != 200:
            raise ChatUpstreamError(f"http_{response.status}")
        return _parse_json(response)


def validate_capabilities(status: int, body: object) -> QuizCapabilities:
    """exam/1 capabilities have the quiz/1 shape with the exam protocol."""
    if isinstance(body, dict) and body.get("protocol") == PROTOCOL:
        body = {**body, "protocol": "studygraph.quiz/1"}
    elif status == 200:
        return QuizCapabilities(False, "protocol_mismatch")
    return validate_quiz_capabilities(status, body)


# --- the blueprint rows ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    id: uuid.UUID
    topic_id: uuid.UUID | None
    topic_name: str | None
    qtype: str | None
    difficulty: str | None
    bloom_level: str | None
    count: int

    @property
    def criteria(self) -> tuple:
        return (str(self.topic_id), self.qtype, self.difficulty, self.bloom_level)


def load_rows(factory, user, course_id: uuid.UUID, exam_id: uuid.UUID, row_ids: list | None) -> list[Row]:
    with short_tx(factory, read_only=True) as session:
        require_exam_owner(session, user, course_id)
        if session.execute(text("SELECT 1 FROM exams WHERE id = :e AND course_id = :c"),
                           {"e": exam_id, "c": course_id}).first() is None:  # fmt: skip
            raise exam_not_found()
        rows = [Row(r.id, r.topic_id, r.name, r.qtype, r.difficulty, r.bloom_level, r.question_count)
                for r in session.execute(
                    text("SELECT r.id, r.topic_id, t.name, r.qtype, r.difficulty, r.bloom_level, r.question_count "
                         "FROM exam_blueprint_rows r LEFT JOIN topics t ON t.id = r.topic_id AND t.course_id = r.course_id "
                         "WHERE r.exam_id = :e AND r.course_id = :c ORDER BY r.position"),
                    {"e": exam_id, "c": course_id})]  # fmt: skip
    if row_ids is not None:
        known = {r.id for r in rows}
        for index, row_id in enumerate(row_ids):
            if row_id is None or row_id not in known:
                raise invalid_blueprint(index, "unknown_row", "This blueprint row does not exist in this exam.")
        wanted = set(row_ids)
        rows = [r for r in rows if r.id in wanted]
    return rows


def build_request(request_id: uuid.UUID, course_id: uuid.UUID, rows: list[Row]) -> dict:
    topics = {}
    for row in rows:
        topics.setdefault(str(row.topic_id), {"topic_id": str(row.topic_id), "name": row.topic_name})
    return {"protocol": PROTOCOL, "request_id": str(request_id), "course_id": str(course_id), "scope": "class_only",
            "allowed_origins": ["class"], "topics": list(topics.values()),
            "rows": [{"topic_id": str(r.topic_id), "type": r.qtype, "difficulty": r.difficulty,
                      "bloom_level": r.bloom_level, "count": r.count} for r in rows]}  # fmt: skip


# --- the complete response, before anything is stored ---------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    content: QuestionContent
    citations: tuple[ProposedCitation, ...]


def _citation(value: object) -> ProposedCitation:
    if not isinstance(value, dict) or set(value) != CITATION_KEYS:
        raise ProtocolViolation("citation_keys")
    chunk_id, document_id = canonical_uuid(value["chunk_id"]), canonical_uuid(value["document_id"])
    if chunk_id is None or document_id is None:
        raise ProtocolViolation("citation_identity")
    if value["origin"] != "class":
        raise ProtocolViolation("citation_origin")
    if not isinstance(value["locator"], dict) or not isinstance(value["quote"], str) or not value["quote"].strip():
        raise ProtocolViolation("citation_shape")
    return ProposedCitation(chunk_id, document_id, "class", value["locator"], value["quote"])


def validate_response(body: object, request: dict) -> tuple[dict, list[Draft]]:
    """(model, drafts) of a response that is complete and consistent with the request; ProtocolViolation otherwise."""
    if not isinstance(body, dict) or set(body) != RESPONSE_KEYS:
        raise ProtocolViolation("response_keys")
    for name in ("protocol", "request_id", "course_id", "scope"):
        if body[name] != request[name]:
            raise ProtocolViolation(f"echo_{name}")
    if body["mock"] is not False or body["grounded"] is not True:
        raise ProtocolViolation("mock_or_ungrounded")
    model = body["model"]
    if not isinstance(model, dict) or set(model) != {"name", "version"} \
            or not all(isinstance(model[k], str) and 0 < len(model[k]) <= 100 for k in model):  # fmt: skip
        raise ProtocolViolation("model")
    questions = body["questions"]
    wanted = Counter()
    for row in request["rows"]:
        wanted[(row["topic_id"], row["type"], row["difficulty"], row["bloom_level"])] += row["count"]
    if not isinstance(questions, list) or len(questions) != sum(wanted.values()):
        raise ProtocolViolation("question_count")
    drafts, got = [], Counter()
    for item in questions:
        if not isinstance(item, dict) or set(item) != {"draft", "citations"}:
            raise ProtocolViolation("question_keys")
        if not isinstance(item["draft"], dict):
            raise ProtocolViolation("draft_shape")
        try:
            content = parse_question(item["draft"])  # the bank's own validation, unchanged
        except ApiError as exc:
            raise ProtocolViolation(f"draft_{exc.extra.get('reason', 'invalid')}") from None
        citations = item["citations"]
        if not isinstance(citations, list) or not 1 <= len(citations) <= 4:
            raise ProtocolViolation("citation_count")
        cited = tuple(_citation(c) for c in citations)
        pages = {(c.document_id, c.locator.get("page")) for c in cited}
        if any(ref not in pages for ref in content.source_refs):
            raise ProtocolViolation("source_ref_not_cited")
        got[(str(content.topic_id), content.qtype, content.difficulty, content.bloom_level)] += 1
        drafts.append(Draft(content, cited))
    if got != wanted:
        raise ProtocolViolation("criteria_mismatch")
    return model, drafts


def verify(factory, user, course_id: uuid.UUID, drafts: list[Draft], settings: Settings) -> None:
    """Every citation against the course's indexed class chunks and every reference against the bank's rules."""
    with short_tx(factory) as session:
        require_exam_owner(session, user, course_id)
        verify_question_citations(session, course_id, tuple(types.SimpleNamespace(citations=d.citations) for d in drafts))
        for draft in drafts:
            bank.check_references(session, course_id, draft.content)
        count = session.execute(text("SELECT count(*) FROM questions WHERE course_id = :c AND version IS NOT NULL"),
                                {"c": course_id}).scalar_one()  # fmt: skip
        if count + len(drafts) > settings.exam_max_bank_questions:
            raise ApiError(409, "question_limit_reached", "This course's question bank is full.",
                           extra={"limit": settings.exam_max_bank_questions})  # fmt: skip
        session.rollback()  # read and lock only; nothing is written here


def persist(factory, settings, user, course_id: uuid.UUID, drafts: list[Draft]) -> list[str]:
    """Each draft through the bank's create path: an unapproved, audited bank question."""
    created = []
    for draft in drafts:
        answer = bank.create_question(factory, settings, user, course_id, uuid.uuid4(), draft.content)
        created.append(answer.body["id"])
    return created


async def generate_drafts(state, user, course_id: uuid.UUID, exam_id: uuid.UUID, row_ids: list | None) -> dict:
    from starlette.concurrency import run_in_threadpool

    settings, factory, client = state.settings, state.session_factory, state.exam_client
    if client is None or not client.configured:
        raise unavailable()
    rows = await run_in_threadpool(load_rows, factory, user, course_id, exam_id, row_ids)
    ready = [r for r in rows if r.topic_id is not None and r.topic_name and r.qtype and r.difficulty]
    skipped = [{"blueprint_row_id": str(r.id), "reason": "criteria_incomplete"} for r in rows if r not in ready]
    if not ready:
        raise ApiError(422, "nothing_to_generate",
                       "Give each blueprint row a topic, a question type and a difficulty to generate drafts for it.")
    capabilities = await client.capabilities()
    if not capabilities.ready or "class_only" not in capabilities.scopes \
            or any(r.qtype not in capabilities.question_types for r in ready) \
            or len({r.topic_id for r in ready}) > capabilities.max_topics:  # fmt: skip
        log.warning("exam_generation_not_ready reason=%s", capabilities.reason)
        raise unavailable()
    limit = min(MAX_QUESTIONS, capabilities.max_questions)
    if sum(r.count for r in ready) > limit:
        raise ApiError(422, "generation_too_large",
                       f"Generate at most {limit} questions at a time: choose fewer blueprint rows.")
    request_id = uuid.uuid4()
    payload = build_request(request_id, course_id, ready)
    started = time.monotonic()
    try:
        body = await client.generate(payload)
    except ChatUpstreamError as exc:
        log.warning("exam_generation_failed request_id=%s code=%s", request_id, exc.code)
        if exc.code == INSUFFICIENT_EVIDENCE:
            raise ApiError(422, "exam_insufficient_material",
                           "There is not enough indexed course material on these topics yet.") from None
        if exc.code in ("deadline", "timeout"):
            raise ApiError(504, "exam_generation_timeout", "Generating the questions took too long. Try fewer.") from None
        raise unavailable() from None
    try:
        model, drafts = validate_response(body, payload)
        await run_in_threadpool(verify, factory, user, course_id, drafts, settings)
    except (ProtocolViolation, VerificationFailed) as exc:
        log.warning("exam_generation_rejected request_id=%s reason=%s", request_id, exc.reason)
        raise ApiError(502, "exam_generation_rejected",
                       "The generated questions did not pass our checks, so none were saved. Try again.") from None
    created = await run_in_threadpool(persist, factory, settings, user, course_id, drafts)
    log.info("exam_drafts_generated request_id=%s exam_id=%s drafts=%d seconds=%.1f model=%s",
             request_id, exam_id, len(created), time.monotonic() - started, model["name"])  # fmt: skip
    return {"request_id": str(request_id), "model": model, "question_ids": created, "skipped_rows": skipped}
