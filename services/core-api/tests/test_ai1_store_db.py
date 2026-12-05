"""AI-1's real index writer and chunk reader against revision 0009, on the disposable PostgreSQL instance.

The provider code lives in services/ai-service/app/ai1 (package name `app`, like core-api's), so its store
and chunking modules are loaded here under the alias package `ai1_provider`; nothing is copied. The test
runs the exact SQL, parameters, chunk locators and error mapping the provider uses, as the two restricted
roles only (SET LOCAL ROLE inside one rolled-back transaction, exactly like test_role_capabilities_on_real_
database). Needs TEST_DATABASE_URL (services/core-api/scripts/test_migrations.sh); skipped otherwise.
"""

import hashlib
import importlib
import json
import os
import sys
import types
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.indexing.payload import request_for
from app.ingestion import jobs
from tests.test_db_privileges import run_script
from tests.test_index_jobs import _parsed

# The provider package: mounted read-only by scripts/test_migrations.sh, else the monorepo sibling.
AI1 = Path(os.environ.get("AI1_PROVIDER_DIR") or Path(__file__).resolve().parents[2] / "ai-service" / "app" / "ai1")


def _provider():
    if "ai1_provider" not in sys.modules:
        package = types.ModuleType("ai1_provider")
        package.__path__ = [str(AI1)]
        sys.modules["ai1_provider"] = package
    return importlib.import_module("ai1_provider.store"), importlib.import_module("ai1_provider.chunking")


def unit(i):
    vector = [0.0] * 384
    vector[i] = 1.0
    return vector


@pytest.fixture
def claimed(world):
    owner = world.user("professor")
    course = world.course(owner)
    doc, job = _parsed(world, course, owner)
    factory = sessionmaker(bind=world.engine)
    with factory.begin() as session:
        request = request_for(session, doc)
        jobs.claim_index(session, job, 600)
    return json.loads(request.body)


def test_ai1_store_and_chunks_against_revision_0009(world, claimed):
    store, chunking = _provider()
    doc = claimed["document"]
    ident = store.Identity(doc["id"], doc["course_id"], claimed["idempotency_key"], claimed["content_digest"],
                           len(claimed["sections"]))
    chunks = chunking.chunk_sections(claimed["sections"], lambda texts: [len(t.split()) for t in texts], 120)
    rows = [{"section_ordinal": c.section_ordinal, "text": c.text, "locator": c.locator, "embedding": unit(0)}
            for c in chunks]
    other_digest = "1" * 64
    other_key = hashlib.sha256("\0".join(("studygraph.index/1", doc["id"], doc["course_id"], other_digest)).encode()).hexdigest()
    conflicting = store.Identity(doc["id"], doc["course_id"], other_key, other_digest, len(claimed["sections"]))

    def refused(call, *args):
        with pytest.raises(store.StoreError) as caught, raw.transaction():  # savepoint rolls back first
            call(raw, *args)
        return caught.value

    with world.engine.connect() as c, c.begin() as tx:
        run_script(c, "db_roles.sql")
        run_script(c, "db_privileges.sql")
        raw = c.connection.driver_connection
        c.exec_driver_sql("SET LOCAL ROLE studygraph_ai_indexer")
        assert store.call_commit(raw, store.commit_params(ident, None, None, None)) is None
        assert store.call_commit(raw, store.commit_params(ident, "test/ai1", "rev-1", rows)) == (len(rows), False)
        assert store.call_commit(raw, store.commit_params(ident, None, None, None)) == (len(rows), True)
        assert refused(store.call_commit, store.commit_params(conflicting, "test/ai1", "rev-1", rows)).code == "generation_conflict"
        assert refused(store.read_chunks, doc["course_id"], ["class"], unit(0), "test/ai1", "rev-1").code == "database_unauthorized"
        c.exec_driver_sql("RESET ROLE")
        c.execute(text("UPDATE documents SET status='indexed' WHERE id=:d"), {"d": doc["id"]})  # CE's publication
        c.exec_driver_sql("SET LOCAL ROLE studygraph_ai_retriever")
        found = store.read_chunks(raw, doc["course_id"], ["class"], unit(0), "test/ai1", "rev-1")
        assert sorted(f.text for f in found) == sorted(r["text"] for r in rows)
        assert all(f.dense == pytest.approx(1.0) and f.origin == "class" for f in found)
        assert all(f.dense is None for f in store.read_chunks(raw, doc["course_id"], ["class"], unit(0), "other", "1"))
        assert store.read_chunks(raw, doc["course_id"], ["external"], unit(0), "test/ai1", "rev-1") == []
        assert store.read_chunks(raw, str(uuid.uuid4()), ["class"], unit(0), "test/ai1", "rev-1") == []
        assert refused(store.call_commit, store.commit_params(ident, None, None, None)).code == "database_unauthorized"
        tx.rollback()


def test_ai1_topic_tags_stay_inside_the_course_against_revision_0009(world, claimed):
    """Proposed index `topics` (docs/ai1-contract-proposals.md): tags travel in the routine's topic_ids and the
    database accepts only topics of the chunk's own course; a foreign topic rejects the whole commit."""
    store, chunking = _provider()
    doc = claimed["document"]
    other_course = world.course(world.user("professor"), name="Other course")
    ident = store.Identity(doc["id"], doc["course_id"], claimed["idempotency_key"], claimed["content_digest"],
                           len(claimed["sections"]))
    chunks = chunking.chunk_sections(claimed["sections"], lambda texts: [len(t.split()) for t in texts], 120)
    rows = [{"section_ordinal": c.section_ordinal, "text": c.text, "locator": c.locator, "embedding": unit(0)}
            for c in chunks]
    topic_sql = text("INSERT INTO topics (course_id, name) VALUES (:c, :n) RETURNING id")

    with world.engine.connect() as c, c.begin() as tx:
        run_script(c, "db_roles.sql")
        run_script(c, "db_privileges.sql")
        own = str(c.execute(topic_sql, {"c": doc["course_id"], "n": "Photosynthesis"}).scalar_one())
        foreign = str(c.execute(topic_sql, {"c": other_course, "n": "Photosynthesis"}).scalar_one())
        raw = c.connection.driver_connection
        c.exec_driver_sql("SET LOCAL ROLE studygraph_ai_indexer")
        with pytest.raises(store.StoreError) as caught, raw.transaction():
            store.call_commit(raw, store.commit_params(ident, "test/ai1", "rev-1",
                                                       [{**r, "topic_ids": [foreign]} for r in rows]))
        assert caught.value.code == "invalid_index_evidence"
        assert store.call_commit(raw, store.commit_params(ident, None, None, None)) is None  # nothing was committed
        tagged = [{**r, "topic_ids": [own]} for r in rows]
        assert store.call_commit(raw, store.commit_params(ident, "test/ai1", "rev-1", tagged)) == (len(rows), False)
        c.exec_driver_sql("RESET ROLE")
        c.execute(text("UPDATE documents SET status='indexed' WHERE id=:d"), {"d": doc["id"]})  # CE's publication
        c.exec_driver_sql("SET LOCAL ROLE studygraph_ai_retriever")
        found = store.read_chunks(raw, doc["course_id"], ["class"], unit(0), "test/ai1", "rev-1")
        assert found and all(set(f.topic_ids) == {own} for f in found)
        tx.rollback()
