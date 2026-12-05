"""A deterministic in-process studygraph.recommendations/1 service for the adapter tests (no socket).

FakeRanker picks candidates in request order and cites the topic's evidence honestly (a recent window
backs low_recent_accuracy, a prediction backs low_prediction, a topic without evidence is not_practised).
It is NOT AI-2's ranker: the real one is exercised against the adapter in contracts/tests and in the
disposable rehearsal. Knobs inject the faults the adapter must survive.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

from tests.m8_support import TOKEN, raw_response

PROTOCOL = "studygraph.recommendations/1"


def _json(status: int, body) -> httpx.Response:
    return raw_response(status, json.dumps(body).encode())


@dataclass
class FakeRanker:
    model: dict = field(default_factory=lambda: {"name": "studygraph-rank", "version": "0.1.0"})
    mock: object = False
    max_items: int = 6
    max_evidence: int = 500
    max_candidates: int = 300
    # "ok" | "timeout" | "connect" | "http_503" | "not_json" | "slow" (sleeps `delay` seconds first)
    mode: str = "ok"
    delay: float = 0.0
    requests: list = field(default_factory=list)
    probes: int = 0
    tamper: object = None  # optional callable(response) -> response
    on_request: object = None  # optional callable(request body), run while the ranking request is in flight

    def capabilities(self) -> dict:
        return {"protocol": PROTOCOL, "service": "ai-service", "mock": self.mock, "model": self.model,
                "max_items": self.max_items, "max_evidence": self.max_evidence,
                "max_candidates": self.max_candidates}  # fmt: skip

    @staticmethod
    def rank(request: dict) -> list[dict]:
        evidence: dict[str, dict[str, str]] = {}
        for ev in request["evidence"]:
            evidence.setdefault(ev["topic_id"], {})[ev["kind"]] = ev["evidence_id"]
        items = []
        for cand in request["candidates"]:
            topic = evidence.get(cand["topic_id"], {})
            if "recent_window" in topic:
                item = {"reason_code": "low_recent_accuracy", "evidence_ids": [topic["recent_window"]]}
            elif "prediction" in topic:
                item = {"reason_code": "low_prediction", "evidence_ids": [topic["prediction"]]}
            else:
                item = {"reason_code": "not_practised", "evidence_ids": []}
            items.append({"candidate_id": cand["candidate_id"], **item})
        return items[: request["max_items"]]

    def response(self, request: dict) -> dict:
        return {"protocol": PROTOCOL, "request_id": request["request_id"], "mock": self.mock, "model": self.model,
                "items": self.rank(request)}  # fmt: skip

    async def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {TOKEN}"
        assert request.headers.get("x-studygraph-protocol") == PROTOCOL
        if request.url.path == "/ai/v1/recommendations/capabilities":
            self.probes += 1
            return _json(200, self.capabilities())
        assert request.url.path == "/ai/v1/recommendations/rank"
        body = json.loads(request.content)
        self.requests.append(body)
        if self.on_request is not None:
            self.on_request(body)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if self.mode == "connect":
            raise httpx.ConnectError("refused", request=request)
        if self.mode == "http_503":
            return _json(503, {"error": {"code": "unavailable", "message": "x", "retryable": True}})
        if self.mode == "not_json":
            return raw_response(200, b"<html>oops</html>", "text/html")
        if self.mode == "slow":
            import anyio

            await anyio.sleep(self.delay)
        response = self.response(body)
        if self.tamper is not None:
            response = self.tamper(response)
        return _json(200, response)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
