"""Development-only practice quizzes for a student of the demo course (CE1-MASTERY-3).

Until AI-1 quiz generation is integrated nothing produces graded practice attempts, so nothing
reaches the M8 mastery outbox. This seeds READY quizzes from a fixed question bank written by CE-1
(demo_practice_questions.json, keyed by the demo seed's placeholder topics). The student answers
them through the real `POST /api/v1/courses/{id}/attempts` route, which grades in the database and
writes the mastery outbox event in the same transaction. Nothing after the quiz is simulated: no
attempt, statistic, outbox row or mastery score is written here, and no generation quota is used.

What one round writes, in one transaction under the demo seed's advisory lock:

- a quiz session for the student in the demo course (join code SEEDCHEM), inserted `generating` and
  finalized `ready` the way app/quiz/generation.py does, so every migration 0006 rule applies
  (questions only into a generating session, a ready session needs exactly its questions, both
  immutable afterwards);
- ten practice questions, five from each of two topics, and their assignments.

Labelled, never passed off as AI output: the session's protocol is `studygraph.devseed/1` and its
service `ce1-dev-seed`; each question's internal `generation` says the same. Each question cites one
marker (`{"kind": "dev_seed"}`) that names no document, so students see `citations_omitted: 1` and
never a source. Answer keys stay in the database: the quiz views never select them.

Idempotent: a round's idempotency key is derived from its number, so repeating a round reports
`exists` and writes nothing. Refused (SeedConflict, nothing written): a user who is not an active
student enrolled in the demo course, a demo course without a topic the bank needs, a quiz being
generated for the student, or a round key used for other questions.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from importlib import resources

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..quiz.generation import CHOICE_LABELS, GRADING_METHOD, TRUE_FALSE_CHOICES
from ..topics import catalogue
from .demo import COURSE_JOIN_CODE, SEED_LOCK_KEY, SeedConflict

PROTOCOL = "studygraph.devseed/1"
SERVICE = "ce1-dev-seed"
BANK_FILE = "demo_practice_questions.json"
BANK_FORMAT = "studygraph.devseed-practice/1"
QUESTIONS_PER_TOPIC = 5  # per round
TOPICS_PER_ROUND = 2
CITATION_MARKER = {"kind": "dev_seed"}
# uuid5 namespace of the rounds' idempotency keys (fixed: a round has the same key in every database).
ROUND_KEYS = uuid.UUID("5eedc0de-0000-4000-8000-ce1d3e5eed01")
QTYPES = frozenset({"mcq", "true_false"})
DIFFICULTIES = frozenset({"easy", "medium", "hard"})


@dataclass(frozen=True)
class BankQuestion:
    topic: str
    qtype: str
    difficulty: str
    stem: str
    choices: tuple[tuple[str, str], ...]  # (id, text) in delivery order
    key: str
    hint: str
    explanation: str


@dataclass(frozen=True)
class PracticeResult:
    status: str  # created | exists | would create
    quiz_id: uuid.UUID | None
    round: int
    topics: tuple[str, ...]
    questions: int


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: a non-empty string is required")
    return value


def _question(topic: str, index: int, raw: dict) -> BankQuestion:
    where = f"{topic} #{index + 1}"
    qtype, difficulty = raw.get("qtype"), raw.get("difficulty")
    if qtype not in QTYPES or difficulty not in DIFFICULTIES:
        raise ValueError(f"{where}: unsupported type or difficulty")
    if qtype == "true_false":
        if not isinstance(raw.get("answer"), bool):
            raise ValueError(f"{where}: a true/false answer must be true or false")
        choices = tuple((c["id"], c["text"]) for c in TRUE_FALSE_CHOICES)
        key = "true" if raw["answer"] else "false"
    else:
        texts, answer = raw.get("choices"), raw.get("answer")
        if not isinstance(texts, list) or not 2 <= len(texts) <= len(CHOICE_LABELS):
            raise ValueError(f"{where}: 2 to {len(CHOICE_LABELS)} choices are required")
        if isinstance(answer, bool) or not isinstance(answer, int) or not 0 <= answer < len(texts):
            raise ValueError(f"{where}: the answer must be the index of a choice")
        choices = tuple((CHOICE_LABELS[i], _text(t, where)) for i, t in enumerate(texts))
        key = CHOICE_LABELS[answer]
    return BankQuestion(topic, qtype, difficulty, _text(raw.get("stem"), where), choices, key,
                        _text(raw.get("hint"), where), _text(raw.get("explanation"), where))  # fmt: skip


def load_bank(raw: bytes | None = None) -> dict[str, tuple[BankQuestion, ...]]:
    """The packaged bank (or `raw`), validated; topics in file order."""
    data = json.loads(raw if raw is not None else resources.files(__package__).joinpath(BANK_FILE).read_bytes())
    if not isinstance(data, dict) or data.get("format") != BANK_FORMAT or not isinstance(data.get("topics"), dict):
        raise ValueError(f"the practice bank must be a {BANK_FORMAT} object with topics")
    bank = {}
    for topic, questions in data["topics"].items():
        if not isinstance(questions, list) or not questions or len(questions) % QUESTIONS_PER_TOPIC:
            raise ValueError(f"{topic}: a positive multiple of {QUESTIONS_PER_TOPIC} questions is required")
        bank[topic] = tuple(_question(topic, i, q) for i, q in enumerate(questions))
    if not bank or len(bank) % TOPICS_PER_ROUND or len({len(qs) for qs in bank.values()}) != 1:
        raise ValueError(f"the practice bank needs a multiple of {TOPICS_PER_ROUND} topics with equal question counts")
    return bank


def round_count(bank: dict[str, tuple[BankQuestion, ...]] | None = None) -> int:
    bank = bank if bank is not None else load_bank()
    per_topic = len(next(iter(bank.values())))
    return (len(bank) // TOPICS_PER_ROUND) * (per_topic // QUESTIONS_PER_TOPIC)


def round_plan(bank: dict[str, tuple[BankQuestion, ...]], number: int) -> tuple[tuple[str, ...], list[BankQuestion]]:
    """The topics and the questions (interleaved, in position order) of round `number` (1-based)."""
    if not 1 <= number <= round_count(bank):
        raise ValueError(f"round must be between 1 and {round_count(bank)}")
    names = list(bank)
    pairs = [tuple(names[i:i + TOPICS_PER_ROUND]) for i in range(0, len(names), TOPICS_PER_ROUND)]
    topics = pairs[(number - 1) % len(pairs)]
    start = ((number - 1) // len(pairs)) * QUESTIONS_PER_TOPIC
    slices = [bank[t][start:start + QUESTIONS_PER_TOPIC] for t in topics]
    return topics, [q for group in zip(*slices) for q in group]


def _public_choices(q: BankQuestion) -> list[dict]:
    return [{"id": cid, "text": label} for cid, label in q.choices]


def _content_hash(q: BankQuestion, topic_id: uuid.UUID) -> str:
    content = {
        "type": q.qtype, "difficulty": q.difficulty, "topic_id": str(topic_id), "stem": q.stem,
        "choices": _public_choices(q), "answer_key": {"choice_id": q.key}, "hint": q.hint,
        "explanation": q.explanation, "citations": [CITATION_MARKER],
    }  # fmt: skip
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


def _student(session: Session, email: str, course_id: uuid.UUID, lock: str) -> uuid.UUID:
    row = session.execute(text(f"SELECT id, role, status FROM users WHERE email = :e{lock}"), {"e": email}).one_or_none()
    if row is None or row.role != "student" or row.status != "active":
        raise SeedConflict("--student-email must name an active student")
    enrolled = session.execute(
        text(f"SELECT 1 FROM enrollments WHERE user_id = :u AND course_id = :c AND role = 'student'{lock}"),
        {"u": row.id, "c": course_id},
    ).first()
    if enrolled is None:
        raise SeedConflict(f"the student is not enrolled in the demo course (join code {COURSE_JOIN_CODE})")
    return row.id


def seed_practice(session: Session, student_email: str, number: int, *, dry_run: bool) -> PracticeResult:
    """Create practice round `number` for the student. The caller commits (or rolls back a dry run).

    Raises SeedConflict; the caller must then roll back.
    """
    bank = load_bank()
    try:
        topics, questions = round_plan(bank, number)
    except ValueError as exc:
        raise SeedConflict(str(exc)) from None
    if dry_run:
        session.execute(text("SET TRANSACTION READ ONLY"))
        lock = ""  # no row locks in a read-only transaction
    else:
        session.execute(text(f"SET LOCAL lock_timeout = '{catalogue.LOCK_TIMEOUT}'"))
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SEED_LOCK_KEY})
        lock = " FOR SHARE"
    course_id = session.execute(
        text(f"SELECT id FROM courses WHERE join_code = :j{lock}"), {"j": COURSE_JOIN_CODE}
    ).scalar_one_or_none()
    if course_id is None:
        raise SeedConflict(f"the demo course (join code {COURSE_JOIN_CODE}) does not exist; run the demo seed first")
    # The same order as the practice routes: user, course, enrollment, topics, the student's quiz sessions.
    student_id = _student(session, student_email, course_id, lock)
    found = dict(session.execute(
        text(f"SELECT name, id FROM topics WHERE course_id = :c AND name = ANY(:names) ORDER BY name{lock}"),
        {"c": course_id, "names": list(topics)},
    ).all())  # fmt: skip
    missing = [name for name in topics if name not in found]
    if missing:
        raise SeedConflict(f"the demo course has no topic {missing[0]!r}; run the demo seed with its packaged topics")
    topic_ids = [found[name] for name in topics]
    planned = [(q, found[q.topic], _content_hash(q, found[q.topic])) for q in questions]
    key = uuid.uuid5(ROUND_KEYS, f"round-{number}")
    fingerprint = hashlib.sha256(
        json.dumps({"protocol": PROTOCOL, "round": number, "topics": [str(t) for t in topic_ids],
                    "questions": [digest for _, _, digest in planned]},
                   sort_keys=True).encode("ascii")
    ).hexdigest()  # fmt: skip
    result = PracticeResult("would create", None, number, topics, len(questions))

    existing = session.execute(
        text("SELECT id, status, request_fingerprint FROM quiz_sessions WHERE user_id = :u AND idempotency_key = :k"),
        {"u": student_id, "k": key},
    ).one_or_none()
    if existing is not None:
        if existing.status == "ready" and existing.request_fingerprint == fingerprint:
            return PracticeResult("exists", existing.id, number, topics, len(questions))
        raise SeedConflict(f"round {number} already exists for this student with other questions; choose another round")
    busy = session.execute(
        text("SELECT 1 FROM quiz_sessions WHERE user_id = :u AND status = 'generating'"), {"u": student_id}
    ).first()
    if busy is not None:
        raise SeedConflict("a quiz is being generated for this student; try again when it has finished")
    if dry_run:
        return result

    quiz_id = _write_round(session, student_id, course_id, number, key, fingerprint, topic_ids, planned)
    return PracticeResult("created", quiz_id, number, topics, len(questions))


def _write_round(session: Session, student_id: uuid.UUID, course_id: uuid.UUID, number: int, key: uuid.UUID,
                 fingerprint: str, topic_ids: list[uuid.UUID], planned: list[tuple]) -> uuid.UUID:
    """Insert the session (generating), its questions and assignments in position order, then finalize it (ready).
    `planned` holds (question, topic id, content hash) per position."""
    quiz_id = session.execute(
        text(
            "INSERT INTO quiz_sessions (user_id, course_id, status, idempotency_key, request_fingerprint, "
            "requested_topic_ids, requested_count, difficulty, scope, attempt_token, lease_expires_at) VALUES "
            "(:u, :c, 'generating', :k, :fp, CAST(:topics AS uuid[]), :n, 'mixed', 'class_only', gen_random_uuid(), "
            "now() + interval '1 minute') ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING id"
        ),
        {"u": student_id, "c": course_id, "k": key, "fp": fingerprint, "topics": [str(t) for t in topic_ids],
         "n": len(planned)},
    ).scalar_one_or_none()  # fmt: skip
    if quiz_id is None:
        raise SeedConflict(f"a concurrent run created round {number}; run the command again to see it")
    generation = json.dumps({
        "protocol": PROTOCOL, "service": SERVICE, "request_id": str(quiz_id), "scope": "class_only",
        "model": {"name": SERVICE, "version": "1"}, "fixture": BANK_FILE, "round": number,
    })  # fmt: skip
    for position, (q, topic_id, digest) in enumerate(planned, start=1):
        question_id = session.execute(
            text(
                "INSERT INTO questions (course_id, topic_id, purpose, qtype, difficulty, text, choices, "
                "explanation, citations, status, hint, answer_key, grading_method, generated_by_session_id, "
                "generated_for_user_id, generation, content_hash) VALUES (:c, :t, 'practice', :qt, :d, :stem, "
                "CAST(:choices AS jsonb), :expl, CAST(:cit AS jsonb), 'generated', :hint, CAST(:key AS jsonb), "
                ":gm, :s, :u, CAST(:gen AS jsonb), :h) RETURNING id"
            ),
            {
                "c": course_id, "t": topic_id, "qt": q.qtype, "d": q.difficulty, "stem": q.stem,
                "choices": json.dumps(_public_choices(q)), "expl": q.explanation, "cit": json.dumps([CITATION_MARKER]),
                "hint": q.hint, "key": json.dumps({"choice_id": q.key}), "gm": GRADING_METHOD, "s": quiz_id,
                "u": student_id, "gen": generation, "h": digest,
            },
        ).scalar_one()  # fmt: skip
        session.execute(
            text(
                "INSERT INTO quiz_items (session_id, user_id, course_id, question_id, topic_id, position) "
                "VALUES (:s, :u, :c, :q, :t, :p)"
            ),
            {"s": quiz_id, "u": student_id, "c": course_id, "q": question_id, "t": topic_id, "p": position},
        )
    finalized = session.execute(
        text(
            "UPDATE quiz_sessions SET status = 'ready', protocol = :p, service = :svc, attempt_token = NULL, "
            "lease_expires_at = NULL, completed_at = now(), updated_at = now() "
            "WHERE id = :q AND status = 'generating' RETURNING id"
        ),
        {"p": PROTOCOL, "svc": SERVICE, "q": quiz_id},
    ).first()
    if finalized is None:  # pragma: no cover - the session was inserted in this transaction
        raise SeedConflict("the quiz session changed while it was being seeded")
    return quiz_id
