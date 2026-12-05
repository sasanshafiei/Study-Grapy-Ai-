"""Persistent chat history and answer feedback (revision 0014; docs/chat-history.md).

What is stored. After an answer has been verified (app/chat/verify.py), the student's question and the
verified answer are written together, in one transaction, to the caller's chat session: text, scope, the
public citations exactly as delivered, grounded, used_web and topic ids. A failed or rejected exchange
stores nothing, so nothing unverified is ever kept or replayed.

Which session. A request may name one of the caller's own sessions in this course (`session_id`).
Without one, the question continues the caller's most recent session in the course if it was active within
CHAT_HISTORY_TTL_SECONDS, else a new session is started. Clients that send only {question, scope} therefore
keep today's behaviour: a follow-up within the window is part of the same conversation.

History for retrieval (PROPOSED chat/1 `history`, docs/ai1-contract-proposals.md item 2). While
CHAT_HISTORY_EXCHANGES > 0, the last few stored exchanges of that session (each turn cut to
MAX_TURN_CHARS) are sent with the question. With 0 (the default) the published request is unchanged;
messages are still stored.

Isolation. Every read and write runs in a short transaction that first re-checks course read access from
the database (app/services/course_access.py) and then selects sessions by (session id, user id, course id):
nobody reads, continues or rates another user's conversation, and a user who lost access to a course
cannot read or continue its conversations. A session or message of someone else is 404, like a missing one.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ..auth import CurrentUser
from ..errors import ApiError
from ..quiz.access import short_tx
from ..services.course_access import course_not_found, load_course_access

MAX_TURN_CHARS = 2000  # the history proposal's maxLength per turn
MAX_EXCHANGES = 3  # the proposal's maxItems is 6 turns
TITLE_CHARS = 80
FEEDBACK = {"up": 1, "down": -1, None: None}
FEEDBACK_NAMES = {1: "up", -1: "down", None: None}
_ASSISTANT_LAST = "CASE WHEN role = 'user' THEN 0 ELSE 1 END"


def session_not_found() -> ApiError:
    return ApiError(404, "chat_session_not_found", "Conversation not found.")


def message_not_found() -> ApiError:
    return ApiError(404, "chat_message_not_found", "Message not found.")


def timestamp(value: datetime) -> str:
    """The done frame's format (UTC, whole seconds); timestamptz values arrive timezone-aware."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class StoredAnswer:
    session_id: uuid.UUID
    message_id: uuid.UUID
    created_at: datetime


def _require_read(session: Session, user: CurrentUser, course_id: uuid.UUID, *, lock: bool = False) -> None:
    if not load_course_access(session, user, course_id, lock=lock).can_read:
        raise course_not_found()


def _session_for(
    session: Session, user: CurrentUser, course_id: uuid.UUID, session_id: uuid.UUID | None, ttl_seconds: float,
    *, lock: bool = False,
) -> uuid.UUID | None:  # fmt: skip
    """The named session (404 if it is not the caller's in this course), or the recent one, or None."""
    lock_clause = " FOR UPDATE" if lock else ""
    if session_id is not None:
        found = session.execute(
            text(f"SELECT id FROM chat_sessions WHERE id = :s AND user_id = :u AND course_id = :c{lock_clause}"),
            {"s": session_id, "u": user.id, "c": course_id},
        ).scalar_one_or_none()
        if found is None:
            raise session_not_found()
        return found
    return session.execute(
        text(
            "SELECT id FROM chat_sessions WHERE user_id = :u AND course_id = :c "
            "AND updated_at > now() - :ttl * interval '1 second' "
            f"ORDER BY updated_at DESC, id DESC LIMIT 1{lock_clause}"
        ),
        {"u": user.id, "c": course_id, "ttl": ttl_seconds},
    ).scalar_one_or_none()


