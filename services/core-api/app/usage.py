"""LLM usage per generative AI call (revision 0015, llm_usage; docs/llm-usage.md).

core-api measures every chat, quiz, exam, recommendation and topic extraction (revision 0016) call it makes to the
AI service (the shared client in app/chat/client.py): feature, course, outcome, HTTP status and the latency it observed. Model,
prompt version, token counts and the service's own latency are added only from the PROPOSED usage/1 response
headers (docs/ai-provider-handoff.md "Proposed usage metadata"), and only while
LLM_USAGE_ACCEPT_PROPOSED_HEADERS is on: the client then asks for them with the request header
X-StudyGraph-Usage-Profile: studygraph.usage/1. A header set that is incomplete, repeated or malformed, or that
has `unknown` in any field, is ignored as a whole (the call is still recorded, without those values). The values
are stored for failed calls too (an error status with the headers), because a provider that failed after its LLM
calls has still used tokens.

Recording never changes the call's result: a failed insert is logged (class + SQLSTATE) and dropped. No user,
question, answer, prompt or credential is stored. Capability probes are not recorded.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from .quiz.diagnostics import describe

log = logging.getLogger(__name__)

# POST paths of the generative endpoints (the clients' own constants; tests/test_admin_sites_usage.py compares them).
FEATURES = {
    "/ai/v1/chat/answer": "chat",
    "/ai/v1/quiz/generate": "quiz",
    "/ai/v1/exam/generate": "exam",
    "/ai/v1/recommendations/rank": "recommendations",
    "/ai/v1/topics/extract": "topics",  # revision 0016, PROPOSED studygraph.topics/1 (app/topics/client.py)
}
PROFILE = "studygraph.usage/1"
HEADERS = ("x-studygraph-usage-profile", "x-studygraph-model", "x-studygraph-prompt-version",
           "x-studygraph-latency-ms", "x-studygraph-input-tokens", "x-studygraph-output-tokens")  # fmt: skip
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,99}")  # the proposal's model/prompt alphabet
_COUNT = re.compile(r"0|[1-9][0-9]{0,8}")  # 0 .. 999,999,999
UNKNOWN = "unknown"  # usage/1: a field the provider could not measure; the whole set then counts as not reported
_INSERT = text(
    "INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms, model, prompt_version, "
    "input_tokens, output_tokens, reported_latency_ms) "
    "VALUES (:feature, :course, :outcome, :status, :latency, :model, :prompt, :tokens_in, :tokens_out, :reported)"
)


@dataclass(frozen=True)
class Reported:
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


def reported_usage(headers) -> Reported | None:
    """The usage/1 values of a response (httpx.Headers), or None unless all are present once and well formed."""
    values = []
    for name in HEADERS:
        found = headers.get_list(name)
        if len(found) != 1:
            return None
        values.append(found[0])
    if UNKNOWN in values:
        return None
    profile, model, prompt, latency, tokens_in, tokens_out = values
    if profile != PROFILE or not _LABEL.fullmatch(model) or not _LABEL.fullmatch(prompt):
        return None
    if not all(_COUNT.fullmatch(v) for v in (latency, tokens_in, tokens_out)):
        return None
    return Reported(model, prompt, int(tokens_in), int(tokens_out), int(latency))


@dataclass(frozen=True)
class Call:
    feature: str
    course_id: uuid.UUID
    outcome: str  # ok | error | timeout
    http_status: int | None
    latency_ms: int
    reported: Reported | None = None  # usage/1 values, on success or failure, when the response carried them


def course_id_of(value: object) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


class UsageRecorder:
    """Writes one llm_usage row per call in its own short transaction (call from a worker thread)."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def __call__(self, call: Call) -> None:
        reported = call.reported
        try:
            with self._factory() as session:
                session.execute(text("SET LOCAL statement_timeout = '2s'"))
                session.execute(_INSERT, {
                    "feature": call.feature, "course": call.course_id, "outcome": call.outcome,
                    "status": call.http_status, "latency": max(0, min(call.latency_ms, 86_400_000)),
                    "model": reported and reported.model, "prompt": reported and reported.prompt_version,
                    "tokens_in": reported and reported.input_tokens, "tokens_out": reported and reported.output_tokens,
                    "reported": reported and reported.latency_ms,
                })  # fmt: skip
                session.commit()
        except Exception as exc:  # noqa: BLE001 - usage is best effort; the call's own result stands
            log.warning("llm_usage_not_recorded feature=%s %s", call.feature, describe(exc))
