"""Topic extraction against the disposable database (revision 0016, PROPOSED studygraph.topics/1).

Indexed class documents are built the way production builds them: parsed sections, a claimed index job, the
generation committed through commit_index_generation (tests/index_writer.py, AI-1's insert-once routine) and the
completion recorded by app.ingestion.jobs.complete_index. The AI service is the in-process FakeTopics
(tests/topics_support.py); AI-2's real extractor is exercised in contracts/tests and the disposable rehearsal.
"""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.harvest import queries
from app.indexing.payload import request_for
from app.ingestion import jobs
from app.topics import extraction
from app.topics.client import AiTopicsClient
from app.topics.extraction import TopicsContext, material_digest
from app.usage import UsageRecorder
from tests.harvest_support import opt_in, wikipedia_source
from tests.index_writer import COMMIT, parameters
from tests.m8_support import TOKEN
from tests.topics_support import FakeTopics

LECTURES = {
    "Equilibrium.pdf": ("Chemical equilibrium is reached when the forward and reverse reaction rates are equal.",
                        "Le Chatelier's principle predicts how an equilibrium responds to a stress."),
    "Stoichiometry.pdf": ("The limiting reactant is the reactant that is used up first in a reaction.",
                          "The limiting reactant limits the amount of product that can form."),
    "Kinetics.pdf": ("Activation energy is the minimum energy needed for a reaction to occur.",
                     "A catalyst lowers the activation energy of a reaction."),
}  # fmt: skip


def settings(**overrides) -> Settings:
    return Settings(**{"ai_service_token": TOKEN, "ai_service_url": "http://ai.test", "topic_extraction_enabled": True,
                       "topic_extraction_accept_proposed_protocol": True, **overrides})  # fmt: skip


def indexed(world, course, owner, title: str, texts=None) -> uuid.UUID:
    """A class document indexed exactly as the index worker leaves it (status indexed, committed generation)."""
    texts = texts or LECTURES[title]
    digest = hashlib.sha256(json.dumps([title, *texts]).encode()).hexdigest()
    document_id = world.document(course, title=title, uploaded_by=owner.id, content_hash=digest,
                                 page_count=len(texts) + 1, kind="notes")  # fmt: skip
    world.execute("INSERT INTO ingestion_jobs (document_id, kind, status, attempt_count, started_at, finished_at, "
                  "attempt_token) VALUES (:d, 'parse', 'succeeded', 1, now(), now(), gen_random_uuid())", d=document_id)
    for ordinal, body in enumerate(texts):
        world.execute("INSERT INTO document_sections (document_id, ordinal, text, locator) "
                      "VALUES (:d, :o, :t, jsonb_build_object('page', CAST(:p AS integer)))",
                      d=document_id, o=ordinal, t=body, p=ordinal + 1)  # fmt: skip
    world.execute("INSERT INTO ingestion_jobs (document_id, kind) VALUES (:d, 'index')", d=document_id)
    job_id = world.scalar("SELECT id FROM ingestion_jobs WHERE document_id = :d AND kind = 'index'", d=document_id)
    factory = sessionmaker(bind=world.engine)
    with factory.begin() as session:
        request = request_for(session, document_id)
        claim = jobs.claim_index(session, job_id, 600)
    data = parameters(json.loads(request.body))
    with world.engine.begin() as connection:
        connection.execute(COMMIT, data)
    assert jobs.complete_index(factory, claim, data["digest"], data["sections"]) is jobs.CompletionStatus.COMPLETED
    return document_id


def chunks_of(world, *documents) -> dict[str, list[str]]:
    return {str(d): [str(r["id"]) for r in world.rows(
        "SELECT id FROM chunks WHERE document_id = :d ORDER BY section_ordinal", d=d)] for d in documents}  # fmt: skip


class Publisher:
    def __init__(self, depth: int = 0, fail: bool = False) -> None:
        self.depth, self.fail, self.published = depth, fail, []

    def index_queue_depth(self) -> int:
        return self.depth

    def publish_topics(self, course_id) -> None:
        if self.fail:
            raise RuntimeError("broker down")
        self.published.append(course_id)


@pytest.fixture
def chem(world):
    owner = world.user("professor", name="Grace Hopper")
    course = world.course(owner, code="CHEM 101")
    docs = [indexed(world, course, owner, "Equilibrium.pdf"), indexed(world, course, owner, "Stoichiometry.pdf")]
    fake = FakeTopics(chunks=chunks_of(world, *docs))
    return world, owner, course, docs, fake