def check_session(factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Before the stream opens: the named session exists and is the caller's (404 otherwise)."""
    with short_tx(factory, read_only=True) as session:
        _require_read(session, user, course_id)
        _session_for(session, user, course_id, session_id, 0)


def recent_turns(
    factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, session_id: uuid.UUID | None,
    exchanges: int, ttl_seconds: float,
) -> list[dict]:  # fmt: skip
    """The last `exchanges` stored exchanges of the session this question continues, oldest first."""
    exchanges = max(0, min(exchanges, MAX_EXCHANGES))
    with short_tx(factory, read_only=True) as session:
        _require_read(session, user, course_id)
        current = _session_for(session, user, course_id, session_id, ttl_seconds)
        if current is None or exchanges == 0:
            return []
        rows = session.execute(
            text(
                "SELECT role, text FROM chat_messages WHERE session_id = :s "
                f"ORDER BY created_at DESC, {_ASSISTANT_LAST} DESC, id DESC LIMIT :n"
            ),
            {"s": current, "n": exchanges * 2},
        ).all()
    turns = [{"role": row.role, "text": row.text[:MAX_TURN_CHARS]} for row in reversed(rows)]
    while turns and turns[0]["role"] != "user":  # always whole exchanges, question first
        turns.pop(0)
    return turns


def store_exchange(
    factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, session_id: uuid.UUID | None,
    ttl_seconds: float, scope: str, question: str, verified,
) -> StoredAnswer:  # fmt: skip
    """Write the question and its verified answer in one transaction (access re-checked, rows locked)."""
    with short_tx(factory) as session:
        _require_read(session, user, course_id, lock=True)
        current = _session_for(session, user, course_id, session_id, ttl_seconds, lock=True)
        if current is None:
            current = session.execute(
                text("INSERT INTO chat_sessions (user_id, course_id) VALUES (:u, :c) RETURNING id"),
                {"u": user.id, "c": course_id},
            ).scalar_one()
        session.execute(
            text("INSERT INTO chat_messages (session_id, role, text, scope) VALUES (:s, 'user', :t, :scope)"),
            {"s": current, "t": question, "scope": scope},
        )
        answer = session.execute(
            text(
                "INSERT INTO chat_messages (session_id, role, text, scope, citations, grounded, used_web, topic_ids) "
                "VALUES (:s, 'assistant', :t, :scope, CAST(:citations AS jsonb), :grounded, false, "
                "CAST(:topics AS jsonb)) RETURNING id, created_at"
            ),
            {"s": current, "t": verified.text, "scope": scope, "grounded": bool(verified.grounded),
             "citations": json.dumps(list(verified.citations), separators=(",", ":")),
             "topics": json.dumps([str(t) for t in verified.topic_ids])},  # fmt: skip
        ).one()
        session.execute(text("UPDATE chat_sessions SET updated_at = now() WHERE id = :s"), {"s": current})
        session.commit()
    return StoredAnswer(current, answer.id, answer.created_at)


def list_sessions(factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, limit: int) -> dict:
    with short_tx(factory, read_only=True) as session:
        _require_read(session, user, course_id)
        rows = session.execute(
            text(
                "SELECT s.id, s.created_at, s.updated_at, "
                "(SELECT count(*) FROM chat_messages m WHERE m.session_id = s.id) AS message_count, "
                "(SELECT left(m.text, :title) FROM chat_messages m WHERE m.session_id = s.id AND m.role = 'user' "
                " ORDER BY m.created_at, m.id LIMIT 1) AS title "
                "FROM chat_sessions s WHERE s.user_id = :u AND s.course_id = :c "
                "ORDER BY s.updated_at DESC, s.id DESC LIMIT :limit"
            ),
            {"u": user.id, "c": course_id, "limit": limit, "title": TITLE_CHARS},
        ).all()
    return {"items": [{"id": str(r.id), "title": r.title or "", "message_count": int(r.message_count),
                       "created_at": timestamp(r.created_at), "updated_at": timestamp(r.updated_at)}
                      for r in rows]}  # fmt: skip


def message_view(row) -> dict:
    return {
        "id": str(row.id),
        "role": row.role,
        "text": row.text,
        "citations": row.citations,
        "grounded": row.grounded,
        "used_web": row.used_web,
        "scope": row.scope,
        "topic_ids": row.topic_ids,
        "created_at": timestamp(row.created_at),
        "feedback": FEEDBACK_NAMES[row.feedback],
    }


def list_messages(
    factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, session_id: uuid.UUID, limit: int
) -> dict:
    """The newest `limit` messages of one of the caller's sessions, oldest first."""
    with short_tx(factory, read_only=True) as session:
        _require_read(session, user, course_id)
        _session_for(session, user, course_id, session_id, 0)
        rows = session.execute(
            text(
                "SELECT id, role, text, scope, citations, grounded, used_web, topic_ids, feedback, created_at "
                "FROM chat_messages WHERE session_id = :s "
                f"ORDER BY created_at DESC, {_ASSISTANT_LAST} DESC, id DESC LIMIT :limit"
            ),
            {"s": session_id, "limit": limit},
        ).all()
    return {"session_id": str(session_id), "items": [message_view(r) for r in reversed(rows)]}


def set_feedback(
    factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, message_id: uuid.UUID, rating: str | None
) -> dict:
    """Thumbs up or down (or null to clear) on one of the caller's own answers in this course."""
    with short_tx(factory) as session:
        _require_read(session, user, course_id, lock=True)
        row = session.execute(
            text(
                "UPDATE chat_messages m SET feedback = :f, "
                "feedback_at = CASE WHEN CAST(:f AS smallint) IS NULL THEN NULL ELSE now() END "
                "FROM chat_sessions s WHERE m.id = :m AND m.role = 'assistant' AND s.id = m.session_id "
                "AND s.user_id = :u AND s.course_id = :c RETURNING m.id, m.feedback"
            ),
            {"f": FEEDBACK[rating], "m": message_id, "u": user.id, "c": course_id},
        ).one_or_none()
        if row is None:
            raise message_not_found()
        session.commit()
    return {"message_id": str(row.id), "feedback": FEEDBACK_NAMES[row.feedback]}
