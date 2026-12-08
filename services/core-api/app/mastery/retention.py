"""D9 (decision 0003): delete a learner's AI mastery state when they leave a course.

    ready | paused | blocked --no student enrollment any more (maintenance)--> deleting
    deleting --POST /ai/v1/mastery/delete confirmed--> deleted (terminal; ai_state_deleted_at set)
    deleting --failure--> deleting (failure_count + 1, backoff; retried until confirmed, never given up)

A learner has left when (user, course) has no enrollment with role 'student', however it was removed. A
deactivated account that is still enrolled is not a departure: its stream stays paused (app/mastery/delivery.py).

The CE prerequisites in docs/ai-mastery-integration.md ("POST /ai/v1/mastery/delete"):
- No batch is in flight or can be dispatched once the deletion is sent: only a stream that is not 'delivering'
  is marked, and delivery claims only 'ready' streams, resumes only 'paused' ones and an operator retries only
  'blocked' or 'paused' ones. A 'delivering' stream is marked after its claim ends (it pauses, since access is
  gone). Its open batch and pending events are kept as they are: no outbox row is rewritten or renumbered.
- Retries: the deletion is idempotent on the AI side; this module retries it with the delivery backoff until a
  valid answer confirms it, and records the time ('deleted', ai_state_deleted_at).
- Re-enrolment: a 'deleted' stream is never delivered again, also if the learner enrols again (their numbering
  would continue and the AI side would report lost state). Their new attempts are kept as pending events and the
  dashboard shows the baseline, not model predictions, until the M10 replay of a new epoch rebuilds the stream.

Deletions travel like batches: maintenance publishes the stream (delivery.reserve), the mastery task calls
forget() after a compatible probe. Logs carry a random request id and counts only, never a user or course id,
pseudonym or body.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from . import delivery
from .client import MasteryUpstreamError, encode_request
from .pins import PROTOCOL, Pins
from .protocol import ProtocolViolation

log = logging.getLogger(__name__)

DELETE_RESPONSE_KEYS = frozenset(
    {"protocol", "request_id", "state_epoch", "course_ref", "learner_ref", "mock", "deleted_topics", "deleted_events"}
)
MAX_COUNT = 10**9

_MARK_DEPARTED = text("""
    WITH departed AS (
        SELECT s.user_id, s.course_id FROM mastery_streams s
        WHERE s.state IN ('ready', 'paused', 'blocked')
          AND NOT EXISTS (SELECT 1 FROM enrollments e
                          WHERE e.user_id = s.user_id AND e.course_id = s.course_id AND e.role = 'student')
        ORDER BY s.updated_at, s.user_id, s.course_id LIMIT :limit
        FOR NO KEY UPDATE OF s SKIP LOCKED
    )
    UPDATE mastery_streams s SET state = 'deleting', failure_count = 0, last_error_code = NULL,
        next_attempt_at = now(), last_dispatched_at = NULL, updated_at = now()
    FROM departed WHERE s.user_id = departed.user_id AND s.course_id = departed.course_id
    RETURNING s.batch_id
