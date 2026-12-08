"""Revision 0015: allowed sites (sources.name, sources_website_check, sources_domain_idx), the source_created
admin audit action, and llm_usage.

Runs only against the disposable test database (tests/disposable_db.py guards). Grants on llm_usage are covered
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

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0015_allowed_sites_llm_usage.py"


def _migration(path: Path = MIGRATION):
    spec = importlib.util.spec_from_file_location(f"migration_{path.stem}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_and_the_models_share_their_checks_verbatim():
    module = _migration()
    assert (module.revision, module.down_revision) == ("0015", "0014")
    for name in ("SOURCE_WEBSITE_CHECK", "ADMIN_AUDIT_ACTIONS", "ADMIN_AUDIT_SHAPE_CHECK"):
        assert getattr(module, name) == getattr(schema_checks, name), name
    # Revision 0017 let 'error' rows carry usage/1 values; its downgrade restores exactly this shape check.
    shape = _migration(MIGRATION.parent / "0017_mastery_ai_state_deletion.py")
    assert module.LLM_USAGE_SHAPE_CHECK == shape.PREVIOUS_LLM_USAGE_SHAPE_CHECK
    assert shape.LLM_USAGE_SHAPE_CHECK == schema_checks.LLM_USAGE_SHAPE_CHECK
    # Revision 0016 widened the feature check ('topics'); its downgrade restores exactly this one.
    later = _migration(MIGRATION.parent / "0016_topic_extraction.py")
    assert module.LLM_USAGE_FEATURE_CHECK == later.PREVIOUS_LLM_USAGE_FEATURE_CHECK
    assert later.LLM_USAGE_FEATURE_CHECK == schema_checks.LLM_USAGE_FEATURE_CHECK
    assert REQUIRED_SCHEMA_REVISION == head_revision() == "0017"


def _state(world) -> tuple:
    return (
        world.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'sources' AND column_name = 'name'"),
        world.scalar("SELECT to_regclass('public.llm_usage') IS NOT NULL"),
        world.scalar("SELECT to_regclass('public.sources_domain_idx') IS NOT NULL"),
        world.scalar("SELECT pg_get_constraintdef(oid) LIKE '%source_created%' FROM pg_constraint "
                     "WHERE conname = 'admin_audit_events_shape_check'"),  # fmt: skip
    )


def _fails(world, sql: str, **params) -> None:
    with world.engine.connect() as connection:
        try:
            with pytest.raises(Exception, match="violates"):
                connection.execute(text(sql), params)
        finally:
            connection.rollback()


def test_upgrade_keeps_sources_and_downgrade_refuses_while_new_data_exists(world, alembic):
    professor = world.user("professor")
    course = world.course(professor, code="CHEM 101")
    legacy = world.source()  # a legacy provider-less row: untouched by the website check
    alembic("downgrade", "0014")
    assert _state(world) == (0, False, False, False)
    alembic("upgrade", "head")
    assert _state(world) == (1, True, True, True)
    assert world.scalar("SELECT kind FROM sources WHERE id = :s", s=legacy) == "openstax"

    site = world._one("INSERT INTO sources (kind, name, domain, licence, enabled) "
                      "VALUES ('website', 'Chem LibreTexts', 'chem.libretexts.org', 'CC BY-NC-SA 4.0', true) RETURNING id")
    world.sources.append(site)
    try:
        with pytest.raises(pytest.fail.Exception, match="downgrade to 0014 refused: allowed sites exist"):
            alembic("downgrade", "0014")
        assert world.scalar("SELECT version_num FROM alembic_version") == head_revision()
    finally:
        world.execute("DELETE FROM sources WHERE id = :s", s=site)

    world.execute("INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms) "
                  "VALUES ('chat', :c, 'ok', 200, 812)", c=course)  # fmt: skip
    try:
        with pytest.raises(pytest.fail.Exception, match="downgrade to 0014 refused: llm_usage has rows"):
            alembic("downgrade", "0014")
    finally:
        world.execute("DELETE FROM llm_usage WHERE course_id = :c", c=course)
    alembic("downgrade", "0014")
    alembic("upgrade", "head")
    assert _state(world) == (1, True, True, True)


def test_the_schema_refuses_malformed_sites_and_usage_rows(world):
    course = world.course(world.user("professor"), code="PHYS 101")
    site = "INSERT INTO sources (kind, name, domain, licence, enabled) VALUES ('website', :n, :d, :l, true)"
    good = {"n": "OpenStax", "d": "openstax.org", "l": "CC BY 4.0"}
    for bad in ({"d": "OpenStax.org"}, {"d": "https://openstax.org"}, {"d": "localhost"}, {"d": "a..b.org"},
                {"n": " padded "}, {"n": ""}, {"l": None}, {"n": None}):  # fmt: skip
        _fails(world, site, **{**good, **bad})
    _fails(world, "INSERT INTO sources (kind, name, domain, licence, provider, language, licence_url) VALUES "
                  "('website', 'W', 'en.wikipedia.org', 'CC BY-SA 4.0', 'wikipedia', 'en', 'https://x.test')")
    first = world._one(site + " RETURNING id", **good)
    world.sources.append(first)
    _fails(world, site, **good)  # one row per host

    usage = ("INSERT INTO llm_usage (feature, course_id, outcome, http_status, latency_ms, model, prompt_version, "
             "input_tokens, output_tokens, reported_latency_ms) VALUES (:f, :c, :o, :h, :ms, :m, :p, :i, :out, :r)")
    ok = {"f": "quiz", "c": course, "o": "ok", "h": 200, "ms": 950, "m": "llama3.2:3b", "p": "quiz/1",
          "i": 1200, "out": 300, "r": 900}  # fmt: skip
    world.execute(usage, **ok)
    for bad in ({"f": "embedding"}, {"o": "maybe"}, {"ms": -1}, {"o": "ok", "h": 503}, {"m": None}, {"i": -5},
                {"o": "timeout", "h": None}):  # fmt: skip
        _fails(world, usage, **{**ok, **bad})
    world.execute(usage, **{**ok, "o": "error", "h": 503})  # revision 0017: a failed call keeps its usage values
    world.execute(usage, **{**ok, "o": "timeout", "h": None, "m": None, "p": None, "i": None, "out": None, "r": None})
    world.execute("DELETE FROM courses WHERE id = :c", c=course)  # usage rows go with their course
    assert world.scalar("SELECT count(*) FROM llm_usage WHERE course_id = :c", c=course) == 0
