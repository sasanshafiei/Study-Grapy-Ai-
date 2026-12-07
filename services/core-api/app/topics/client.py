"""HTTP client for the PROPOSED studygraph.topics/1, on the shared transport of app/chat/client.py.

Same rules as the chat, quiz, exam and recommendation clients: a new AsyncClient per call, trust_env=False, no
redirects, identity encoding only, exactly one Content-Length that the raw body must match, a running byte limit,
strict JSON and no retry inside a call (a failed extraction is tried again by a later dispatch tick). The bearer
token is only placed in the Authorization header; responses are never logged. Each extraction POST is recorded once
in llm_usage (feature 'topics') while a usage recorder is attached.

The capability probe accepts only the pinned, non-mock extractor (app/topics/protocol.py: MODEL_NAME/VERSION).
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ..chat.client import AiChatClient, CapabilityCache, ChatUpstreamError, _parse_json
from ..config import Settings
from . import protocol

log = logging.getLogger(__name__)

USER_AGENT = "studygraph-core-api/topics-client"
CAPABILITIES_CACHE_SECONDS = 30.0
PROBE_MAX_RESPONSE_BYTES = 16 * 1024
EXTRACT_MAX_RESPONSE_BYTES = 256 * 1024
PROBE_DEADLINE_SECONDS = 5.0

TopicsUpstreamError = ChatUpstreamError


@dataclass(frozen=True)
class Reply:
    status: int
    body: object  # parsed JSON (None when the body was not JSON)


class AiTopicsClient(AiChatClient):
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(settings, transport=transport, clock=clock)
        self.cache = CapabilityCache(CAPABILITIES_CACHE_SECONDS, clock=clock)

    def __repr__(self) -> str:
        return f"AiTopicsClient(url={self._url}, token={'set' if self._token else 'unset'})"

    def _headers(self, *, json_body: bool) -> dict[str, str]:
        headers = super()._headers(json_body=json_body)
        headers["User-Agent"] = USER_AGENT
        headers["X-StudyGraph-Protocol"] = protocol.PROTOCOL
        return headers

    def _new_client(self) -> httpx.AsyncClient:
        deadline = self._settings.topic_extraction_deadline_seconds
        connect = min(3.0, deadline)
        timeout = httpx.Timeout(connect=connect, read=deadline, write=deadline, pool=connect)
        return httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            timeout=timeout,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
            http2=False,
        )

    async def capabilities(self) -> protocol.Capabilities:  # type: ignore[override]
        key = (*self._cache_key, f"{protocol.MODEL_NAME}/{protocol.MODEL_VERSION}")
        cached = self.cache.get(key)  # type: ignore[arg-type]
        if cached is not None:
            return cached  # type: ignore[return-value]
        deadline = min(PROBE_DEADLINE_SECONDS, self._settings.topic_extraction_deadline_seconds)
        try:
            response = await self._exchange(
                "GET", protocol.CAPABILITIES_PATH, None, deadline=deadline, max_bytes=PROBE_MAX_RESPONSE_BYTES
            )
            body = _parse_json(response) if response.status == 200 else None
            result = protocol.validate_capabilities(response.status, body)
        except ChatUpstreamError as exc:
            result = protocol.Capabilities(False, f"probe_{exc.code}"[:40])
        self.cache.put(key, result)  # type: ignore[arg-type]
        if not result.ready:
            log.warning("topics_ai_not_ready reason=%s url=%s", result.reason, self._url)
        return result

    async def extract(self, payload: dict, course_id: uuid.UUID) -> Reply:
        """POST one extraction request once. Any HTTP status is returned with its parsed JSON body (or None);
        ChatUpstreamError only for transport failures (code safe to log)."""
        body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        response = await self._exchange(
            "POST", protocol.EXTRACT_PATH, body,
            deadline=self._settings.topic_extraction_deadline_seconds, max_bytes=EXTRACT_MAX_RESPONSE_BYTES,
            usage_course=course_id,
        )  # fmt: skip
        try:
            parsed = _parse_json(response)
        except ChatUpstreamError:
            if response.status == 200:
                raise
            parsed = None
        return Reply(response.status, parsed)

    async def answer(self, payload: dict) -> object:  # pragma: no cover - not offered here
        raise NotImplementedError("use extract()")
