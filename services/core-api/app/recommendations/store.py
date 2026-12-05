"""Stored recommendations (revision 0014; docs/dashboard-api.md "Stored recommendations").

What is stored. Every recommendation the dashboard actually serves to a student (rule_based/1 or
model_ranked/1, after the final authorization of the request) is written to `recommendations` with its
public id, basis, type, topic, the authorized target and reason exactly as rendered, and its position.

No duplicates. A recommendation's public id is derived from its type, topic, target and evidence
(app/dashboard/recommendations.py `_rec_id`), and (student, course, id) is unique: repeated dashboard reads
with the same evidence write nothing new (INSERT ... ON CONFLICT DO NOTHING). New evidence (a new graded
attempt) gives a new id and so a new row.

Status. A stored row is `issued`; the student's own study events move it forward (app/dashboard/study_events.py):
recommendation_shown -> shown, recommendation_opened -> clicked, recommendation_dismissed -> dismissed. Status
never moves back (clicked and dismissed rank above shown); the first time of each step is kept. An event for an
id that was never served to that student in that course changes nothing.

Failure here never fails the dashboard: the response is already authorized and complete, so an error is
logged (class and SQLSTATE only) and the dashboard is served without being stored.
"""

from __future__ import annotations

import json
import logging
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ..auth import CurrentUser
from ..dashboard.access import dashboard_not_allowed, require_student
from ..quiz.access import short_tx
from ..quiz.diagnostics import describe

log = logging.getLogger(__name__)

EVENT_STATUS = {
    "recommendation_shown": "shown",
    "recommendation_opened": "clicked",
    "recommendation_dismissed": "dismissed",
}

_INSERT = text(
    "INSERT INTO recommendations (user_id, course_id, recommendation_key, basis, type, topic_id, target, reason, "
    "position) VALUES (:u, :c, :key, :basis, :type, :topic, CAST(:target AS jsonb), CAST(:reason AS jsonb), :position) "
    "ON CONFLICT (user_id, course_id, recommendation_key) DO NOTHING"
)

# Forward only: issued (0) < shown (1) < clicked = dismissed (2). Each step keeps its first time.
_ADVANCE = text(
    "UPDATE recommendations SET "
    "shown_at = CASE WHEN :status = 'shown' THEN coalesce(shown_at, :now) ELSE shown_at END, "
    "clicked_at = CASE WHEN :status = 'clicked' THEN coalesce(clicked_at, :now) ELSE clicked_at END, "
    "dismissed_at = CASE WHEN :status = 'dismissed' THEN coalesce(dismissed_at, :now) ELSE dismissed_at END, "
    "status = CASE WHEN (CASE status WHEN 'issued' THEN 0 WHEN 'shown' THEN 1 ELSE 2 END) "
    "< (CASE CAST(:status AS text) WHEN 'shown' THEN 1 ELSE 2 END) THEN :status ELSE status END "
    "WHERE user_id = :u AND course_id = :c AND recommendation_key = :key AND type = :type"
)


def _rows(user_id: uuid.UUID, course_id: uuid.UUID, items: list[dict]) -> list[dict]:
    return [
        {"u": user_id, "c": course_id, "key": item["id"], "basis": item["basis"], "type": item["type"],
         "topic": item["topic_id"], "position": position,
         "target": json.dumps(item["target"], sort_keys=True, separators=(",", ":")),
         "reason": json.dumps(item["reason"], sort_keys=True, separators=(",", ":"))}
        for position, item in enumerate(items, start=1)
    ]  # fmt: skip


def store_served(factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, recommendations: dict) -> int:
    """Store the served items once per id; returns how many were new. Never raises."""
    items = list(recommendations.get("items") or [])
    if not items:
        return 0
    try:
        with short_tx(factory) as session:
            require_student(session, user, course_id, dashboard_not_allowed, lock=True)
            added = 0
            for row in _rows(user.id, course_id, items):
                added += session.execute(_INSERT, row).rowcount
            session.commit()
        return added
    except Exception as exc:  # noqa: BLE001 - the dashboard is already authorized and complete
        log.warning("recommendations_not_stored %s", describe(exc))
        return 0


def advance(session: Session, user_id: uuid.UUID, course_id: uuid.UUID, event, now) -> None:
    """Apply one accepted recommendation study event to the student's stored row (caller's transaction)."""
    status = EVENT_STATUS.get(event.kind)
    if status is None or event.recommendation_id is None:
        return
    session.execute(
        _ADVANCE,
        {"status": status, "now": now, "u": user_id, "c": course_id, "key": event.recommendation_id,
         "type": event.recommendation_type},
    )  # fmt: skip
