"""CE side of the PROPOSED studygraph.topics/1 (AI-2's provider, docs/topic-extraction-handoff.md).

Wire shape as AI-2 implemented it (services/ai-service/app/topics/protocol.py), including its two changes from the
handoff draft:
- evidence names a chunk, `{document_id, chunk_id}`: CE checks every chunk against its own tables (the chunk belongs
  to the course's committed index generation of that document, whose content digest is the one CE sent);
- 409 `content_changed` means a listed document has no indexed class content any more; 422 `insufficient_material`
  means the material yields no topic.

`verify_response` holds every rule that needs no database. Any violation rejects the whole response: nothing of it
is stored. The database checks (evidence, course context) are in app/topics/extraction.py.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass

from ..harvest import queries
from .catalogue import CatalogueError, normalize_name, topic_key

PROTOCOL = "studygraph.topics/1"
CAPABILITIES_PATH = "/ai/v1/topics/capabilities"
EXTRACT_PATH = "/ai/v1/topics/extract"
# The pinned, deterministic extractor. A new version is a reviewed pin upgrade (a change here).
MODEL_NAME = "studygraph-topics"
MODEL_VERSION = "0.2.0"
MAX_DOCUMENTS = 200
MAX_TOPICS = 20
MIN_QUERIES = 3
MAX_QUERIES = 5
MAX_EVIDENCE = 5
NAME_CHARS = (2, 120)
CAPABILITY_KEYS = frozenset({"protocol", "service", "mock", "model", "max_documents", "max_topics",
                             "min_queries_per_topic", "max_queries_per_topic", "origins"})  # fmt: skip
RESPONSE_KEYS = frozenset({"protocol", "request_id", "mock", "course_id", "model", "topics"})
TOPIC_KEYS = frozenset({"name", "query_candidates", "evidence"})
_SERVICE = re.compile(r"[a-z][a-z0-9-]{0,39}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# No course context: the context-free screens of app/harvest/queries.py (length, words, control characters, e-mail,
# URL, long digit runs, UUIDs). AI-2 guarantees them, so a failure rejects the response. The course-context screens
# (course code, join code, member names) are applied by the writer, which drops such a candidate.
_NO_CONTEXT = queries.CourseContext(uuid.UUID(int=0), "", "", ())


class Rejected(Exception):
    """The response (or the call) cannot be used. `code` is fixed and safe to log and to store."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Capabilities:
    ready: bool
    reason: str | None  # fixed code, safe to log
    max_documents: int = 0
    max_topics: int = 0
    max_queries: int = 0


@dataclass(frozen=True)
class Evidence:
    document_id: uuid.UUID
    chunk_id: uuid.UUID


@dataclass(frozen=True)
class ExtractedTopic:
    name: str  # normalized exactly as app/topics/catalogue stores names
    query_candidates: tuple[str, ...]
    evidence: tuple[Evidence, ...]


def validate_capabilities(status: int, body: object) -> Capabilities:
    """Ready only for the pinned, non-mock extractor that reads class material, with in-protocol limits."""
    if status != 200 or not isinstance(body, dict):
        return Capabilities(False, f"probe_http_{status}" if status != 200 else "probe_invalid_body")
    if set(body) != CAPABILITY_KEYS:
        return Capabilities(False, "capabilities_shape")
    if body["protocol"] != PROTOCOL:
        return Capabilities(False, "protocol_mismatch")
    if body["mock"] is not False:
        return Capabilities(False, "mock_service")
    if not isinstance(body["service"], str) or not _SERVICE.fullmatch(body["service"]):
        return Capabilities(False, "capabilities_shape")
    model = body["model"]
    if not isinstance(model, dict) or set(model) != {"name", "version"}:
        return Capabilities(False, "capabilities_shape")
    if (model["name"], model["version"]) != (MODEL_NAME, MODEL_VERSION):
        return Capabilities(False, "model_mismatch")
    if body["origins"] != ["class"]:
        return Capabilities(False, "origins_mismatch")
    limits = (body["max_documents"], body["max_topics"], body["min_queries_per_topic"], body["max_queries_per_topic"])
    if not all(type(v) is int for v in limits):
        return Capabilities(False, "capabilities_shape")
    max_documents, max_topics, min_queries, max_queries = limits
    if not (1 <= max_documents <= MAX_DOCUMENTS and 1 <= max_topics <= MAX_TOPICS
            and min_queries == MIN_QUERIES and MIN_QUERIES <= max_queries <= MAX_QUERIES):  # fmt: skip
        return Capabilities(False, "capabilities_shape")
    return Capabilities(True, None, max_documents, max_topics, max_queries)


