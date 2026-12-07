"""A deterministic in-process studygraph.topics/1 service for the CE adapter tests (no socket).

FakeTopics answers with the topics it is given, citing a real chunk of a listed document (from `chunks`, which a
DB test fills from the chunks table). It is NOT AI-2's extractor: the real one runs against the CE adapter in
contracts/tests/test_ce_topics_adapter.py and in the disposable end-to-end rehearsal. Knobs inject the faults the
adapter must refuse.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

from tests.m8_support import TOKEN, raw_response

PROTOCOL = "studygraph.topics/1"
CHEMISTRY = (
    ("Chemical equilibrium", ["Chemical equilibrium", "Chemical equilibrium Le Chatelier",
                              "Chemical equilibrium explained", "Chemical equilibrium worked example",
                              "Chemical equilibrium practice questions"]),
    ("Limiting reactant", ["Limiting reactant", "Limiting reactant explained", "Limiting reactant worked example"]),
    ("Activation energy", ["Activation energy", "Activation energy catalyst", "Activation energy explained",
                           "Activation energy worked example"]),
)  # fmt: skip


def _json(status: int, body) -> httpx.Response:
    return raw_response(status, json.dumps(body).encode())


@dataclass
class FakeTopics:
    chunks: dict = field(default_factory=dict)  # document id (str) -> [chunk id (str), ...]
    topics: tuple = CHEMISTRY
    model: dict = field(default_factory=lambda: {"name": "studygraph-topics", "version": "0.1.0"})
    mock: object = False
    # "ok" | "timeout" | "insufficient" | "content_changed" | "http_503" | "not_json"
    mode: str = "ok"
    requests: list = field(default_factory=list)
    probes: int = 0
    tamper: object = None  # optional callable(request, response) -> response

    def capabilities(self) -> dict:
        return {"protocol": PROTOCOL, "service": "ai-service", "mock": self.mock, "model": self.model,
                "max_documents": 200, "max_topics": 20, "min_queries_per_topic": 3, "max_queries_per_topic": 5,
                "origins": ["class"]}  # fmt: skip

    def response(self, request: dict) -> dict:
        documents = [d["document_id"] for d in request["documents"]]
        topics = []
        for index, (name, queries) in enumerate(self.topics[: request["max_topics"]]):
            document = documents[index % len(documents)]
            chunk = self.chunks.get(document, ["00000000-0000-4000-8000-000000000000"])[0]
            topics.append({"name": name, "query_candidates": queries[: request["max_queries_per_topic"]],
                           "evidence": [{"document_id": document, "chunk_id": chunk}]})  # fmt: skip
        return {"protocol": PROTOCOL, "request_id": request["request_id"], "mock": self.mock,
                "course_id": request["course_id"], "model": self.model, "topics": topics}  # fmt: skip

    async def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {TOKEN}"
        assert request.headers.get("x-studygraph-protocol") == PROTOCOL
        if request.url.path == "/ai/v1/topics/capabilities":
            self.probes += 1
            return _json(200, self.capabilities())
        assert request.url.path == "/ai/v1/topics/extract"
        body = json.loads(request.content)
        self.requests.append(body)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if self.mode == "insufficient":
            return _json(422, {"error": {"code": "insufficient_material", "message": "none", "retryable": False}})
        if self.mode == "content_changed":
            return _json(409, {"error": {"code": "content_changed", "message": "gone", "retryable": False}})
        if self.mode == "http_503":
            return _json(503, {"error": {"code": "unavailable", "message": "down", "retryable": True}})
        if self.mode == "not_json":
            return raw_response(200, b"<html>", "text/html")
        reply = self.response(body)
        if self.tamper is not None:
            reply = self.tamper(body, reply)
        return _json(200, reply)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
