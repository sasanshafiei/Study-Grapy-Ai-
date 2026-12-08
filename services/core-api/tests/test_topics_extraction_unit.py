"""Topic extraction (revision 0016, PROPOSED studygraph.topics/1): the parts that need no database.

The CE verifier, the client on the shared transport (in-process fake, tests/topics_support.py), the activation
guard and the worker wiring. The database half (writer, evidence, sweep, approval) is in
tests/test_topics_extraction_db.py; AI-2's real extractor against this adapter is in
contracts/tests/test_ce_topics_adapter.py.
"""

from __future__ import annotations

import copy
import uuid

import anyio
import pytest
from pydantic import ValidationError

from app import usage
from app.celery_app import TOPICS_TASK, make_celery
from app.config import Settings
from app.ingestion import runtime
from app.topics import protocol
from app.topics.client import AiTopicsClient
from app.topics.extraction import material_digest
from tests.m8_support import TOKEN
from tests.topics_support import FakeTopics

COURSE = uuid.UUID(int=700)
DOC_A, DOC_B = uuid.UUID(int=701), uuid.UUID(int=702)
CHUNK_A, CHUNK_B = str(uuid.UUID(int=711)), str(uuid.UUID(int=712))


def settings(**overrides) -> Settings:
    return Settings(**{"ai_service_token": TOKEN, "ai_service_url": "http://ai.test", "topic_extraction_enabled": True,
                       **overrides})  # fmt: skip


def a_request(**changes) -> dict:
    request = protocol.build_request(COURSE, [(DOC_A, "a" * 64), (DOC_B, "b" * 64)], 20, 5, uuid.UUID(int=1))
    request.update(changes)
    return request


def a_response(request: dict | None = None) -> dict:
    fake = FakeTopics(chunks={str(DOC_A): [CHUNK_A], str(DOC_B): [CHUNK_B]})
    return fake.response(request or a_request())


# --- request and capabilities -----------------------------------------------------------------------------------


def test_the_request_carries_identifiers_and_digests_only():
    request = a_request()
    assert set(request) == {"protocol", "request_id", "course_id", "documents", "max_topics", "max_queries_per_topic"}
    assert request["documents"] == [
        {"document_id": str(DOC_A), "content_digest": "a" * 64}, {"document_id": str(DOC_B), "content_digest": "b" * 64}]
    assert request["protocol"] == "studygraph.topics/1" and request["course_id"] == str(COURSE)


def test_only_the_pinned_non_mock_class_extractor_is_ready():
    good = FakeTopics().capabilities()
    assert protocol.validate_capabilities(200, good) == protocol.Capabilities(True, None, 200, 20, 5)
    cases = {
        "mock_service": {"mock": True}, "model_mismatch": {"model": {"name": "studygraph-topics", "version": "0.2.0"}},
        "protocol_mismatch": {"protocol": "studygraph.topics/0"}, "origins_mismatch": {"origins": ["class", "external"]},
        "capabilities_shape": {"max_queries_per_topic": 9},
    }  # fmt: skip
    for reason, change in cases.items():
        assert protocol.validate_capabilities(200, {**good, **change}).reason == reason
    assert protocol.validate_capabilities(404, None).reason == "probe_http_404"  # TOPICS_PROVIDER=fixture
    assert protocol.validate_capabilities(200, {**good, "extra": 1}).reason == "capabilities_shape"


# --- response verification ----------------------------------------------------------------------------------------


def test_a_valid_reply_yields_normalized_topics_with_3_to_5_candidates():
    topics = protocol.verify_response(a_request(), a_response())
    assert [t.name for t in topics] == ["Chemical equilibrium", "Limiting reactant", "Activation energy"]
    assert [len(t.query_candidates) for t in topics] == [5, 3, 4]
    assert topics[0].evidence == (protocol.Evidence(DOC_A, uuid.UUID(CHUNK_A)),)
    assert topics[1].evidence == (protocol.Evidence(DOC_B, uuid.UUID(CHUNK_B)),)


def _tampered(change) -> dict:
    body = a_response()
    change(body)
    return body