def build_request(course_id: uuid.UUID, documents: list[tuple[uuid.UUID, str]], max_topics: int, max_queries: int,
                  request_id: uuid.UUID | None = None) -> dict:  # fmt: skip
    """Identifiers and digests only: no text, title, user or course name leaves core-api."""
    return {
        "protocol": PROTOCOL,
        "request_id": str(request_id or uuid.uuid4()),
        "course_id": str(course_id),
        "documents": [{"document_id": str(d), "content_digest": digest} for d, digest in documents],
        "max_topics": max_topics,
        "max_queries_per_topic": max_queries,
    }


def error_code(body: object) -> str | None:
    """The code of the shared error envelope {"error": {"code", "message", "retryable"}}, or None."""
    if isinstance(body, dict) and set(body) == {"error"} and isinstance(body["error"], dict):
        code = body["error"].get("code")
        if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,39}", code):
            return code
    return None


def _uuid(value: object) -> uuid.UUID:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise Rejected("invalid_evidence")
    return uuid.UUID(value)


def _name(value: object) -> str:
    if not isinstance(value, str) or not NAME_CHARS[0] <= len(value) <= NAME_CHARS[1]:
        raise Rejected("invalid_topic")
    try:
        name = normalize_name(value)
    except CatalogueError:
        raise Rejected("invalid_topic") from None
    if name != value:  # AI-2 sends names trimmed, NFC, single-spaced, without control characters
        raise Rejected("invalid_topic")
    return name


def _queries(value: object, max_queries: int) -> tuple[str, ...]:
    if not isinstance(value, list) or not MIN_QUERIES <= len(value) <= max_queries:
        raise Rejected("invalid_query")
    seen = set()
    for query in value:
        if not isinstance(query, str) or unicodedata.normalize("NFC", query) != query:
            raise Rejected("invalid_query")
        try:
            queries.screen(query, _NO_CONTEXT)
        except queries.QueryRefused:
            raise Rejected("invalid_query") from None
        if query.casefold() in seen:
            raise Rejected("invalid_query")
        seen.add(query.casefold())
    return tuple(value)


def _evidence(value: object, documents: set[uuid.UUID]) -> tuple[Evidence, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_EVIDENCE:
        raise Rejected("invalid_evidence")
    items, chunks = [], set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"document_id", "chunk_id"}:
            raise Rejected("invalid_evidence")
        evidence = Evidence(_uuid(item["document_id"]), _uuid(item["chunk_id"]))
        if evidence.document_id not in documents:
            raise Rejected("foreign_evidence")
        if evidence.chunk_id in chunks:
            raise Rejected("invalid_evidence")
        chunks.add(evidence.chunk_id)
        items.append(evidence)
    return tuple(items)


def verify_response(request: dict, body: object) -> list[ExtractedTopic]:
    """Every rule that needs no database; Rejected(code) for the first violation."""
    if not isinstance(body, dict) or set(body) != RESPONSE_KEYS:
        raise Rejected("invalid_response")
    if body["protocol"] != PROTOCOL:
        raise Rejected("protocol_mismatch")
    if body["mock"] is not False:  # literally false: never store mock output
        raise Rejected("mock_response")
    if body["request_id"] != request["request_id"]:
        raise Rejected("request_mismatch")
    if body["course_id"] != request["course_id"]:
        raise Rejected("foreign_course")
    model = body["model"]
    if not isinstance(model, dict) or set(model) != {"name", "version"}:
        raise Rejected("invalid_response")
    if (model["name"], model["version"]) != (MODEL_NAME, MODEL_VERSION):
        raise Rejected("model_mismatch")
    topics = body["topics"]
    if not isinstance(topics, list) or not 1 <= len(topics) <= request["max_topics"]:
        raise Rejected("invalid_response")
    documents = {uuid.UUID(d["document_id"]) for d in request["documents"]}
    result, keys = [], set()
    for topic in topics:
        if not isinstance(topic, dict) or set(topic) != TOPIC_KEYS:
            raise Rejected("invalid_topic")
        name = _name(topic["name"])
        if topic_key(name) in keys:
            raise Rejected("duplicate_topic")
        keys.add(topic_key(name))
        result.append(ExtractedTopic(name, _queries(topic["query_candidates"], request["max_queries_per_topic"]),
                                     _evidence(topic["evidence"], documents)))  # fmt: skip
    return result
