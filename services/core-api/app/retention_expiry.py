"""R5 retention expiry (decision 0005): chat history, stored recommendations and LLM usage rows past their period.

Run by the analytics maintenance tick (app/worker.py), next to study-event retention (app/dashboard/study_events.py),
harvest history and quiz quota cleanup, which already had their periods. Each call deletes at most one bounded batch
per table, the same shape as those jobs: the victims are selected once (MATERIALIZED CTE, `id` as tie-breaker) and
rows another worker has locked are skipped, so concurrent ticks never wait on each other or delete more than a batch.

- Chat history: a conversation whose last activity (`chat_sessions.updated_at`) is older than
  CHAT_HISTORY_RETENTION_DAYS is deleted with its messages (ON DELETE CASCADE).
- Stored recommendations: rows issued more than RECOMMENDATION_RETENTION_DAYS ago. The dashboard stores a
  recommendation again, as a new row, if it serves it again.
- LLM usage: rows older than LLM_USAGE_RETENTION_DAYS. 0 (the default) keeps them: the period starts only once the
  semester's cost split is done, so the team sets it then.

`mastery_scores` needs no job: it holds one row per learner and topic (the latest prediction), replaced in place.
Nothing here is logged per row: the tick logs counts only.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings

_BATCH = """
    WITH victims AS MATERIALIZED (
        SELECT id FROM {table} WHERE {column} < now() - :days * interval '1 day'
        ORDER BY {column}, id LIMIT :limit FOR UPDATE SKIP LOCKED
    )
    DELETE FROM {table} AS t USING victims WHERE t.id = victims.id
"""
# (table, timestamp column) per job; fixed identifiers only, never input.
_JOBS = {
    "chat_sessions": ("chat_sessions", "updated_at"),
    "recommendations": ("recommendations", "issued_at"),
    "llm_usage": ("llm_usage", "created_at"),
}


@dataclass(frozen=True)
class ExpiryResult:
    chat_sessions: int = 0
    recommendations: int = 0
    llm_usage: int = 0


def _periods(settings: Settings) -> dict[str, int]:
    return {
        "chat_sessions": settings.chat_history_retention_days,
        "recommendations": settings.recommendation_retention_days,
        "llm_usage": settings.llm_usage_retention_days,
    }


def expire(session_factory: sessionmaker[Session], settings: Settings) -> ExpiryResult:
    """Delete one bounded batch of expired rows per table, each in its own transaction. A period of 0 keeps all."""
    removed: dict[str, int] = {}
    for name, days in _periods(settings).items():
        if days <= 0:
            removed[name] = 0
            continue
        table, column = _JOBS[name]
        with session_factory() as session:
            removed[name] = session.execute(
                text(_BATCH.format(table=table, column=column)),
                {"days": days, "limit": settings.retention_cleanup_batch},
            ).rowcount
            session.commit()
    return ExpiryResult(**removed)
