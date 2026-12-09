"""Revision 0017 (D9): mastery_streams gains 'deleting'/'deleted' and ai_state_deleted_at.

Runs only against the disposable test database (tests/disposable_db.py guards). No new table, so
tests/test_db_privileges.py needs nothing new.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app import schema_checks
from app.database_compatibility import REQUIRED_SCHEMA_REVISION
from tests.alembic_cli import head_revision

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0017_mastery_ai_state_deletion.py"


def _migration():
    spec = importlib.util.spec_from_file_location("migration_0017_under_test", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_and_the_models_share_their_checks_verbatim():
    module = _migration()
    assert (module.revision, module.down_revision) == ("0017", "0016")
    for name in ("MASTERY_STREAM_STATE_CHECK", "STREAM_DELETION_CHECK", "LLM_USAGE_SHAPE_CHECK"):
        assert getattr(module, name) == getattr(schema_checks, name), name
    assert module.PREVIOUS_STREAM_STATE_CHECK == schema_checks.STREAM_STATE_CHECK
    assert REQUIRED_SCHEMA_REVISION == head_revision() == "0018"


def _column(world) -> int:
    return world.scalar("SELECT count(*) FROM information_schema.columns "
                        "WHERE table_name = 'mastery_streams' AND column_name = 'ai_state_deleted_at'")  # fmt: skip


def _stream(world, state: str = "ready") -> tuple:
    student = world.user("student").id
    course = world.course(world.user("professor"))
    world.execute("INSERT INTO mastery_streams (user_id, course_id, state) VALUES (:u, :c, :s)",
                  u=student, c=course, s=state)  # fmt: skip
    return student, course


def test_upgrade_keeps_streams_and_downgrade_refuses_deletion_state(world, alembic):
    paused = _stream(world, "paused")
    alembic("downgrade", "0016")
    assert _column(world) == 0
    alembic("upgrade", "head")
    assert _column(world) == 1
    assert world.rows("SELECT state, ai_state_deleted_at FROM mastery_streams WHERE user_id = :u AND course_id = :c",
                      u=paused[0], c=paused[1]) == [{"state": "paused", "ai_state_deleted_at": None}]  # fmt: skip

    for state, deleted_at in (("deleting", "NULL"), ("deleted", "now()")):
        world.execute(f"UPDATE mastery_streams SET state = :s, ai_state_deleted_at = {deleted_at} "
                      "WHERE user_id = :u AND course_id = :c", s=state, u=paused[0], c=paused[1])  # fmt: skip
        with pytest.raises(pytest.fail.Exception, match="downgrade to 0016 refused: AI learner state was deleted"):
            alembic("downgrade", "0016")
        assert world.scalar("SELECT version_num FROM alembic_version") == head_revision()
    world.execute("UPDATE mastery_streams SET state = 'paused', ai_state_deleted_at = NULL "
                  "WHERE user_id = :u AND course_id = :c", u=paused[0], c=paused[1])  # fmt: skip

    world.execute("INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms, model, prompt_version, "
                  "input_tokens, output_tokens, reported_latency_ms) "
                  "VALUES ('chat', :c, 'error', 503, 40, 'llama3.2:3b', 'chat/2', 1200, 0, 30)", c=paused[1])  # fmt: skip
    with pytest.raises(pytest.fail.Exception, match="downgrade to 0016 refused: llm_usage has usage values"):
        alembic("downgrade", "0016")
    world.execute("DELETE FROM llm_usage WHERE course_id = :c", c=paused[1])
    alembic("downgrade", "0016")
    assert world.scalar("SELECT state FROM mastery_streams WHERE user_id = :u", u=paused[0]) == "paused"
    alembic("upgrade", "head")
    assert _column(world) == 1


def _fails(world, sql: str, **params) -> None:
    with world.engine.connect() as connection:
        try:
            with pytest.raises(Exception, match="violates"):
                connection.execute(text(sql), params)
        finally:
            connection.rollback()


def test_failed_calls_keep_usage_values_and_timeouts_have_none(world):
    course = world.course(world.user("professor"))
    usage = ("INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms, model, prompt_version, "
             "input_tokens, output_tokens, reported_latency_ms) VALUES ('chat', :c, :o, :h, 40, :m, 'chat/2', 7, 0, 30)")
    world.execute(usage, c=course, o="error", h=503, m="llama3.2:3b")
    world.execute(usage, c=course, o="ok", h=200, m="llama3.2:3b")
    _fails(world, usage, c=course, o="timeout", h=None, m="llama3.2:3b")
    _fails(world, usage, c=course, o="error", h=503, m="")


def test_the_schema_ties_deleted_to_its_timestamp(world):
    student, course = _stream(world)
    update = "UPDATE mastery_streams SET state = :s, ai_state_deleted_at = {} WHERE user_id = :u AND course_id = :c"
    _fails(world, update.format("now()"), s="deleting", u=student, c=course)
    _fails(world, update.format("NULL"), s="deleted", u=student, c=course)
    _fails(world, update.format("now()"), s="ready", u=student, c=course)
    _fails(world, update.format("NULL"), s="forgotten", u=student, c=course)
    world.execute(update.format("NULL"), s="deleting", u=student, c=course)
    world.execute(update.format("now()"), s="deleted", u=student, c=course)
