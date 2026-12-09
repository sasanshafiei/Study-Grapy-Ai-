"""Public queries: deterministic derivation from course topics, explicit approval, exact-text binding.

What may leave the system. A provider request carries exactly one approved
query text and fixed protocol parameters. Nothing else from StudyGraph is
ever sent: no document passages, no student questions, no course, document,
user or topic identifiers, no names, e-mail addresses or join codes.

Where the guarantee comes from (in this order):
1. Two candidate sources only: the text derived from a course topic name
   (`topics.name`), and, since revision 0016, the 3..5 query candidates the
   topic extractor proposed for that topic (`topic_query_candidates`,
   app/topics/extraction.py: built by AI-2 from the course's class material,
   screened on both sides). Chat questions and answers and student data are
   never inputs.
2. An explicit operator approval of the exact query text, per course and
   topic (`harvest_queries`, at most MAX_APPROVED_PER_TOPIC per topic).
   Harvesting sends only approved texts, and only while the text is *still*
   a candidate of the topic: the text derived from its name now, or a stored
   candidate recorded for its current name. A renamed topic silently stops
   being searched until a new text is approved. Approval is never automatic
   and never carried over.
3. Screens (defence in depth, NOT the guarantee): refused are texts that
   contain an e-mail-like token, a URL, a long digit run, the course code,
   join code or id, or the display name of a course member, and texts outside
   the length and word limits. Pattern checks cannot recognize all personal
   information; that is why (2) exists.

The AI topic extractor (PROPOSED `studygraph.topics/1` at
POST /ai/v1/topics/extract, app/topics/extraction.py) only *proposes*
candidates for (2); its output is never approved automatically, and mock
output is refused.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

MAX_QUERY_CHARS = 120
MIN_QUERY_CHARS = 2
MAX_QUERY_WORDS = 8
MAX_APPROVED_PER_TOPIC = 5  # harvest_queries.slot 1..5 (revision 0016)

_URL = re.compile(r"(?i)\b(?:https?://|www\.)|\b[a-z0-9-]+\.(?:com|org|net|edu|io|de|tr|uk)\b")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
_DIGITS = re.compile(r"\d{5,}")
_UUID = re.compile(r"(?i)[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")
_SPACES = re.compile(r"\s+")


class QueryRefused(ValueError):
    """The text cannot be approved (reason in the message, safe to show an operator)."""


def derive_query(topic_name: str) -> str:
    """The query text for a topic name: NFC, control characters removed, whitespace collapsed, trimmed."""
    value = unicodedata.normalize("NFC", topic_name or "")
    value = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in value)
    return _SPACES.sub(" ", value).strip()[:MAX_QUERY_CHARS].strip()


@dataclass(frozen=True)
class CourseContext:
    """What a query must never contain about the course (screen inputs, never sent anywhere)."""

    course_id: uuid.UUID
    course_code: str
    join_code: str
    member_names: tuple[str, ...]


def course_context(session: Session, course_id: uuid.UUID) -> CourseContext:
    course = session.execute(
        text("SELECT code, join_code FROM courses WHERE id = :c"), {"c": course_id}
    ).one_or_none()
    if course is None:
        raise QueryRefused("no such course")
    names = session.execute(
        text(
            "SELECT u.display_name FROM users u WHERE u.id = (SELECT owner_id FROM courses WHERE id = :c) "
            "UNION SELECT u.display_name FROM enrollments e JOIN users u ON u.id = e.user_id WHERE e.course_id = :c"
        ),
        {"c": course_id},
    ).scalars()
    return CourseContext(course_id, course.code or "", course.join_code or "", tuple(n for n in names if n))


def screen(query: str, context: CourseContext) -> None:
    """Defence-in-depth checks; QueryRefused with a reason. Passing them is not a privacy guarantee."""
    if not MIN_QUERY_CHARS <= len(query) <= MAX_QUERY_CHARS or query != query.strip():
        raise QueryRefused(f"the query must be {MIN_QUERY_CHARS}..{MAX_QUERY_CHARS} characters, trimmed")
    if len(query.split()) > MAX_QUERY_WORDS:
        raise QueryRefused(f"the query has more than {MAX_QUERY_WORDS} words")
    if any(unicodedata.category(ch).startswith("C") for ch in query):
        raise QueryRefused("the query contains control characters")
    if _EMAIL.search(query) or _URL.search(query):
        raise QueryRefused("the query contains an e-mail address or URL")
    if _DIGITS.search(query) or _UUID.search(query):
        raise QueryRefused("the query contains an identifier-like number")
    folded = query.casefold()
    identifiers = [context.course_code, context.join_code, str(context.course_id)]
    if any(value and len(value.strip()) >= 2 and value.strip().casefold() in folded for value in identifiers):
        raise QueryRefused("the query contains a course identifier")
    for name in context.member_names:
        for part in (p for p in re.split(r"\s+", name.casefold()) if len(p) >= 3):
            if re.search(rf"(?<!\w){re.escape(part)}(?!\w)", folded):
                raise QueryRefused("the query contains a course member's name")


@dataclass(frozen=True)
class ProposedQuery:
    topic_id: uuid.UUID
    topic_name: str
    query_text: str
    refused: str | None  # screen result; None = may be approved
    source: str = "topic_name"  # or "extracted" (a stored topic_query_candidates row, revision 0016)


# The stored candidates of a topic that are still bound to its current name (revision 0016).
_CANDIDATES = (
    "SELECT k.topic_id, k.query_text FROM topic_query_candidates k JOIN topics t ON t.id = k.topic_id "
    "WHERE k.course_id = :c AND t.course_id = :c AND k.topic_name = t.name {topic} ORDER BY k.topic_id, k.position"
)


def _candidates(session: Session, course_id: uuid.UUID, topic_id: uuid.UUID | None = None) -> dict[uuid.UUID, list[str]]:
    sql = text(_CANDIDATES.format(topic="AND k.topic_id = :t" if topic_id else ""))
    params = {"c": course_id, "t": topic_id} if topic_id else {"c": course_id}
    result: dict[uuid.UUID, list[str]] = {}
    for row in session.execute(sql, params):
        result.setdefault(row.topic_id, []).append(row.query_text)
    return result


def propose(session: Session, course_id: uuid.UUID) -> list[ProposedQuery]:
    """Candidates for every topic of the course (read only): the derived text, then the extractor's proposals."""
    context = course_context(session, course_id)
    rows = session.execute(
        text("SELECT id, name FROM topics WHERE course_id = :c ORDER BY name, id"), {"c": course_id}
    ).all()
    extracted = _candidates(session, course_id)
    proposals = []
    for row in rows:
        derived = derive_query(row.name)
        texts = [(derived, "topic_name")] + [(q, "extracted") for q in extracted.get(row.id, []) if q != derived]
        for query, source in texts:
            try:
                screen(query, context)
                reason = None
            except QueryRefused as exc:
                reason = str(exc)
            proposals.append(ProposedQuery(row.id, row.name, query, reason, source))
    return proposals