def context(world, fake: FakeTopics, **overrides) -> TopicsContext:
    s = settings(**overrides)
    factory = sessionmaker(bind=world.engine)
    client = AiTopicsClient(s, transport=fake.transport())
    client.usage_recorder = UsageRecorder(factory)
    return TopicsContext(session_factory=factory, settings=s, client=client)


def topics(world, course) -> dict[str, dict]:
    return {r["name"]: dict(r) for r in world.rows("SELECT id, name, origin FROM topics WHERE course_id = :c", c=course)}


def candidates(world, topic_id) -> list[str]:
    return [r["query_text"] for r in world.rows(
        "SELECT query_text FROM topic_query_candidates WHERE topic_id = :t ORDER BY position", t=topic_id)]  # fmt: skip


def state(world, course) -> dict | None:
    rows = world.rows("SELECT * FROM topic_extractions WHERE course_id = :c", c=course)
    return dict(rows[0]) if rows else None


# --- trigger ----------------------------------------------------------------------------------------------------


def test_the_sweep_queues_a_course_once_per_change_of_its_indexed_class_material(chem):
    world, owner, course, docs, fake = chem
    factory = sessionmaker(bind=world.engine)
    pending = world.course(owner, name="Not indexed yet")
    world.document(pending, title="Draft.pdf")  # pending class upload: no generation, no material
    external_only = world.course(owner, name="Harvested only")
    external = world.document(external_only, origin="external", status="indexed", source_id=world.source(), title="Page")
    world.execute("INSERT INTO index_generations (document_id, course_id, idempotency_key, content_digest, section_count, "
                  "chunk_count, model_name, model_version) VALUES (:d, :c, :k, :g, 1, 1, 'm', '1')",
                  d=external, c=external_only, k="e" * 64, g="f" * 64)  # fmt: skip

    publisher = Publisher()
    assert extraction.sweep(factory, publisher, Settings()).skipped == "topic_extraction_disabled"
    assert extraction.sweep(factory, Publisher(depth=10_000), settings()).skipped == "queue_full"
    result = extraction.sweep(factory, publisher, settings())
    assert (result.published, publisher.published) == (1, [course])  # never the external-only or pending course
    row = state(world, course)
    assert row["outcome"] == "pending" and row["claimed_until"] is not None
    sent = [(d, world.scalar("SELECT content_digest FROM index_generations WHERE document_id = :d", d=d)) for d in docs]
    assert row["material_digest"] == material_digest(sent)  # the SQL and the Python digest agree

    assert extraction.sweep(factory, publisher, settings()).published == 0  # claimed: not queued twice
    world.execute("UPDATE topic_extractions SET claimed_until = now() - interval '1 second' WHERE course_id = :c", c=course)
    failing = Publisher(fail=True)
    assert extraction.sweep(factory, failing, settings()).released == 1  # broker down: the claim is released
    assert state(world, course)["claimed_until"] is None


def test_extraction_persists_topics_and_candidates_and_never_repeats_for_unchanged_material(chem):
    world, owner, course, docs, fake = chem
    source = wikipedia_source(world)
    opt_in(world, course, source)
    manual = world.topic(course, "Chemical equilibrium")  # an operator's topic with an approved query
    approved = world._one("INSERT INTO harvest_queries (course_id, topic_id, query_text) VALUES (:c, :t, :q) RETURNING id",
                          c=course, t=manual, q="Chemical equilibrium")  # fmt: skip
    ctx = context(world, fake)

    assert extraction.run_course(course, ctx) == "extracted"
    request = fake.requests[0]
    assert {d["document_id"] for d in request["documents"]} == {str(d) for d in docs}
    assert set(request) == {"protocol", "request_id", "course_id", "documents", "max_topics", "max_queries_per_topic"}
    found = topics(world, course)
    assert found["Chemical equilibrium"] == {"id": manual, "name": "Chemical equilibrium", "origin": "manual"}
    assert found["Limiting reactant"]["origin"] == found["Activation energy"]["origin"] == "extracted"
    assert len(found) == 3
    names = ("Chemical equilibrium", "Limiting reactant", "Activation energy")
    counts = [len(candidates(world, found[name]["id"])) for name in names]
    assert counts == [5, 3, 4] and all(3 <= n <= 5 for n in counts)
    row = state(world, course)
    assert (row["outcome"], row["topics_created"], row["topics_matched"], row["model_name"]) == (
        "extracted", 2, 1, "studygraph-topics")
    assert row["claimed_until"] is None and row["extracted_at"] is not None
    assert world.scalar("SELECT status FROM harvest_queries WHERE id = :q", q=approved) == "approved"
    usage = world.rows("SELECT feature, outcome, http_status FROM llm_usage WHERE course_id = :c", c=course)
    assert [tuple(r.values()) for r in usage] == [("topics", "ok", 200)]

    # Unchanged material: no call, nothing written, and the sweep does not queue it again.
    assert extraction.run_course(course, ctx) == "unchanged"
    assert len(fake.requests) == 1
    assert extraction.sweep(sessionmaker(bind=world.engine), Publisher(), settings()).published == 0


