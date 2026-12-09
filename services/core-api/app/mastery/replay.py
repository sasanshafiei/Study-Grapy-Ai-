"""M10 reconciliation replay (decision 0005, R2 step 4 and R3): rebuild the mastery outbox for a new state epoch.

When the AI service's learner state can no longer continue CE's numbering (lost state, a new epoch or key), the
team switches to a new epoch and CE replays every graded attempt into it. This module is CE's step 4:

1. One transaction, holding revision 0007's attempt lock (no graded attempt commits meanwhile), the model row and
   every mastery stream (EXCLUSIVE: delivery and D9 wait).
2. Refuses, changing nothing, when: the actor is not an active admin; the epoch was used before (a replay, a stored
   prediction, an open batch or the last probe); a stream is 'delivering' (dispatch must be stopped first, step 1);
   or there are more events than `max_events` (bounded, like the other operator commands).
3. Records mastery_replays (generation n + 1, the epoch, the actor, a reason code and counts). From then on the
   enqueue trigger writes new attempts into that generation, and delivery reads only it (app/mastery/delivery.py).
4. Copies, in the new generation with origin 'replay', every graded attempt of every learner who still has a
   student enrollment in the attempt's course, numbered from topic_seq 1 in the original order (the attempt's own
   stats_attempts). Learners who left the course, and deleted users, are skipped: their state stays deleted (D9).
5. Clears every stream's batch of the old generation (its outbox rows are kept as they are), puts the streams of
   enrolled learners back to 'ready' (a 'deleted' stream of a learner who enrolled again included), and returns
   the model state to 'unknown' so the next capability probe, with the new pins, decides.

Delivered rows of the old epoch are never rewritten. Old-epoch predictions stay stored but hidden (their epoch is
not the pinned one) and are replaced as the new epoch's batches complete. `dry_run` runs the same checks and
counts, then rolls back. Logs and output carry counts and fixed codes only: no user, course, actor or epoch id.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

log = logging.getLogger(__name__)

REASON = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

# (user, course) pairs with graded attempts, and whether the learner still has a student enrollment there.
_LEARNERS = """
    SELECT a.user_id, a.course_id, count(*) AS events,
           EXISTS (SELECT 1 FROM enrollments e WHERE e.user_id = a.user_id AND e.course_id = a.course_id
                   AND e.role = 'student') AS enrolled
    FROM attempts a WHERE a.quiz_item_id IS NOT NULL GROUP BY a.user_id, a.course_id
