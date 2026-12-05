"""HTTP client for studygraph.recommendations/1, on the M5/M7 transport (app/chat/client.py).

Same rules as the chat, quiz and mastery clients: a new AsyncClient per call, trust_env=False,
no redirects, identity encoding only, exactly one Content-Length that the raw body must match,
a running byte limit, strict JSON, and NO retry (the dashboard serves rule_based/1 instead).
The bearer token is only placed in the Authorization header; responses are never logged.

The capability probe accepts only the pinned, non-mock ranker (decision 0003, D5: `studygraph-rank`
/ `0.1.0`; a new version is a reviewed pin upgrade, i.e. a change to MODEL_NAME / MODEL_VERSION
here). Probe results, failures included, are cached per process for CAPABILITIES_CACHE_SECONDS.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ..chat.client import AiChatClient, CapabilityCache, ChatUpstreamError, _parse_json
from ..config import Settings
from . import protocol

log = logging.getLogger(__name__)

USER_AGENT = "studygraph-core-api/recommendations-client"
MODEL_NAME = "studygraph-rank"
MODEL_VERSION = "0.1.0"
CAPABILITIES_PATH = "/ai/v1/recommendations/capabilities"
RANK_PATH = "/ai/v1/recommendations/rank"
CAPABILITIES_CACHE_SECONDS = 30.0
PROBE_MAX_RESPONSE_BYTES = 16 * 1024
RANK_MAX_RESPONSE_BYTES = 64 * 1024
CAPABILITY_KEYS = frozenset({"protocol", "service", "mock", "model", "max_items", "max_evidence", "max_candidates"})
_SERVICE = re.compile(r"[a-z][a-z0-9-]{0,39}")

RecommendationUpstreamError = ChatUpstreamError


@dataclass(frozen=True)
class Capabilities:
    ready: bool
    reason: str | None  # fixed code, safe to log
    max_items: int = 0
    max_evidence: int = 0
    max_candidates: int = 0


def _bounded(value: object, high: int) -> bool:
    return type(value) is int and 1 <= value <= high


def validate_capabilities(status: int, body: object) -> Capabilities:
    """Ready only for the exact pinned identity of a non-mock provider with in-contract limits."""
    if status != 200 or not isinstance(body, dict):
        return Capabilities(False, f"probe_http_{status}" if status != 200 else "probe_invalid_body")
    if set(body) != CAPABILITY_KEYS:
        return Capabilities(False, "capabilities_shape")
    if body["protocol"] != protocol.PROTOCOL:
        return Capabilities(False, "protocol_mismatch")
    if body["mock"] is not False:  # literally false: the shipped fixture service answers true
        return Capabilities(False, "mock_service")
    if not isinstance(body["service"], str) or not _SERVICE.fullmatch(body["service"]):
        return Capabilities(False, "capabilities_shape")
    model = body["model"]
    if not isinstance(model, dict) or set(model) != {"name", "version"}:
        return Capabilities(False, "capabilities_shape")
    if (model["name"], model["version"]) != (MODEL_NAME, MODEL_VERSION):
        return Capabilities(False, "model_mismatch")
    limits = (body["max_items"], body["max_evidence"], body["max_candidates"])
    highs = (protocol.MAX_ITEMS, protocol.MAX_EVIDENCE, protocol.MAX_CANDIDATES)
    if not all(_bounded(v, h) for v, h in zip(limits, highs)):
        return Capabilities(False, "capabilities_shape")
    return Capabilities(True, None, *limits)


class AiRecommendationClient(AiChatClient):
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(settings, transport=transport, clock=clock)
        self.cache = CapabilityCache(CAPABILITIES_CACHE_SECONDS, clock=clock)

    def __repr__(self) -> str:
        return f"AiRecommendationClient(url={self._url}, token={'set' if self._token else 'unset'})"

    def _headers(self, *, json_body: bool) -> dict[str, str]:
        headers = super()._headers(json_body=json_body)
        headers["User-Agent"] = USER_AGENT
        headers["X-StudyGraph-Protocol"] = protocol.PROTOCOL
        return headers

    def _new_client(self) -> httpx.AsyncClient:
        deadline = self._settings.ai_recommendations_deadline_seconds
        connect = min(1.0, deadline)
        timeout = httpx.Timeout(connect=connect, read=deadline, write=deadline, pool=connect)
        return httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            timeout=timeout,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
            http2=False,
        )

    async def capabilities(self) -> Capabilities:  # type: ignore[override]
        key = (*self._cache_key, f"{MODEL_NAME}/{MODEL_VERSION}")
        cached = self.cache.get(key)  # type: ignore[arg-type]
        if cached is not None:
            return cached  # type: ignore[return-value]
        try:
            response = await self._exchange(
                "GET", CAPABILITIES_PATH, None,
                deadline=self._settings.ai_recommendations_deadline_seconds, max_bytes=PROBE_MAX_RESPONSE_BYTES,
            )  # fmt: skip
            body = _parse_json(response) if response.status == 200 else None
            result = validate_capabilities(response.status, body)
        except ChatUpstreamError as exc:
            result = Capabilities(False, f"probe_{exc.code}"[:40])
        self.cache.put(key, result)  # type: ignore[arg-type]
        if not result.ready:
            log.warning("recommendations_ai_not_ready reason=%s url=%s", result.reason, self._url)
        return result

    async def rank(self, body: bytes, course_id: uuid.UUID | None = None) -> object:
        """POST one ranking request once. The parsed JSON of a 200, else ChatUpstreamError (code safe to log).

        course_id only attributes the call in llm_usage; the request itself carries pseudonymous refs only."""
        response = await self._exchange(
            "POST", RANK_PATH, body,
            deadline=self._settings.ai_recommendations_deadline_seconds, max_bytes=RANK_MAX_RESPONSE_BYTES,
            usage_course=course_id,
        )  # fmt: skip
        if response.status != 200:
            raise ChatUpstreamError(f"http_{response.status}")
        return _parse_json(response)

    async def answer(self, payload: dict) -> object:  # pragma: no cover - not offered here
        raise NotImplementedError("use rank()")
