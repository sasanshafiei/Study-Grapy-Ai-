"""The model_ranked/1 adapter without infrastructure: request building, bounds, pseudonyms, the client's probe
and transport, and the all-or-nothing reply check (decision 0003, D5). No socket, no database."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone

import anyio
import pytest

from app.config import Settings
from app.dashboard.materials import Material
from app.dashboard.recommendations import TopicEvidence
from app.mastery.pins import pins_of
from app.recommendations import adapter, protocol
from app.recommendations.client import AiRecommendationClient, Capabilities, validate_capabilities
from tests.m8_support import PINS, TOKEN
from tests.recommendation_support import FakeRanker

USER, COURSE = uuid.UUID(int=1), uuid.UUID(int=2)
CAPS = Capabilities(True, None, 6, 500, 300)
NOW = datetime(2026, 12, 5, 9, tzinfo=timezone.utc)


def settings(**overrides) -> Settings:
    return Settings(**{**PINS, "ai_service_token": TOKEN, "ai_service_url": "http://ai.test",
                       "ai_recommendations_enabled": True, **overrides})  # fmt: skip


def topic(n: int, name: str, attempts: int = 0, window: int = 0, correct: int = 0) -> TopicEvidence:
    ids = tuple(uuid.UUID(int=1000 * n + i) for i in range(window))
    return TopicEvidence(uuid.UUID(int=100 + n), name, attempts, window, correct, ids, NOW if attempts else None)


def doc(n: int, origin: str = "class", chunks: int = 1) -> Material:
    if origin == "external":
        return Material(uuid.UUID(int=500 + n), f"Page {n}", "external", chunks, "https://en.wikipedia.org/wiki/X",
                        "CC BY-SA 4.0", "wikipedia")  # fmt: skip
    return Material(uuid.UUID(int=500 + n), f"Lecture {n}.pdf", "class", chunks)


def prediction(mastery: float, through: int, review: str | None = None) -> dict:
    return {"kind": "model", "mastery": mastery, "model": {"name": "studygraph-bkt", "version": "1.0.1-assist09"},
            "through_seq": through, "pending_events": 0, "stale": False, "received_at": "2026-12-05T09:00:00Z",
            "next_review_at": review}  # fmt: skip


def ranking(topics, predictions=None, class_docs=None, external_docs=None, quiz=True) -> adapter.RankingInput:
    return adapter.RankingInput(USER, COURSE, tuple(topics), predictions or {}, class_docs or {}, external_docs or {},
                                quiz)  # fmt: skip


@pytest.fixture
def world():
    weak = topic(1, "Kinetics", attempts=5, window=5, correct=1)
    strong = topic(2, "Gases", attempts=10, window=10, correct=9)
    fresh = topic(3, "Acids", attempts=0)
    bare = topic(4, "Nuclear", attempts=0)  # no material: never a candidate
    return ranking(
        [weak, strong, fresh, bare],
        predictions={weak.topic_id: prediction(0.3, 5, "2026-12-06T09:00:00Z")},
        class_docs={weak.topic_id: doc(1), fresh.topic_id: doc(3, chunks=4)},
        external_docs={weak.topic_id: doc(2, "external")},
    )


# --- request ----------------------------------------------------------------------------------------------------


def test_request_carries_only_authorized_candidates_and_own_evidence(world):
    request = adapter.build_request(world, pins_of(settings()), CAPS)
    body = request.body
    protocol.validate_request(body)  # the AI side's own request rules
    assert [(c["type"], c["topic_id"], c.get("document_id")) for c in body["candidates"]] == [
        ("review_topic", str(uuid.UUID(int=101)), None),
        ("class_material", str(uuid.UUID(int=101)), str(uuid.UUID(int=501))),
        ("practice_quiz", str(uuid.UUID(int=101)), None),
        ("external_resource", str(uuid.UUID(int=101)), str(uuid.UUID(int=502))),
        ("review_topic", str(uuid.UUID(int=102)), None),
        ("practice_quiz", str(uuid.UUID(int=102)), None),
        ("class_material", str(uuid.UUID(int=103)), str(uuid.UUID(int=503))),
        ("practice_quiz", str(uuid.UUID(int=103)), None),
    ]
    assert [(e["kind"], e["topic_id"]) for e in body["evidence"]] == [
        ("recent_window", str(uuid.UUID(int=101))), ("prediction", str(uuid.UUID(int=101))),
        ("recent_window", str(uuid.UUID(int=102))),
    ]  # fmt: skip
    window = {"evidence_id": "e1", "kind": "recent_window", "topic_id": str(uuid.UUID(int=101)), "window": 5, "correct": 1}
    assert body["evidence"][0] == window
    assert body["evidence"][1]["next_review_at"] == "2026-12-06T09:00:00Z" and body["evidence"][1]["through_seq"] == 5
    p = pins_of(settings())
    assert (body["learner_ref"], body["course_ref"]) == (p.learner_ref(USER, COURSE), p.course_ref(COURSE))
    raw = adapter.encode(body).decode()
    for secret in (str(USER), str(COURSE), str(uuid.UUID(int=1000))):  # user, course, an attempt id
        assert secret not in raw
    assert "Lecture" not in raw and "https://" not in raw and "Kinetics" not in raw  # no titles, URLs or names


def test_without_a_quiz_or_material_there_is_no_such_candidate(world):
    inp = ranking(world.topics, class_docs=world.class_docs, quiz=False)
    body = adapter.build_request(inp, pins_of(settings()), CAPS).body
    assert "practice_quiz" not in {c["type"] for c in body["candidates"]}
    assert "external_resource" not in {c["type"] for c in body["candidates"]}
    assert str(uuid.UUID(int=104)) not in json.dumps(body)  # unpractised, no material: rule_based/1 never shows it


def test_limits_take_whole_topics_in_a_fixed_order_and_respect_the_provider():
    topics = [topic(i, f"T{i:03d}", attempts=3, window=3, correct=i % 4) for i in range(1, 201)]
    preds = {t.topic_id: prediction(0.5, 3) for t in topics}
    docs = {t.topic_id: doc(i) for i, t in enumerate(topics)}
    inp = ranking(topics, preds, docs, {t.topic_id: doc(1000 + i, "external") for i, t in enumerate(topics)})
    body = adapter.build_request(inp, pins_of(settings()), CAPS).body
    assert len(body["candidates"]) == 300 and len(body["evidence"]) == 150  # 75 topics x 4 candidates, x 2 evidence
    protocol.validate_request(body)
    assert adapter.build_request(inp, pins_of(settings()), CAPS).body["candidates"] == body["candidates"]  # same order
    first = {c["topic_id"] for c in body["candidates"]}
    weakest = sorted(topics, key=lambda t: (t.recent_correct / 3, t.name))[:75]
    assert first == {str(t.topic_id) for t in weakest}
    small = adapter.build_request(inp, pins_of(settings()), Capabilities(True, None, 3, 7, 10)).body
    assert small["max_items"] == 3 and len(small["candidates"]) <= 10 and len(small["evidence"]) <= 7
    with pytest.raises(adapter.Fallback, match="request_too_large"):
        adapter.encode({"x": "y" * adapter.MAX_REQUEST_BYTES})


# --- reply ------------------------------------------------------------------------------------------------------


def _reply(request):
    return FakeRanker().response(request.body)


def test_a_valid_reply_renders_only_core_data(world):
    request = adapter.build_request(world, pins_of(settings()), CAPS)
    reply = _reply(request)
    items = adapter.check_reply(request, reply)
    result = adapter.render(request, items, set(request.candidates))
    assert result["basis"] == "model_ranked/1" and len(result["items"]) == 6
    first = result["items"][0]
    assert first["reason"] == {"code": "low_recent_accuracy", "text": "4 of your last 5 answers in Kinetics were incorrect.",
                               "evidence": {"window": 5, "correct": 1,
                                            "attempt_ids": [str(uuid.UUID(int=1000 + i)) for i in range(5)]}}  # fmt: skip
    assert first["evidence_strength"] == "moderate" and first["basis"] == "model_ranked/1"
    external = next(i for i in result["items"] if i["type"] == "external_resource")
    assert external["target"] == {"kind": "document", "document_id": str(uuid.UUID(int=502)), "title": "Page 2",
                                  "origin": "external", "url": "https://en.wikipedia.org/wiki/X",
                                  "licence": "CC BY-SA 4.0", "provider": "wikipedia"}  # fmt: skip
    acids = [i for i in result["items"] if i["topic_name"] == "Acids"]
    assert all(i["reason"]["code"] == "not_practised" and i["evidence_strength"] == "none" for i in acids)
    hidden = adapter.render(request, items, set(request.candidates) - {items[0]["candidate_id"]})
    assert [i["type"] for i in hidden["items"]] == [i["type"] for i in result["items"][1:]]  # withdrawn: dropped
    with pytest.raises(adapter.Fallback, match="candidates_withdrawn"):
        adapter.render(request, items, set())
    assert adapter.render(request, [], set()) == {"basis": "model_ranked/1", "items": [], "empty_reason": "no_rule_matched"}


def _set(path, value):
    def change(reply):
        parent = reply
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = value

    return change


INVALID = {
    "mock": _set(["mock"], True),
    "mock_string": _set(["mock"], "false"),
    "model_name": _set(["model", "name"], "other-rank"),
    "model_version": _set(["model", "version"], "0.2.0"),
    "request_id": _set(["request_id"], str(uuid.UUID(int=9))),
    "protocol": _set(["protocol"], "studygraph.recommendations/2"),
    "extra_key": _set(["explanation"], "trust me"),
    "item_url": _set(["items", 0, "url"], "https://evil.example"),
    "unknown_candidate": _set(["items", 0, "candidate_id"], "c999"),
    "candidate_newline": _set(["items", 0, "candidate_id"], "c1\n"),
    "duplicate_candidate": lambda r: r["items"].append(copy.deepcopy(r["items"][0])),
    "too_many": lambda r: r["items"].extend({"candidate_id": f"c{i}", "reason_code": "not_practised",
                                             "evidence_ids": []} for i in (7, 8)),  # fmt: skip
    "unknown_reason": _set(["items", 0, "reason_code"], "teacher_said_so"),
    "unknown_evidence": _set(["items", 0, "evidence_ids"], ["e99"]),
    "repeated_evidence": _set(["items", 0, "evidence_ids"], ["e1", "e1"]),
    "foreign_topic_evidence": _set(["items", 0, "evidence_ids"], ["e3"]),  # Gases' window on a Kinetics item
    "wrong_kind": _set(["items", 0, "evidence_ids"], ["e2"]),  # low_recent_accuracy backed by a prediction only
    "review_due_without_date": _set(["items", 4], {"candidate_id": "c5", "reason_code": "review_due",
                                                   "evidence_ids": ["e3"]}),
    "not_practised_with_evidence": _set(["items", 0, "reason_code"], "not_practised"),
    "not_practised_on_practised_topic": _set(["items", 0], {"candidate_id": "c1", "reason_code": "not_practised",
                                                            "evidence_ids": []}),
    "practised_reason_on_fresh_topic": _set(["items", 5], {"candidate_id": "c7", "reason_code": "low_prediction",
                                                           "evidence_ids": ["e2"]}),
    "three_evidence_ids": _set(["items", 0, "evidence_ids"], ["e1", "e2", "e3"]),
    "items_not_list": _set(["items"], {"c1": "low_recent_accuracy"}),
    "not_object": lambda r: r.clear(),
}


@pytest.mark.parametrize("name", sorted(INVALID))
def test_any_violation_rejects_the_whole_reply(world, name):
    request = adapter.build_request(world, pins_of(settings()), CAPS)
    reply = _reply(request)
    adapter.check_reply(request, copy.deepcopy(reply))  # the untouched reply is valid
    INVALID[name](reply)
    with pytest.raises(adapter.Fallback, match="invalid_response"):
        adapter.check_reply(request, reply)
    for wrong in ([], "x", None):
        with pytest.raises(adapter.Fallback):
            adapter.check_reply(request, wrong)


# --- capabilities and transport ------------------------------------------------------------------------------------


def test_only_the_pinned_non_mock_ranker_is_ready():
    fake = FakeRanker()
    assert validate_capabilities(200, fake.capabilities()) == Capabilities(True, None, 6, 500, 300)
    for change, reason in (
        ({"mock": True}, "mock_service"), ({"mock": None}, "mock_service"),
        ({"model": {"name": "studygraph-rank", "version": "0.1.1"}}, "model_mismatch"),
        ({"model": {"name": "other", "version": "0.1.0"}}, "model_mismatch"),
        ({"protocol": "studygraph.mastery/1"}, "protocol_mismatch"),
        ({"max_items": 7}, "capabilities_shape"), ({"max_candidates": 0}, "capabilities_shape"),
        ({"max_evidence": True}, "capabilities_shape"), ({"extra": 1}, "capabilities_shape"),
    ):  # fmt: skip
        assert validate_capabilities(200, {**fake.capabilities(), **change}) == Capabilities(False, reason)
    assert validate_capabilities(503, None).reason == "probe_http_503"


def _client(fake: FakeRanker, **overrides) -> AiRecommendationClient:
    return AiRecommendationClient(settings(**overrides), transport=fake.transport())


def test_client_sends_bearer_and_protocol_and_caches_the_probe():
    fake = FakeRanker()
    client = _client(fake)

    async def run():
        first = await client.capabilities()
        second = await client.capabilities()
        reply = await client.rank(json.dumps({"protocol": "studygraph.recommendations/1", "request_id": str(uuid.UUID(int=7)),
                                              "max_items": 1, "evidence": [], "candidates": []}).encode())  # fmt: skip
        return first, second, reply

    first, second, reply = anyio.run(run)
    assert first.ready and second.ready and fake.probes == 1  # cached
    assert reply["items"] == [] and TOKEN not in repr(client)


@pytest.mark.parametrize("mode", ["timeout", "connect", "http_503", "not_json"])
def test_upstream_failures_are_upstream_errors(mode):
    from app.chat.client import ChatUpstreamError

    client = _client(FakeRanker(mode=mode))
    with pytest.raises(ChatUpstreamError):
        anyio.run(client.rank, b"{}")
