"""Revision 0014: chat history (chat_sessions, chat_messages) and stored recommendations.

Runs only against the disposable test database (tests/disposable_db.py guards). Grants on the new tables are
covered generically by tests/test_db_privileges.py (runtime: row DML; AI groups: nothing).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app import schema_checks
from app.database_compatibility import REQUIRED_SCHEMA_REVISION
from tests.alembic_cli import head_revision

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0014_chat_history_recommendations.py"
TABLES = ("chat_sessions", "chat_messages", "recommendations")


def _migration():
    spec = importlib.util.spec_from_file_location("migration_0014_under_test", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_and_the_models_share_their_checks_verbatim():
    module = _migration()
    assert (module.revision, module.down_revision) == ("0014", "0013")
    for name in ("CHAT_MESSAGE_SHAPE_CHECK", "CHAT_MESSAGE_TEXT_CHECK", "CHAT_SCOPE_CHECK", "RECOMMENDATION_TYPE_CHECK",
                 "RECOMMENDATION_STATUS_CHECK", "RECOMMENDATION_PAYLOAD_CHECK"):  # fmt: skip
        assert getattr(module, name) == getattr(schema_checks, name), name
    assert REQUIRED_SCHEMA_REVISION == head_revision() == "0014"


def _present(world) -> tuple:
    return tuple(world.scalar(f"SELECT to_regclass('public.{t}') IS NOT NULL") for t in TABLES)


def test_upgrade_keeps_existing_data_and_downgrade_refuses_while_history_exists(world, alembic):
    professor, student = world.user("professor"), world.user("student")
    course = world.course(professor, code="CHEM 101")
    world.enroll(student, course)
    alembic("downgrade", "0013")
    assert _present(world) == (False, False, False)
    assert world.scalar("SELECT count(*) FROM enrollments WHERE course_id = :c", c=course) == 1
    alembic("upgrade", "head")
    assert _present(world) == (True, True, True)
    assert world.scalar("SELECT count(*) FROM enrollments WHERE course_id = :c", c=course) == 1  # nothing rewritten

    session = world._one("INSERT INTO chat_sessions (user_id, course_id) VALUES (:u, :c) RETURNING id",
                         u=student.id, c=course)  # fmt: skip
    world.execute("INSERT INTO chat_messages (session_id, role, text, scope) VALUES (:s, 'user', 'Q?', 'class_only')",
                  s=session)  # fmt: skip
    try:
        with pytest.raises(pytest.fail.Exception, match="downgrade to 0013 refused: chat_messages has rows"):
            alembic("downgrade", "0013")
        assert world.scalar("SELECT version_num FROM alembic_version") == head_revision()
        assert world.scalar("SELECT count(*) FROM chat_messages WHERE session_id = :s", s=session) == 1
    finally:
        world.execute("DELETE FROM chat_sessions WHERE id = :s", s=session)  # cascades to its messages
    assert world.scalar("SELECT count(*) FROM chat_messages WHERE session_id = :s", s=session) == 0

