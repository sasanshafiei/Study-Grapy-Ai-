"""studygraph.topics/1 routes (AI-2, plan REQ-036, decision 0004). Enabled with TOPICS_PROVIDER=real.

Configuration (environment):
- AI1_RETRIEVER_DATABASE_URL  the restricted retriever role AI-1 already uses; topics need no new role,
                              table grant or migration. Unset: both routes answer 503 `unconfigured`.

The shared contract lists both paths (contracts/ai-service.openapi.yaml). With the default
TOPICS_PROVIDER=fixture the fixture service serves only the published example (contracts/fixtures/topics.json,
built from this extractor), marked mock, which core-api refuses. The real image (AI1_REAL=1) carries
psycopg and snowballstemmer, which this provider needs.

Request flow: shared transport rules (bearer token, protocol header, strict JSON, byte limit, error
envelope, injected by `register`), the schema and `protocol.validate_request`, then one read of the
course's indexed class chunks. A listed document without indexed class content answers 409
`content_changed`. Material that yields no topic answers 422 `insufficient_material`. Every response
passes `protocol.check_response` and the response schema before it is sent.

When the request asks for studygraph.usage/1 (decision 0006), a response carries its headers: model
`studygraph-topics`, the model version as prompt version, 0 tokens (no LLM call) and the extractor's latency.
"""

from __future__ import annotations

import logging
import os
import time

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker

from .. import usage
from ..ai1.store import StoreError
from . import extractor, protocol

log = logging.getLogger("ai2.topics")
PROTOCOL = protocol.PROTOCOL
CAPABILITIES_PATH = "/ai/v1/topics/capabilities"
EXTRACT_PATH = "/ai/v1/topics/extract"


def enabled() -> bool:
    return os.environ.get("TOPICS_PROVIDER", "fixture").strip().lower() == "real"


def capabilities() -> dict:
    return {
        "protocol": PROTOCOL, "service": "ai-service", "mock": False,
        "model": {"name": extractor.MODEL_NAME, "version": extractor.MODEL_VERSION},
        "max_documents": protocol.MAX_DOCUMENTS, "max_topics": protocol.MAX_TOPICS,
        "min_queries_per_topic": protocol.MIN_QUERIES, "max_queries_per_topic": protocol.MAX_QUERIES,
        "origins": ["class"],
    }  # fmt: skip


def _validator(schema: dict) -> Draft202012Validator:
    return Draft202012Validator(schema, format_checker=FormatChecker())


def build_response(payload: dict, chunks: list[extractor.Chunk]) -> dict:
    topics = extractor.extract(extractor.canonical_order(chunks), payload["max_topics"],
                               payload["max_queries_per_topic"])
    return {
        "protocol": PROTOCOL, "request_id": payload["request_id"], "mock": False,
        "course_id": payload["course_id"],
        "model": {"name": extractor.MODEL_NAME, "version": extractor.MODEL_VERSION},
        "topics": [{"name": t.name, "query_candidates": list(t.query_candidates),
                    "evidence": [{"document_id": d, "chunk_id": c} for d, c in t.evidence]} for t in topics],
    }


def register(app, spec, make_validator, authorize, read_payload, wire_error, *, reader=None) -> None:
    """`spec` and `make_validator` are unused: the stricter schemas in `protocol` (mock is always false) are a
    subset of the shared contract's, which tests check. The signature matches the other providers so app/main.py
    wires them all alike. Tests pass a fake `reader`."""
    if reader is None and os.environ.get("AI1_RETRIEVER_DATABASE_URL"):
        from .reader import ClassChunkReader

        reader = ClassChunkReader(os.environ["AI1_RETRIEVER_DATABASE_URL"])
    caps = capabilities()
    request_schema = _validator(protocol.REQUEST_SCHEMA)
    response_schema = _validator(protocol.RESPONSE_SCHEMA)
    _validator(protocol.CAPABILITIES_SCHEMA).validate(caps)
    model = (extractor.MODEL_NAME, extractor.MODEL_VERSION)

    def unconfigured():
        if reader is None:
            log.warning("topics unconfigured: AI1_RETRIEVER_DATABASE_URL")
            return wire_error(503, "unconfigured", "The real provider is not configured for this profile.")
        return None

    async def topics_capabilities(request: Request):
        authorize(request, PROTOCOL)
        if (error := unconfigured()) is not None:
            raise error
        return JSONResponse(caps)

    async def topics_extract(request: Request):
        authorize(request, PROTOCOL)
        if (error := unconfigured()) is not None:
            raise error
        payload = await read_payload(request)
        if not request_schema.is_valid(payload):
            raise wire_error(422, "invalid_request", "Request does not match the protocol schema.")
        try:
            protocol.validate_request(payload)
        except protocol.ProtocolError:
            raise wire_error(422, "invalid_request", "Request does not follow studygraph.topics/1.") from None
        started = time.monotonic()
        listed = [d["document_id"] for d in payload["documents"]]
        try:
            chunks = await run_in_threadpool(reader.load, payload["course_id"], listed)
        except StoreError as exc:
            raise wire_error(exc.status, exc.code, "The indexed material could not be read.") from None
        if {c.document_id for c in chunks} != set(listed):
            raise wire_error(409, "content_changed", "A listed document has no indexed class content.")
        result = await run_in_threadpool(build_response, payload, chunks)
        if not result["topics"]:
            raise wire_error(422, "insufficient_material", "The listed material yields no topic.")
        try:
            protocol.check_response(payload, result, {c.chunk_id: c.document_id for c in chunks}, model)
            response_schema.validate(result)
        except Exception:
            log.exception("topics response outside the protocol request_id=%s", payload["request_id"])
            raise wire_error(500, "internal_error", "The extractor produced a response outside the protocol.") from None
        latency = int((time.monotonic() - started) * 1000)
        log.info("topics request_id=%s documents=%d chunks=%d topics=%d latency_ms=%d", payload["request_id"],
                 len(listed), len(chunks), len(result["topics"]), latency)
        headers = None
        if usage.requested(request):
            headers = usage.headers(payload["request_id"], extractor.MODEL_NAME, extractor.MODEL_VERSION, latency, 0, 0)
        return JSONResponse(result, headers=headers)

    app.add_api_route(CAPABILITIES_PATH, topics_capabilities, methods=["GET"], name="topicsCapabilities")
    app.add_api_route(EXTRACT_PATH, topics_extract, methods=["POST"], name="topicsExtract")