def approve(
    session: Session, course_id: uuid.UUID, topic_id: uuid.UUID, exact_text: str, max_queries: int
) -> uuid.UUID:
    """Approve exactly `exact_text` for a topic: the derivation of the topic name now, or one of the topic's
    stored candidates (revision 0016). At most MAX_APPROVED_PER_TOPIC approved queries per topic.

    Approved queries of the topic that are no longer candidates (the topic was renamed) are revoked in the same
    transaction (a new text needs a new approval; the old approval never covers it). The caller commits.
    """
    settings = session.execute(
        text("SELECT course_id FROM harvest_course_settings WHERE course_id = :c FOR NO KEY UPDATE"), {"c": course_id}
    ).one_or_none()
    if settings is None:
        raise QueryRefused("the course has no harvesting settings; run course-opt-in first")
    topic = session.execute(
        text("SELECT name FROM topics WHERE id = :t AND course_id = :c"), {"t": topic_id, "c": course_id}
    ).one_or_none()
    if topic is None:
        raise QueryRefused("no such topic in this course")
    allowed = {derive_query(topic.name), *_candidates(session, course_id, topic_id).get(topic_id, [])}
    if exact_text not in allowed:
        raise QueryRefused(
            "the text differs from the query derived from the topic name and from the topic's proposed candidates; "
            "approve a listed text exactly"
        )
    screen(exact_text, course_context(session, course_id))
    approved = session.execute(
        text("SELECT id, query_text, slot FROM harvest_queries WHERE course_id = :c AND topic_id = :t "
             "AND status = 'approved' ORDER BY slot"),
        {"c": course_id, "t": topic_id},
    ).all()  # fmt: skip
    for row in approved:
        if row.query_text == exact_text:
            return row.id
    stale = [row.id for row in approved if row.query_text not in allowed]
    current = [row for row in approved if row.query_text in allowed]
    if any(row.query_text.lower() == exact_text.lower() for row in current):
        raise QueryRefused("the topic already has an approved query that differs from this text only in case")
    if len(current) >= MAX_APPROVED_PER_TOPIC:
        raise QueryRefused(f"the topic already has {len(current)} approved queries (limit {MAX_APPROVED_PER_TOPIC}); "
                           "revoke one first")  # fmt: skip
    if stale:
        session.execute(
            text("UPDATE harvest_queries SET status = 'revoked', revoked_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": [str(i) for i in stale]},
        )
    active = session.execute(
        text("SELECT count(*) FROM harvest_queries WHERE course_id = :c AND status = 'approved'"), {"c": course_id}
    ).scalar_one()
    if active >= max_queries:
        raise QueryRefused(f"the course already has {active} approved queries (limit {max_queries})")
    slot = min(set(range(1, MAX_APPROVED_PER_TOPIC + 1)) - {row.slot for row in current})
    try:
        with session.begin_nested():
            return session.execute(
                text(
                    "INSERT INTO harvest_queries (course_id, topic_id, query_text, slot) "
                    "VALUES (:c, :t, :q, :slot) RETURNING id"
                ),
                {"c": course_id, "t": topic_id, "q": exact_text, "slot": slot},
            ).scalar_one()
    except IntegrityError:
        raise QueryRefused("a concurrent approval of this topic won; check the approved queries") from None


