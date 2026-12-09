"""Revision 0016: topics.origin, topic_query_candidates, topic_extractions, harvest_queries.slot (up to five
approved queries per topic) and the 'topics' llm_usage feature.

Runs only against the disposable test database (tests/disposable_db.py guards). Grants on the new tables are covered
generically by tests/test_db_privileges.py (runtime: row DML; AI groups: nothing).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app import schema_checks
from app.database_compatibility import REQUIRED_SCHEMA_REVISION
from tests.alembic_cli import head_revision
from tests.harvest_support import opt_in, wikipedia_source

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0016_topic_extraction.py"


def _migration():
    spec = importlib.util.spec_from_file_location("migration_0016_under_test", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_and_the_models_share_their_checks_verbatim():
    module = _migration()
    assert (module.revision, module.down_revision) == ("0016", "0015")
    for name in ("LLM_USAGE_FEATURE_CHECK", "TOPIC_ORIGIN_CHECK", "TOPIC_CANDIDATE_CHECK", "HARVEST_QUERY_SLOT_CHECK",
                 "TOPIC_EXTRACTION_CHECK", "ERROR_CODE"):  # fmt: skip
        assert getattr(module, name) == getattr(schema_checks, name), name
    assert REQUIRED_SCHEMA_REVISION == head_revision() == "0018"


def _state(world) -> tuple:
    return (
        world.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'topics' AND column_name = 'origin'"),
        world.scalar("SELECT count(*) FROM information_schema.columns "
                     "WHERE table_name = 'harvest_queries' AND column_name = 'slot'"),  # fmt: skip
        world.scalar("SELECT to_regclass('public.topic_query_candidates') IS NOT NULL"),
        world.scalar("SELECT to_regclass('public.topic_extractions') IS NOT NULL"),
        world.scalar("SELECT to_regclass('public.harvest_queries_course_id_topic_id_idx') IS NOT NULL"),
    )


def _refused(world, alembic, message: str) -> None:
    with pytest.raises(pytest.fail.Exception, match=message):
        alembic("downgrade", "0015")
    assert world.scalar("SELECT version_num FROM alembic_version") == head_revision()


def test_upgrade_keeps_topics_and_approved_queries_and_downgrade_refuses_new_state(world, alembic):
    owner = world.user("professor")
    course = world.course(owner, code="CHEM 101")
    opt_in(world, course, wikipedia_source(world))
    topic = world.topic(course, "Chemical equilibrium")
    alembic("downgrade", "0015")
    assert _state(world) == (0, 0, False, False, True)
    query = world._one("INSERT INTO harvest_queries (course_id, topic_id, query_text) VALUES (:c, :t, :q) RETURNING id",
                       c=course, t=topic, q="Chemical equilibrium")  # fmt: skip
    alembic("upgrade", "head")
    assert _state(world) == (1, 1, True, True, False)
    assert world.rows("SELECT name, origin FROM topics WHERE id = :t", t=topic) == [
        {"name": "Chemical equilibrium", "origin": "manual"}]
    assert world.rows("SELECT status, slot FROM harvest_queries WHERE id = :q", q=query) == [{"status": "approved", "slot": 1}]

    blockers = [
        ("extracted topics exist", "INSERT INTO topics (course_id, name, origin) VALUES (:c, 'Gas laws', 'extracted')",
         "DELETE FROM topics WHERE course_id = :c AND origin = 'extracted'"),
        ("topic query candidates exist",
         "INSERT INTO topic_query_candidates (course_id, topic_id, position, query_text, topic_name, model_name, "
         "model_version) VALUES (:c, :t, 1, 'Chemical equilibrium explained', 'Chemical equilibrium', "
         "'studygraph-topics', '0.1.0')", "DELETE FROM topic_query_candidates WHERE course_id = :c"),
        ("topic extraction state exists",
         "INSERT INTO topic_extractions (course_id, material_digest, outcome) VALUES (:c, repeat('a', 64), 'pending')",
         "DELETE FROM topic_extractions WHERE course_id = :c"),
        ("a topic has more than one approved query",
         "INSERT INTO harvest_queries (course_id, topic_id, query_text, slot) VALUES (:c, :t, 'Equilibrium constant', 2)",
         "DELETE FROM harvest_queries WHERE course_id = :c AND slot = 2"),
        ("llm_usage has topics rows",
         "INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms) VALUES ('topics', :c, 'ok', 200, 9)",
         "DELETE FROM llm_usage WHERE course_id = :c"),
    ]  # fmt: skip
    for message, insert, delete in blockers:
        world.execute(insert, c=course, t=topic)
        try:
            _refused(world, alembic, f"downgrade to 0015 refused: {message}")
        finally:
            world.execute(delete, c=course)
    alembic("downgrade", "0015")
    assert world.rows("SELECT status FROM harvest_queries WHERE id = :q", q=query) == [{"status": "approved"}]
    alembic("upgrade", "head")
    assert _state(world) == (1, 1, True, True, False)


def _fails(world, sql: str, **params) -> None:
    with world.engine.connect() as connection:
        try:
            with pytest.raises(Exception, match="violates"):
                connection.execute(text(sql), params)
        finally:
            connection.rollback()


def test_the_schema_refuses_malformed_candidates_and_extraction_rows(world):
    course = world.course(world.user("professor"), code="CHEM 102")
    topic = world.topic(course, "Acids and bases")
    _fails(world, "INSERT INTO topics (course_id, name, origin) VALUES (:c, 'X', 'imported')", c=course)
    candidate = ("INSERT INTO topic_query_candidates (course_id, topic_id, position, query_text, topic_name, model_name, "
                 "model_version) VALUES (:c, :t, :p, :q, :n, :m, '0.1.0')")
    ok = {"c": course, "t": topic, "p": 1, "q": "Acids and bases", "n": "Acids and bases", "m": "studygraph-topics"}
    for bad in ({"p": 0}, {"p": 6}, {"q": " padded"}, {"q": "x"}, {"q": "tab\there"}, {"m": "bad model"}, {"n": ""}):
        _fails(world, candidate, **{**ok, **bad})
    _fails(world, candidate, **{**ok, "c": world.course(world.user("professor"))})  # topic of another course
    world.execute(candidate, **ok)
    _fails(world, candidate, **{**ok, "q": "Acids and bases explained"})  # position taken
    _fails(world, candidate, **{**ok, "p": 2})  # text repeated

    row = ("INSERT INTO topic_extractions (course_id, material_digest, outcome, error_code, model_name, model_version, "
           "extracted_at) VALUES (:c, :d, :o, :e, :m, :v, :at)")
    good = {"c": course, "d": "a" * 64, "o": "failed", "e": "content_changed", "m": None, "v": None, "at": None}
    for bad in ({"o": "done"}, {"d": "xyz"}, {"e": None}, {"o": "pending"}, {"e": "Bad Code"}, {"m": "x"},
                {"o": "extracted", "e": None}):  # fmt: skip
        _fails(world, row, **{**good, **bad})
    world.execute(row, **good)
    world.execute("DELETE FROM topics WHERE id = :t", t=topic)  # candidates go with their topic
    assert world.scalar("SELECT count(*) FROM topic_query_candidates WHERE course_id = :c", c=course) == 0