@pytest.mark.parametrize("code,change", [
    ("mock_response", lambda b: b.update(mock=True)),
    ("mock_response", lambda b: b.update(mock=0)),
    ("foreign_course", lambda b: b.update(course_id=str(uuid.UUID(int=999)))),
    ("request_mismatch", lambda b: b.update(request_id=str(uuid.UUID(int=2)))),
    ("model_mismatch", lambda b: b.update(model={"name": "studygraph-topics", "version": "9"})),
    ("protocol_mismatch", lambda b: b.update(protocol="studygraph.topics/2")),
    ("invalid_response", lambda b: b.update(extra=True)),
    ("invalid_response", lambda b: b.update(topics=[])),
    ("duplicate_topic", lambda b: b["topics"][1].update(name="chemical  EQUILIBRIUM".replace("  ", " "))),
    ("invalid_topic", lambda b: b["topics"][0].update(name=" Chemical equilibrium")),
    ("invalid_topic", lambda b: b["topics"][0].update(name="Chemical\u0000equilibrium")),
    ("invalid_topic", lambda b: b["topics"][0].update(name="X")),
    ("invalid_topic", lambda b: b["topics"][0].update(extra=1)),
    ("invalid_query", lambda b: b["topics"][1].update(query_candidates=["Limiting reactant", "Limiting reactants"])),
    ("invalid_query", lambda b: b["topics"][0]["query_candidates"].append("one more")),
    ("invalid_query", lambda b: b["topics"][1]["query_candidates"].append("limiting REACTANT")),
    ("invalid_query", lambda b: b["topics"][1]["query_candidates"].__setitem__(2, "see https://example.com")),
    ("invalid_query", lambda b: b["topics"][1]["query_candidates"].__setitem__(2, "mail prof@uni.edu")),
    ("invalid_query", lambda b: b["topics"][1]["query_candidates"].__setitem__(2, "student 2024001")),
    ("invalid_query", lambda b: b["topics"][1]["query_candidates"].__setitem__(2, "a b c d e f g h i")),
    ("foreign_evidence", lambda b: b["topics"][0]["evidence"][0].update(document_id=str(uuid.UUID(int=999)))),
    ("invalid_evidence", lambda b: b["topics"][0].update(evidence=[])),
    ("invalid_evidence", lambda b: b["topics"][0]["evidence"].append(dict(b["topics"][0]["evidence"][0]))),
    ("invalid_evidence", lambda b: b["topics"][0]["evidence"][0].update(chunk_id="not-a-uuid")),
    ("invalid_evidence", lambda b: b["topics"][0]["evidence"][0].update(section_ordinal=3)),
])  # fmt: skip
def test_any_violation_rejects_the_whole_reply(code, change):
    with pytest.raises(protocol.Rejected) as caught:
        protocol.verify_response(a_request(), _tampered(change))
    assert caught.value.code == code


def test_more_topics_or_queries_than_requested_are_refused():
    request = a_request(max_topics=2)
    with pytest.raises(protocol.Rejected, match="invalid_response"):
        protocol.verify_response(request, a_response(a_request()))
    request = a_request(max_queries_per_topic=4)
    with pytest.raises(protocol.Rejected, match="invalid_query"):
        protocol.verify_response(request, a_response(a_request()))


def test_error_envelope_codes():
    assert protocol.error_code({"error": {"code": "content_changed", "message": "m", "retryable": False}}) == "content_changed"
    assert protocol.error_code({"error": {"code": "Bad Code"}}) is None
    assert protocol.error_code({"topics": []}) is None and protocol.error_code(None) is None


def test_material_digest_is_order_independent_and_changes_with_any_digest():
    docs = [(DOC_B, "b" * 64), (DOC_A, "a" * 64)]
    assert material_digest(docs) == material_digest(list(reversed(docs)))
    assert material_digest(docs) != material_digest([(DOC_A, "a" * 64), (DOC_B, "c" * 64)])
    assert material_digest(docs) != material_digest([(DOC_A, "a" * 64)])