def revoke(session: Session, query_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            text(
                "UPDATE harvest_queries SET status = 'revoked', revoked_at = now() "
                "WHERE id = :id AND status = 'approved'"
            ),
            {"id": query_id},
        ).rowcount
    )


@dataclass(frozen=True)
class UsableQuery:
    id: uuid.UUID
    text: str
    topic_name: str = ""
    # An approved extractor candidate that is not the topic's own name ("enzyme carbon dioxide" for "Enzyme"): its
    # top hit is often the other concept's article, so the executor also needs the topic name in the page.
    co_term: bool = False


# Revision 0016: the approved text is also usable while it is a stored candidate recorded for the topic's current name.
_PROPOSED = (
    "EXISTS (SELECT 1 FROM topic_query_candidates k WHERE k.topic_id = q.topic_id AND k.course_id = :c "
    "AND k.query_text = q.query_text AND k.topic_name = t.name) AS proposed"
)


def usable_queries(session: Session, course_id: uuid.UUID, limit: int) -> list[UsableQuery]:
    """Approved queries that are still a candidate of their topic (deterministic order)."""
    rows = session.execute(
        text(
            f"SELECT q.id, q.query_text, t.name, {_PROPOSED} FROM harvest_queries q JOIN topics t ON t.id = q.topic_id "
            "WHERE q.course_id = :c AND q.status = 'approved' AND t.course_id = :c "
            "ORDER BY q.approved_at, q.id LIMIT :limit"
        ),
        {"c": course_id, "limit": limit},
    ).all()
    usable = []
    for row in rows:
        own = derive_query(row.name) == row.query_text
        if own or row.proposed:
            usable.append(UsableQuery(row.id, row.query_text, row.name, co_term=not own))
    return usable


def still_usable(session: Session, course_id: uuid.UUID, query: UsableQuery) -> bool:
    """True only while this exact approved query row still exists, is approved, and is still a candidate of its topic
    NOW (derived from its current name, or a stored candidate recorded for that name).

    Read from the database at the moment of the call (never cached): the executor calls it right before each
    public request that belongs to the query, and again after any budget wait.
    """
    row = session.execute(
        text(
            f"SELECT q.query_text, t.name, {_PROPOSED} FROM harvest_queries q JOIN topics t ON t.id = q.topic_id "
            "WHERE q.id = :id AND q.course_id = :c AND t.course_id = :c AND q.status = 'approved'"
        ),
        {"id": query.id, "c": course_id},
    ).one_or_none()
    return (row is not None and row.query_text == query.text
            and (row.proposed or derive_query(row.name) == row.query_text))  # fmt: skip