def test_new_material_adds_only_new_topics_and_keeps_ids_names_and_candidates(chem):
    world, owner, course, docs, fake = chem
    ctx = context(world, fake)
    assert extraction.run_course(course, ctx) == "extracted"
    before = topics(world, course)
    first_candidates = {name: candidates(world, t["id"]) for name, t in before.items()}

    third = indexed(world, course, owner, "Kinetics.pdf")
    assert extraction.sweep(sessionmaker(bind=world.engine), Publisher(), settings()).published == 1
    fake.chunks = chunks_of(world, *docs, third)
    fake.topics = (("chemical equilibrium", ["chemical equilibrium", "equilibrium constant", "equilibrium explained"]),
                   ("Reaction rate", ["Reaction rate", "Reaction rate explained", "Reaction rate practice questions"]),
                   *fake.topics[1:])  # fmt: skip
    assert extraction.run_course(course, ctx) == "extracted"
    after = topics(world, course)
    assert set(after) == set(before) | {"Reaction rate"}  # no duplicate for the lower-case spelling
    assert all(after[name] == row for name, row in before.items())  # ids, names and origins unchanged
    assert {name: candidates(world, t["id"]) for name, t in before.items()} == first_candidates  # never rewritten
    assert candidates(world, after["Reaction rate"]["id"]) == ["Reaction rate", "Reaction rate explained",
                                                               "Reaction rate practice questions"]  # fmt: skip
    assert (state(world, course)["topics_created"], state(world, course)["topics_matched"]) == (1, 3)


def _cite(chunk_id=None, document_id=None):
    def tamper(request, reply):
        evidence = reply["topics"][0]["evidence"][0]
        if chunk_id is not None:
            evidence["chunk_id"] = chunk_id
        if document_id is not None:
            evidence["document_id"] = document_id
        return reply
    return tamper


def test_invalid_mock_foreign_or_stale_replies_store_nothing(chem):
    world, owner, course, docs, fake = chem
    other = world.course(owner, name="Organic Chemistry")
    other_doc = indexed(world, other, owner, "Kinetics.pdf")
    other_chunk = chunks_of(world, other_doc)[str(other_doc)][0]
    cases = {
        "mock_response": lambda r, b: {**b, "mock": True},
        "foreign_course": lambda r, b: {**b, "course_id": str(other)},
        "foreign_evidence": _cite(other_chunk, str(other_doc)),  # another course's document
        "stale_evidence": _cite(other_chunk),  # another course's chunk under a listed document
    }
    ctx = context(world, fake)
    for code, tamper in cases.items():
        fake.tamper = tamper
        world.execute("DELETE FROM topic_extractions WHERE course_id = :c", c=course)
        assert extraction.run_course(course, ctx) == "failed", code
        row = state(world, course)
        assert (row["outcome"], row["error_code"]) == ("failed", code)
        assert topics(world, course) == {} and topics(world, other) == {}
        assert world.scalar("SELECT count(*) FROM topic_query_candidates WHERE course_id = :c", c=course) == 0

    # A chunk of the other listed document cited for this one. Another topic cites the same chunk correctly, so
    # every evidence item is checked, not one per chunk.
    def swapped(request, reply):
        evidence = reply["topics"][0]["evidence"][0]
        other = next(str(d) for d in docs if str(d) != evidence["document_id"])
        evidence["chunk_id"] = fake.chunks[other][0]
        assert any(e == {"document_id": other, "chunk_id": fake.chunks[other][0]}
                   for t in reply["topics"][1:] for e in t["evidence"])
        return reply
    fake.tamper = swapped
    world.execute("DELETE FROM topic_extractions WHERE course_id = :c", c=course)
    assert extraction.run_course(course, ctx) == "failed" and state(world, course)["error_code"] == "stale_evidence"

    # A re-index between CE's read and the reply: the chunk no longer belongs to the digest CE sent.
    def reindexed(request, reply):
        world.execute("UPDATE index_generations SET content_digest = :g WHERE document_id = :d", g="9" * 64, d=docs[0])
        return reply
    fake.tamper = reindexed
    world.execute("DELETE FROM topic_extractions WHERE course_id = :c", c=course)
    assert extraction.run_course(course, ctx) == "failed" and state(world, course)["error_code"] == "stale_evidence"
    assert topics(world, course) == {}