""")


def build_delete_request(user_id: uuid.UUID, course_id: uuid.UUID, pins: Pins, request_id: uuid.UUID | None = None) -> dict:
    return {
        "protocol": PROTOCOL,
        "request_id": str(request_id or uuid.uuid4()),
        "state_epoch": str(pins.state_epoch),
        "course_ref": pins.course_ref(course_id),
        "learner_ref": pins.learner_ref(user_id, course_id),
    }


def validate_delete(body: object, request: dict) -> tuple[int, int]:
    """(deleted_topics, deleted_events) of a valid answer to `request`; ProtocolViolation(code) otherwise."""
    if not isinstance(body, dict) or set(body) != DELETE_RESPONSE_KEYS:
        raise ProtocolViolation("delete_response_shape")
    if type(body["mock"]) is not bool:
        raise ProtocolViolation("mock_malformed")
    if body["mock"]:
        raise ProtocolViolation("mock_response")  # never record a mock's answer as a deletion
    for key in ("protocol", "request_id", "state_epoch", "course_ref", "learner_ref"):
        if not isinstance(body[key], str) or body[key] != request[key]:
            raise ProtocolViolation(f"{key}_mismatch")
    counts = (body["deleted_topics"], body["deleted_events"])
    if not all(type(n) is int and 0 <= n < MAX_COUNT for n in counts):
        raise ProtocolViolation("deleted_counts")
    return counts


def mark_departed(session_factory: sessionmaker[Session], limit: int) -> int:
    """Streams (not delivering) whose learner has no student enrollment in the course become 'deleting'."""
    with session_factory() as session:
        marked = session.execute(_MARK_DEPARTED, {"limit": limit}).all()
        session.commit()
    for row in marked:
        log.info("mastery_stream_departed batch_id=%s", row.batch_id)
    return len(marked)


def is_deleting(session_factory: sessionmaker[Session], user_id: uuid.UUID, course_id: uuid.UUID) -> bool:
    with session_factory() as session:
        state = session.execute(
            text("SELECT state FROM mastery_streams WHERE user_id = :u AND course_id = :c"), {"u": user_id, "c": course_id}
        ).scalar_one_or_none()
        session.rollback()
    return state == "deleting"


def forget(user_id: uuid.UUID, course_id: uuid.UUID, ctx, pins: Pins) -> str:
    """One deletion attempt of a 'deleting' stream (after a compatible probe). No transaction is open during the call."""
    params = {"u": user_id, "c": course_id}
    with ctx.session_factory() as session:
        due = session.execute(
            text(
                "SELECT 1 FROM mastery_streams WHERE user_id = :u AND course_id = :c AND state = 'deleting' "
                "AND next_attempt_at <= clock_timestamp()"
            ),
            params,
        ).first()
        session.rollback()
    if due is None:
        return "not_due"
    request = build_delete_request(user_id, course_id, pins)
    try:
        counts = validate_delete(ctx.client.delete_sync(encode_request(request)), request)
    except MasteryUpstreamError as exc:
        return _failed(ctx, params, request, f"upstream_{exc.code}")
    except ProtocolViolation as exc:
        return _failed(ctx, params, request, f"protocol_{exc.reason}")
    with ctx.session_factory() as session:
        done = session.execute(
            text(
                "UPDATE mastery_streams SET state = 'deleted', ai_state_deleted_at = now(), failure_count = 0, "
                "last_error_code = NULL, last_dispatched_at = NULL, next_attempt_at = now(), updated_at = now() "
                "WHERE user_id = :u AND course_id = :c AND state = 'deleting'"
            ),
            params,
        ).rowcount
        session.commit()
    if not done:
        return "stale"  # a concurrent attempt recorded it first; the AI side answered both (idempotent)
    log.info("mastery_ai_state_deleted request_id=%s topics=%d events=%d", request["request_id"], *counts)
    return "deleted"


def _failed(ctx, params: dict, request: dict, code: str) -> str:
    with ctx.session_factory() as session:
        failures = session.execute(
            text(
                "SELECT failure_count FROM mastery_streams WHERE user_id = :u AND course_id = :c AND state = 'deleting' "
                "FOR NO KEY UPDATE"
            ),
            params,
        ).scalar_one_or_none()
        if failures is None:
            session.rollback()
            return "stale"
        failures += 1
        session.execute(
            text(
                "UPDATE mastery_streams SET failure_count = :f, last_error_code = :code, last_dispatched_at = NULL, "
                "next_attempt_at = clock_timestamp() + :delay * interval '1 second', updated_at = now() "
                "WHERE user_id = :u AND course_id = :c"
            ),
            {**params, "f": failures, "code": delivery.safe_code(code),
             "delay": delivery.backoff_seconds(failures, ctx.settings)},
        )  # fmt: skip
        session.commit()
    log.warning("mastery_deletion_failed request_id=%s code=%s failures=%d", request["request_id"],
                delivery.safe_code(code), failures)  # fmt: skip
    return "deletion_retry"
