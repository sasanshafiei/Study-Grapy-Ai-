"""studygraph.topics/1 (PROPOSED): wire schemas and the rules a schema cannot express.

Not part of the shared OpenAPI contract and with no CE adapter yet, so, like AI-1's exam/1, it is served
only by the real provider (TOPICS_PROVIDER=real) and documented as a proposal (docs/topic-extraction-handoff.md,
"AI-2 provider"). Two deliberate changes from the handoff draft, both forced by the read path (the
retriever routine of revision 0009 returns chunk ids and locators, not section ordinals or content
digests, and the AI side may not read tables):

- evidence names a chunk, `{document_id, chunk_id}`; CE maps the chunk to its section through its own
  chunks table and checks that the chunk belongs to the generation with the digest it sent;
- the AI cannot see digests, so it cannot answer 409 for a changed digest. It answers 409 `content_changed`
  when a listed document has no indexed class content, and CE's evidence check catches a re-index that
  lands between its digest check and the call.

`check_response` is run on every response before it is sent: a response that breaks these rules is a
provider bug and is never served.
"""

from __future__ import annotations

import re
import unicodedata

PROTOCOL = "studygraph.topics/1"
MAX_DOCUMENTS = 200
MAX_TOPICS = 20
MIN_QUERIES = 3
MAX_QUERIES = 5
MAX_EVIDENCE = 5
NAME_CHARS = (2, 120)
QUERY_CHARS = (2, 120)
# core-api's approval rule (app/harvest/queries.py): at most 8 words per query.
MAX_QUERY_WORDS = 8

UUID = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"}
SHA256 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
MODEL_ID = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,99}$"}
MODEL = {"type": "object", "additionalProperties": False, "required": ["name", "version"],
         "properties": {"name": MODEL_ID, "version": MODEL_ID}}

REQUEST_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "request_id", "course_id", "documents", "max_topics", "max_queries_per_topic"],
    "properties": {
        "protocol": {"const": PROTOCOL},
        "request_id": UUID,
        "course_id": UUID,
        "documents": {
            "type": "array", "minItems": 1, "maxItems": MAX_DOCUMENTS,
            "items": {"type": "object", "additionalProperties": False, "required": ["document_id", "content_digest"],
                      "properties": {"document_id": UUID, "content_digest": SHA256}},
        },
        "max_topics": {"type": "integer", "minimum": 1, "maximum": MAX_TOPICS},
        "max_queries_per_topic": {"type": "integer", "minimum": MIN_QUERIES, "maximum": MAX_QUERIES},
    },
}

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "request_id", "mock", "course_id", "model", "topics"],
    "properties": {
        "protocol": {"const": PROTOCOL},
        "request_id": UUID,
        "mock": {"const": False},
        "course_id": UUID,
        "model": MODEL,
        "topics": {
            "type": "array", "minItems": 1, "maxItems": MAX_TOPICS,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["name", "query_candidates", "evidence"],
                "properties": {
                    "name": {"type": "string", "minLength": NAME_CHARS[0], "maxLength": NAME_CHARS[1]},
                    "query_candidates": {
                        "type": "array", "minItems": MIN_QUERIES, "maxItems": MAX_QUERIES,
                        "items": {"type": "string", "minLength": QUERY_CHARS[0], "maxLength": QUERY_CHARS[1]}},
                    "evidence": {
                        "type": "array", "minItems": 1, "maxItems": MAX_EVIDENCE,
                        "items": {"type": "object", "additionalProperties": False,
                                  "required": ["document_id", "chunk_id"],
                                  "properties": {"document_id": UUID, "chunk_id": UUID}}},
                },
            },
        },
    },
}

CAPABILITIES_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "service", "mock", "model", "max_documents", "max_topics", "min_queries_per_topic",
                 "max_queries_per_topic", "origins"],
    "properties": {
        "protocol": {"const": PROTOCOL},
        "service": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,39}$"},
        "mock": {"const": False},
        "model": MODEL,
        "max_documents": {"const": MAX_DOCUMENTS},
        "max_topics": {"const": MAX_TOPICS},
        "min_queries_per_topic": {"const": MIN_QUERIES},
        "max_queries_per_topic": {"const": MAX_QUERIES},
        "origins": {"const": ["class"]},
    },
}