def test_failures_back_off_and_stop_after_the_limit_until_the_material_changes(chem):
    world, owner, course, docs, fake = chem
    factory = sessionmaker(bind=world.engine)
    fake.mode = "content_changed"
    ctx = context(world, fake, topic_extraction_max_failures=2)
    assert extraction.run_course(course, ctx) == "failed"
    assert (state(world, course)["error_code"], state(world, course)["failures"]) == ("content_changed", 1)
    assert extraction.run_course(course, ctx) == "backoff"  # not due yet: no call
    assert len(fake.requests) == 1
    s = settings(topic_extraction_max_failures=2)
    assert extraction.sweep(factory, Publisher(), s).published == 0
    world.execute("UPDATE topic_extractions SET next_attempt_at = now() - interval '1 second' WHERE course_id = :c", c=course)
    assert extraction.sweep(factory, Publisher(), s).published == 1
    assert extraction.run_course(course, ctx) == "failed" and state(world, course)["failures"] == 2
    world.execute("UPDATE topic_extractions SET next_attempt_at = now() - interval '1 second', claimed_until = NULL "
                  "WHERE course_id = :c", c=course)  # fmt: skip
    assert extraction.sweep(factory, Publisher(), s).published == 0  # limit reached for this material
    indexed(world, course, owner, "Kinetics.pdf")
    assert extraction.sweep(factory, Publisher(), s).published == 1  # changed material is always tried again


def test_insufficient_material_is_recorded_and_not_retried(chem):
    world, owner, course, docs, fake = chem
    fake.mode = "insufficient"
    ctx = context(world, fake)
    assert extraction.run_course(course, ctx) == "insufficient_material"
    assert state(world, course)["outcome"] == "insufficient_material" and topics(world, course) == {}
    assert extraction.run_course(course, ctx) == "unchanged" and len(fake.requests) == 1
    assert extraction.sweep(sessionmaker(bind=world.engine), Publisher(), settings()).published == 0


def test_unavailable_or_mock_services_store_nothing(chem):
    world, owner, course, docs, fake = chem
    for mode, code in (("timeout", "upstream_timeout"), ("http_503", "http_503"), ("not_json", "upstream_error")):
        fake.mode = mode
        world.execute("DELETE FROM topic_extractions WHERE course_id = :c", c=course)
        assert extraction.run_course(course, context(world, fake)) == "failed"
        assert state(world, course)["error_code"] == code
    fake.mode, fake.mock = "ok", True
    world.execute("DELETE FROM topic_extractions WHERE course_id = :c", c=course)
    assert extraction.run_course(course, context(world, fake)) == "failed"
    assert state(world, course)["error_code"] == "ai_not_ready" and topics(world, course) == {}


def test_courses_are_isolated(chem):
    world, owner, course, docs, fake = chem
    other = world.course(owner, name="Biochemistry")
    other_doc = indexed(world, other, owner, "Kinetics.pdf")
    kept = world.topic(other, "Activation energy")
    assert extraction.run_course(course, context(world, fake)) == "extracted"
    assert topics(world, other) == {"Activation energy": {"id": kept, "name": "Activation energy", "origin": "manual"}}
    assert candidates(world, kept) == []
    other_fake = FakeTopics(chunks=chunks_of(world, other_doc))
    assert extraction.run_course(other, context(world, other_fake)) == "extracted"
    assert [d["document_id"] for d in other_fake.requests[0]["documents"]] == [str(other_doc)]
    assert topics(world, other)["Activation energy"]["id"] == kept  # matched, not duplicated
    assert world.scalar("SELECT count(*) FROM topics WHERE course_id = :c", c=course) == 3