"""

_EPOCH_USED = text(
    "SELECT EXISTS (SELECT 1 FROM mastery_replays WHERE epoch = :e) "
    "OR EXISTS (SELECT 1 FROM mastery_scores WHERE model_epoch = :e) "
    "OR EXISTS (SELECT 1 FROM mastery_streams WHERE batch_epoch = :e) "
    "OR EXISTS (SELECT 1 FROM mastery_model_state WHERE state_epoch = :e)"
)


@dataclass(frozen=True)
class ReplayResult:
    outcome: str  # replayed | dry_run | not_allowed | epoch_used | delivering | too_many_events
    generation: int = 0
    streams: int = 0
    events: int = 0
    skipped_streams: int = 0


def replay(
    session_factory: sessionmaker[Session], epoch: uuid.UUID, actor_id: uuid.UUID, reason: str, *,
    max_events: int, dry_run: bool = False,
) -> ReplayResult:  # fmt: skip
    if not REASON.match(reason):
        raise ValueError("reason must be a short lower-case code")
    if max_events < 1:
        raise ValueError("max_events must be at least 1")
    with session_factory() as session:
        # Lock order: revision 0007's attempt lock (topic statistics, then attempts), the model row, the streams.
        session.execute(text("LOCK TABLE topic_practice_stats, attempts IN SHARE ROW EXCLUSIVE MODE"))
        admin = session.execute(
            text("SELECT 1 FROM users WHERE id = :a AND role = 'admin' AND status = 'active' FOR SHARE"), {"a": actor_id}
        ).first()
        if admin is None:
            session.rollback()
            return ReplayResult("not_allowed")
        session.execute(text("SELECT 1 FROM mastery_model_state WHERE id = 1 FOR UPDATE"))
        session.execute(text("LOCK TABLE mastery_streams IN EXCLUSIVE MODE"))
        if session.execute(_EPOCH_USED, {"e": epoch}).scalar_one():
            session.rollback()
            return ReplayResult("epoch_used")
        if session.execute(text("SELECT EXISTS (SELECT 1 FROM mastery_streams WHERE state = 'delivering')")).scalar_one():
            session.rollback()
            return ReplayResult("delivering")
        learners = session.execute(text(_LEARNERS)).all()
        kept = [r for r in learners if r.enrolled]
        events = sum(r.events for r in kept)
        generation = session.execute(text("SELECT coalesce(max(generation), 0) + 1 FROM mastery_replays")).scalar_one()
        counts = {"generation": generation, "streams": len(kept), "events": events,
                  "skipped_streams": len(learners) - len(kept)}  # fmt: skip
        if events > max_events:
            session.rollback()
            return ReplayResult("too_many_events", **counts)
        if dry_run:
            session.rollback()
            return ReplayResult("dry_run", **counts)
        session.execute(
            text(
                "INSERT INTO mastery_replays (generation, epoch, actor_id, reason, streams, events, skipped_streams) "
                "VALUES (:generation, :e, :a, :reason, :streams, :events, :skipped_streams)"
            ),
            {**counts, "e": epoch, "a": actor_id, "reason": reason},
        )
        enrolled = (
            "EXISTS (SELECT 1 FROM enrollments e WHERE e.user_id = {t}.user_id AND e.course_id = {t}.course_id "
            "AND e.role = 'student')"
        )
        session.execute(
            text(
                "INSERT INTO mastery_streams (user_id, course_id) SELECT DISTINCT a.user_id, a.course_id FROM attempts a "
                f"WHERE a.quiz_item_id IS NOT NULL AND {enrolled.format(t='a')} ON CONFLICT DO NOTHING"
            )
        )
        copied = session.execute(
            text(
                "INSERT INTO mastery_outbox (event_id, user_id, course_id, topic_id, topic_seq, origin, generation) "
                "SELECT a.id, a.user_id, a.course_id, a.topic_id, a.stats_attempts, 'replay', :g FROM attempts a "
                f"WHERE a.quiz_item_id IS NOT NULL AND {enrolled.format(t='a')}"
            ),
            {"g": generation},
        ).rowcount
        if copied != events:  # impossible under the attempt lock; refuse rather than leave a partial generation
            session.rollback()
            raise RuntimeError("mastery replay copied another number of events than it counted; nothing was changed")
        session.execute(
            text(
                "UPDATE mastery_streams SET batch_id = NULL, batch_epoch = NULL, batch_size = NULL, "
                "batch_created_at = NULL, batch_claims = 0, updated_at = now() WHERE batch_id IS NOT NULL"
            )
        )
        session.execute(
            text(
                "UPDATE mastery_streams s SET state = 'ready', failure_count = 0, last_error_code = NULL, "
                "next_attempt_at = now(), last_dispatched_at = NULL, ai_state_deleted_at = NULL, updated_at = now() "
                f"WHERE {enrolled.format(t='s')}"
            )
        )
        session.execute(
            text(
                "UPDATE mastery_model_state SET status = 'unknown', reason = NULL, protocol = NULL, service = NULL, "
                "model_name = NULL, model_version = NULL, state_epoch = NULL, pseudonym_key_id = NULL, "
                "probe_started_at = clock_timestamp(), probed_at = NULL, updated_at = now() WHERE id = 1"
            )
        )
        session.commit()
    log.warning(
        "mastery_replay generation=%d streams=%d events=%d skipped_streams=%d reason=%s",
        generation, counts["streams"], events, counts["skipped_streams"], reason,
    )  # fmt: skip
    return ReplayResult("replayed", **counts)