_SPACES = re.compile(r"\s+")
# The context-free part of core-api's screen (app/harvest/queries.py). Course codes, join codes and member
# names need CE's course context: CE screens those again before anything can be approved.
_URL = re.compile(r"(?i)\b(?:https?://|www\.)|\b[a-z0-9-]+\.(?:com|org|net|edu|io|de|tr|uk)\b")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
_DIGITS = re.compile(r"\d{5,}")
_UUID = re.compile(r"(?i)[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")
# Stricter than CE: anything shaped like a course or join code (letters then 3+ digits, e.g. CHEM101,
# BIO-1010) or a long letter-digit token is dropped, since the AI side cannot see the course's real codes.
_CODE = re.compile(r"(?i)\b[a-z]{2,6}[-_ ]?\d{3,}[a-z]?\b|\b(?=\w*\d)(?=\w*[a-z])\w{6,}\b")


class ProtocolError(ValueError):
    """A request or response outside studygraph.topics/1 (the message is safe to log)."""


def compare_key(value: str) -> str:
    """Uniqueness form: CE's topic_key (NFC, whitespace collapsed, case-insensitive), NFKC-folded too."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", value)).strip().casefold()


def has_controls(value: str) -> bool:
    return any(unicodedata.category(ch).startswith("C") for ch in value)


def query_problem(query: str) -> str | None:
    """Why a query (or topic name) cannot be proposed, or None. Mirrors core-api's screen plus _CODE."""
    if not QUERY_CHARS[0] <= len(query) <= QUERY_CHARS[1] or query != query.strip() or "  " in query:
        return "length or spacing"
    if len(query.split()) > MAX_QUERY_WORDS:
        return "too many words"
    if has_controls(query):
        return "control characters"
    if _EMAIL.search(query) or _URL.search(query):
        return "e-mail address or URL"
    if _DIGITS.search(query) or _UUID.search(query) or _CODE.search(query):
        return "identifier-like token"
    return None


def validate_request(payload: dict) -> None:
    ids = [d["document_id"] for d in payload["documents"]]
    if len(set(ids)) != len(ids):
        raise ProtocolError("documents repeat a document_id")


def check_response(request: dict, response: dict, chunks: dict[str, str], model: tuple[str, str]) -> None:
    """Rules beyond the schema. `chunks` maps every chunk id read for the listed documents to its document id."""
    if response["request_id"] != request["request_id"] or response["course_id"] != request["course_id"]:
        raise ProtocolError("response does not echo the request")
    if (response["model"]["name"], response["model"]["version"]) != model:
        raise ProtocolError("response does not name the pinned model")
    topics = response["topics"]
    if not 1 <= len(topics) <= request["max_topics"]:
        raise ProtocolError("topic count outside 1..max_topics")
    names = set()
    for topic in topics:
        _check_topic(topic, request["max_queries_per_topic"], chunks)
        key = compare_key(topic["name"])
        if key in names:
            raise ProtocolError("topic names repeat")
        names.add(key)


def _check_topic(topic: dict, max_queries: int, chunks: dict[str, str]) -> None:
    name = topic["name"]
    if name != name.strip() or has_controls(name) or query_problem(name):
        raise ProtocolError("topic name breaks the text rules")
    queries = topic["query_candidates"]
    if not MIN_QUERIES <= len(queries) <= max_queries:
        raise ProtocolError("query count outside 3..max_queries_per_topic")
    if len({compare_key(q) for q in queries}) != len(queries):
        raise ProtocolError("queries repeat within a topic")
    if any(query_problem(q) for q in queries):
        raise ProtocolError("a query fails the screen")
    seen = set()
    for item in topic["evidence"]:
        if chunks.get(item["chunk_id"]) != item["document_id"]:
            raise ProtocolError("evidence names a chunk outside the listed documents")
        if item["chunk_id"] in seen:
            raise ProtocolError("evidence repeats a chunk")
        seen.add(item["chunk_id"])