def test_a_candidate_with_a_course_identifier_or_member_name_is_not_stored(chem):
    world, owner, course, docs, fake = chem
    fake.topics = (("Chemical equilibrium", ["Chemical equilibrium", "Hopper equilibrium notes", "CHEM 101 equilibrium",
                                             "Chemical equilibrium explained"]),)  # fmt: skip
    assert extraction.run_course(course, context(world, fake)) == "extracted"
    topic = topics(world, course)["Chemical equilibrium"]["id"]
    assert candidates(world, topic) == ["Chemical equilibrium", "Chemical equilibrium explained"]
    assert world.scalar("SELECT array_agg(position ORDER BY position) FROM topic_query_candidates WHERE topic_id = :t",
                        t=topic) == [1, 2]  # fmt: skip


# --- human approval of candidates -------------------------------------------------------------------------------------


def test_extracted_candidates_need_exact_human_approval_up_to_five_per_topic(chem):
    world, owner, course, docs, fake = chem
    opt_in(world, course, wikipedia_source(world))
    six = ["Limiting reagent", "Limiting reactant stoichiometry", "Limiting reactant explained",
           "Limiting reactant worked example", "Limiting reactant practice questions"]  # + the derived name: 6 texts
    fake.topics = (("Limiting reactant", six),)
    factory = sessionmaker(bind=world.engine)
    assert extraction.run_course(course, context(world, fake)) == "extracted"
    topic = topics(world, course)["Limiting reactant"]["id"]
    assert world.scalar("SELECT count(*) FROM harvest_queries WHERE course_id = :c", c=course) == 0  # nothing automatic

    with factory() as session:
        proposals = queries.propose(session, course)
    assert [(p.query_text, p.source, p.refused) for p in proposals] == [("Limiting reactant", "topic_name", None)] + [
        (q, "extracted", None) for q in six]  # fmt: skip

    with factory() as session:
        with pytest.raises(queries.QueryRefused, match="differs"):
            queries.approve(session, course, topic, "limiting reagent", 50)
        session.rollback()
    approved = []
    for query in ["Limiting reactant", *six[:4]]:
        with factory() as session:
            approved.append(queries.approve(session, course, topic, query, 50))
            session.commit()
    with factory() as session:
        assert queries.approve(session, course, topic, "Limiting reactant", 50) == approved[0]  # idempotent
        with pytest.raises(queries.QueryRefused, match="limit 5"):
            queries.approve(session, course, topic, six[4], 50)
        session.rollback()
    assert world.scalar("SELECT array_agg(slot ORDER BY slot) FROM harvest_queries WHERE topic_id = :t "
                        "AND status = 'approved'", t=topic) == [1, 2, 3, 4, 5]  # fmt: skip
    with factory() as session:
        usable = queries.usable_queries(session, course, 50)
        assert [q.text for q in usable] == ["Limiting reactant", *six[:4]]
        assert all(queries.still_usable(session, course, q) for q in usable)

    # The topic is renamed: neither the old derived text nor the candidates (bound to the old name) are usable.
    world.execute("UPDATE topics SET name = 'Limiting reagents' WHERE id = :t", t=topic)
    with factory() as session:
        assert queries.usable_queries(session, course, 50) == []
        new_id = queries.approve(session, course, topic, "Limiting reagents", 50)  # revokes the five stale ones
        session.commit()
    rows = world.rows("SELECT id, status FROM harvest_queries WHERE topic_id = :t", t=topic)
    assert {r["id"]: r["status"] for r in rows} == {**{q: "revoked" for q in approved}, new_id: "approved"}


def test_the_database_enforces_five_approved_queries_per_topic_and_unique_texts(chem):
    world, owner, course, docs, fake = chem
    opt_in(world, course, wikipedia_source(world))
    topic = world.topic(course, "Gas laws")
    insert = "INSERT INTO harvest_queries (course_id, topic_id, query_text, slot) VALUES (:c, :t, :q, :s)"
    for slot in range(1, 6):
        world.execute(insert, c=course, t=topic, q=f"Gas laws {'abcde'[slot - 1]}", s=slot)
    for q, s in (("Gas laws f", 6), ("Gas laws f", 3), ("Gas laws a", 1)):
        with world.engine.connect() as connection:
            with pytest.raises(Exception, match="harvest_queries_slot_check|harvest_queries_topic_id"):
                connection.execute(text(insert), {"c": course, "t": topic, "q": q, "s": s})
            connection.rollback()