# --- client on the shared transport ---------------------------------------------------------------------------------


def test_client_probes_and_posts_once_with_the_protocol_headers_and_records_usage():
    fake = FakeTopics(chunks={str(DOC_A): [CHUNK_A], str(DOC_B): [CHUNK_B]})
    client = AiTopicsClient(settings(), transport=fake.transport())
    calls = []
    client.usage_recorder = calls.append

    async def run():
        capabilities = await client.capabilities()
        await client.capabilities()  # cached
        return capabilities, await client.extract(a_request(), COURSE)

    capabilities, reply = anyio.run(run)
    assert capabilities.ready and fake.probes == 1 and len(fake.requests) == 1
    assert reply.status == 200 and protocol.verify_response(a_request(), reply.body)
    assert [(c.feature, c.course_id, c.outcome, c.http_status) for c in calls] == [("topics", COURSE, "ok", 200)]
    assert "token" not in repr(client).replace("token=set", "")


@pytest.mark.parametrize("mode,status,code", [("insufficient", 422, "insufficient_material"),
                                              ("content_changed", 409, "content_changed"),
                                              ("http_503", 503, "unavailable")])  # fmt: skip
def test_client_returns_error_envelopes_for_the_adapter_to_decide(mode, status, code):
    client = AiTopicsClient(settings(), transport=FakeTopics(mode=mode).transport())
    reply = anyio.run(client.extract, a_request(), COURSE)
    assert reply.status == status and protocol.error_code(reply.body) == code


def test_mock_service_is_not_ready():
    client = AiTopicsClient(settings(), transport=FakeTopics(mock=True).transport())
    assert anyio.run(client.capabilities).reason == "mock_service"


# --- activation guard and wiring ----------------------------------------------------------------------------------


def test_extraction_is_off_by_default_and_needs_no_proposed_protocol_acknowledgement():
    assert Settings().topic_extraction_enabled is False
    assert Settings(topic_extraction_enabled=True).topic_extraction_enabled is True  # topics/1 agreed (0004)
    retired = Settings(topic_extraction_enabled=True, topic_extraction_accept_proposed_protocol=False)  # ignored
    assert not hasattr(retired, "topic_extraction_accept_proposed_protocol")
    assert settings().topic_extraction_enabled is True
    with pytest.raises(ValidationError, match="TOPIC_EXTRACTION_DEADLINE_SECONDS"):
        settings(topic_extraction_deadline_seconds=120)  # 2 x 120 s is not below the 240 s soft limit
    with pytest.raises(ValidationError):
        settings(topic_extraction_queries_per_topic=6)


def test_the_task_runs_on_the_index_queue_and_accepts_only_a_canonical_course_id():
    s = Settings()
    assert make_celery(s).conf.task_routes[TOPICS_TASK] == {"queue": s.index_queue}
    course = str(uuid.uuid4())
    assert runtime.course_id_of((), {"course_id": course}) == uuid.UUID(course)
    for args, kwargs in [((course,), {}), ((), {"course_id": course.upper()}), ((), {"course_id": course, "x": 1}),
                         ((), {"course_id": 5}), ((), {"job_id": course})]:  # fmt: skip
        assert runtime.course_id_of(args, kwargs) is None


def test_the_index_worker_needs_the_token_while_extraction_is_on():
    with pytest.raises(runtime.PreflightError, match="TOPIC_EXTRACTION_ENABLED"):
        runtime.check_ai_settings(settings(), {"AI_SERVICE_URL": "http://ai.test"})
    runtime.check_ai_settings(settings(), {"AI_SERVICE_URL": "http://ai.test", "AI_SERVICE_TOKEN": TOKEN})


def test_extraction_calls_are_a_usage_feature():
    assert usage.FEATURES[protocol.EXTRACT_PATH] == "topics"
    assert protocol.CAPABILITIES_PATH not in usage.FEATURES  # probes are never recorded


def test_the_reply_is_never_mutated_by_verification():
    body = a_response()
    snapshot = copy.deepcopy(body)
    protocol.verify_response(a_request(), body)
    assert body == snapshot
