"""R5 retention expiry (decision 0005; app/retention_expiry.py) on the disposable database."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import sessionmaker

from app import retention_expiry
from app.config import Settings


@pytest.fixture
def scene(world):
    professor = world.user("professor")
    course = world.course(professor)
    topic = world.topic(course, "Kinetics")
    student = world.user("student")
    world.enroll(student, course)
    return {"world": world, "course": course, "topic": topic, "student": student.id}


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def chat(scene, days_idle: int):
    w = scene["world"]
    session = w._one("INSERT INTO chat_sessions (user_id, course_id, updated_at) "
                     "VALUES (:u, :c, now() - :d * interval '1 day') RETURNING id",
                     u=scene["student"], c=scene["course"], d=days_idle)  # fmt: skip
    w.execute("INSERT INTO chat_messages (session_id, role, text, scope, created_at) "
              "VALUES (:s, 'user', 'Q?', 'class_only', now() - :d * interval '1 day')", s=session, d=days_idle)  # fmt: skip
    return session


def recommendation(scene, key: str, days_ago: int):
    scene["world"].execute(
        "INSERT INTO recommendations (user_id, course_id, recommendation_key, basis, type, topic_id, target, reason, "
        "position, issued_at) VALUES (:u, :c, :k, 'rule_based/1', 'review_topic', :t, '{}', '{}', 1, "
        "now() - :d * interval '1 day')",
        u=scene["student"], c=scene["course"], k=key, t=scene["topic"], d=days_ago,
    )  # fmt: skip


def usage(scene, days_ago: int):
    scene["world"].execute("INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms, created_at) "
                           "VALUES ('chat', :c, 'ok', 200, 10, now() - :d * interval '1 day')",
                           c=scene["course"], d=days_ago)  # fmt: skip


def count(scene, table):
    return scene["world"].scalar(f"SELECT count(*) FROM {table} WHERE course_id = :c", c=scene["course"])


def expire(scene, **overrides):
    return retention_expiry.expire(sessionmaker(bind=scene["world"].engine), settings(**overrides))


def test_rows_past_their_period_are_deleted_and_the_rest_kept(scene):
    old, recent = chat(scene, 181), chat(scene, 179)
    recommendation(scene, "a" * 16, 31)
    recommendation(scene, "b" * 16, 29)
    usage(scene, 400)

    result = expire(scene)
    assert result == retention_expiry.ExpiryResult(chat_sessions=1, recommendations=1, llm_usage=0)
    w = scene["world"]
    assert [r["id"] for r in w.rows("SELECT id FROM chat_sessions WHERE course_id = :c", c=scene["course"])] == [recent]
    assert w.scalar("SELECT count(*) FROM chat_messages WHERE session_id = :s", s=old) == 0  # cascaded
    assert w.scalar("SELECT count(*) FROM chat_messages WHERE session_id = :s", s=recent) == 1
    assert [r["recommendation_key"] for r in w.rows("SELECT recommendation_key FROM recommendations "
                                                    "WHERE course_id = :c", c=scene["course"])] == ["b" * 16]  # fmt: skip
    assert count(scene, "llm_usage") == 1  # LLM_USAGE_RETENTION_DAYS 0: kept until the team sets a period

    usage(scene, 10)
    assert expire(scene, llm_usage_retention_days=90).llm_usage == 1
    assert count(scene, "llm_usage") == 1
    assert expire(scene) == retention_expiry.ExpiryResult()


def test_each_tick_deletes_at_most_one_ordered_batch_per_table(scene):
    for days in (300, 250, 200):
        chat(scene, days)
    for i, days in enumerate((90, 80, 70)):
        recommendation(scene, f"{i:016x}", days)
    assert expire(scene, retention_cleanup_batch=2) == retention_expiry.ExpiryResult(chat_sessions=2, recommendations=2)
    left = scene["world"].scalar("SELECT extract(day FROM now() - updated_at)::int FROM chat_sessions "
                                 "WHERE course_id = :c", c=scene["course"])  # fmt: skip
    assert left == 200  # the oldest went first
    assert expire(scene, retention_cleanup_batch=2) == retention_expiry.ExpiryResult(chat_sessions=1, recommendations=1)


def test_periods_are_bounded():
    with pytest.raises(ValueError):
        settings(chat_history_retention_days=0)
    with pytest.raises(ValueError):
        settings(recommendation_retention_days=0)
    with pytest.raises(ValueError):
        settings(llm_usage_retention_days=-1)
    defaults = settings()
    assert (defaults.chat_history_retention_days, defaults.recommendation_retention_days,
            defaults.llm_usage_retention_days) == (180, 30, 0)  # fmt: skip
