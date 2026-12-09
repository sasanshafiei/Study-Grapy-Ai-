"""Revision 0018 (M10): mastery_replays and the outbox generation.

Runs only against the disposable test database (tests/disposable_db.py guards). The new table is covered by
scripts/db_privileges.sql's grant on every table.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest

from app import schema_checks
from app.database_compatibility import REQUIRED_SCHEMA_REVISION
from tests.alembic_cli import head_revision
from tests.m8_support import graded_attempt

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0018_mastery_replay.py"
MIGRATION_0007 = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0007_dashboard_analytics.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_and_the_models_share_their_checks_verbatim():
    module = _load(MIGRATION, "migration_0018_under_test")
    assert (module.revision, module.down_revision) == ("0018", "0017")
    for name in ("ERROR_CODE", "OUTBOX_ORIGIN_CHECK", "OUTBOX_GENERATION_CHECK", "MASTERY_REPLAY_CHECK"):
        assert getattr(module, name) == getattr(schema_checks, name), name
    assert REQUIRED_SCHEMA_REVISION == head_revision() == "0018"
    # The downgrade restores revision 0007's functions exactly.
    original = MIGRATION_0007.read_text(encoding="utf-8")
    for body in (module.PREVIOUS_ENQUEUE, module.PREVIOUS_GUARD):
        assert body.strip().replace("CREATE OR REPLACE FUNCTION", "CREATE FUNCTION") in original


def _attempt(world):
    student = world.user("student")
    course = world.course(world.user("professor"))
    world.enroll(student, course)
    topic = world.topic(course, "Kinetics")
    return student.id, graded_attempt(world.engine, student.id, course, topic)


def test_upgrade_keeps_events_in_generation_zero_and_downgrade_refuses_a_replay(world, alembic):
    student, event = _attempt(world)
    alembic("downgrade", "0017")
    assert world.scalar("SELECT count(*) FROM mastery_outbox WHERE event_id = :e", e=event) == 1
    alembic("upgrade", "head")
    assert world.rows("SELECT generation, origin, status FROM mastery_outbox WHERE event_id = :e", e=event) == [
        {"generation": 0, "origin": "trigger", "status": "pending"}
    ]

    admin = world.user("admin").id
    world.execute("INSERT INTO mastery_replays (generation, epoch, actor_id, reason, streams, events, skipped_streams) "
                  "VALUES (1, :e, :a, 'ai_state_lost', 1, 1, 0)", e=uuid.uuid4(), a=admin)  # fmt: skip
    with pytest.raises(pytest.fail.Exception, match="downgrade to 0017 refused: the mastery outbox was replayed"):
        alembic("downgrade", "0017")
    assert world.scalar("SELECT version_num FROM alembic_version") == head_revision()
