"""model_ranked/1 on the disposable database (decision 0003, D5): the dashboard builds authorized candidates and
the caller's own evidence, accepts only a valid reply from the pinned ranker, re-checks visibility, renders from
core-api's records, and serves rule_based/1 whenever anything is off. The AI side is tests/recommendation_support's
FakeRanker on an httpx.MockTransport; AI-2's real ranker is exercised in contracts/tests and in the rehearsal."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from app.config import Settings
from app.mastery.pins import pins_of
from app.recommendations.client import AiRecommendationClient
from tests.m8_support import PINS, TOKEN, graded_attempt, legacy_attempt
from tests.recommendation_support import FakeRanker
from tests.test_dashboard_api import _confirm_model, _external, _link, _store_prediction, dash

ENABLED = {**PINS, "ai_service_token": SecretStr(TOKEN), "ai_service_url": "http://ai.test",
           "ai_recommendations_enabled": True}  # fmt: skip


@pytest.fixture
def course_setup(world):
    """As in test_dashboard_api: a course with two topics, another course with one, one enrolled student."""
    professor = world.user("professor")
    course, other_course = world.course(professor, code="CHEM 101"), world.course(professor)
    topics = [world.topic(course, "Kinetics"), world.topic(course, "Stoichiometry")]
    learner = world.user("student")
    world.enroll(learner, course)
    world.enroll(learner, other_course)
    return {"world": world, "engine": world.engine, "professor": professor, "course": course, "other_course": other_course,
            "topics": topics, "other_topic": world.topic(other_course, "Elsewhere"), "student": learner}  # fmt: skip


@pytest.fixture
def ranked(make_api, course_setup):
    def build(fake: FakeRanker | None = None, user=None, **overrides):
        harness = make_api(settings_overrides={**ENABLED, **overrides})
        if fake is not None:
            harness.app.state.recommendation_client = AiRecommendationClient(harness.settings, transport=fake.transport())
        return harness.as_user(user or course_setup["student"]).client

    return build


@pytest.fixture
def material(course_setup, world):
    """Kinetics practised and weak (1 of 3) with a class lecture and an external page; Stoichiometry unpractised
    with a lecture; plus material that must never appear: a stale document and another course's document."""
    s = course_setup
    e, u, (kinetics, stoich) = s["engine"], s["student"].id, s["topics"]
    for correct in (False, False, True):
        graded_attempt(e, u, s["course"], kinetics, correct=correct)
    lecture = world.document(s["course"], status="indexed", title="Lecture 4.pdf")
    _link(world, e, lecture, s["course"], kinetics)
    intro = world.document(s["course"], status="indexed", title="Lecture 1.pdf")
    _link(world, e, intro, s["course"], stoich)
    stale = world.document(s["course"], status="stale", title="Old notes.pdf")
    _link(world, e, stale, s["course"], kinetics)
    foreign = world.document(s["other_course"], status="indexed", title="Other course.pdf")
    _link(world, e, foreign, s["other_course"], s["other_topic"])
    external, _ = _external(world, e, s["course"], kinetics)
    return {"lecture": lecture, "intro": intro, "stale": stale, "foreign": foreign, "external": external}


def recs(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()["recommendations"]


# --- off by default / unchanged ---------------------------------------------------------------------------------------


def test_disabled_keeps_rule_based_unchanged_and_never_calls_the_ai(make_api, course_setup, material):
    s = course_setup
    plain = make_api(settings_overrides={**PINS, "ai_service_token": SecretStr(TOKEN)})
    fake = FakeRanker()
    plain.app.state.recommendation_client = AiRecommendationClient(plain.settings, transport=fake.transport())
    assert plain.app.state.settings.ai_recommendations_enabled is False
    body = recs(dash(plain.as_user(s["student"]).client, s["course"]))
    assert body["basis"] == "rule_based/1" and {i["basis"] for i in body["items"]} == {"rule_based/1"}
    assert [i["type"] for i in body["items"]] == ["review_topic", "class_material", "external_resource", "class_material"]
    assert fake.probes == 0 and fake.requests == []
    default = make_api().as_user(s["student"]).client
    assert recs(dash(default, s["course"])) == body  # defaults: identical rule_based/1 output


# --- model_ranked/1 ---------------------------------------------------------------------------------------------------


def test_a_valid_ranking_is_rendered_from_core_records(ranked, course_setup, material, world):
    s = course_setup
    peer = world.user("student")
    world.enroll(peer, s["course"])
    graded_attempt(s["engine"], peer.id, s["course"], s["topics"][0], correct=True)  # another student's attempt
    graded_attempt(s["engine"], s["student"].id, s["other_course"], s["other_topic"], correct=False)  # other course
    legacy_attempt(s["engine"], s["student"].id, s["course"], s["topics"][0])  # never evidence
    fake = FakeRanker()
    body = recs(dash(ranked(fake, quiz_enabled=True), s["course"]))
    assert body["basis"] == "model_ranked/1" and body["empty_reason"] is None
    assert {i["basis"] for i in body["items"]} == {"model_ranked/1"}
    [request] = fake.requests
    kinetics, stoich = (str(t) for t in s["topics"])
    assert {c["topic_id"] for c in request["candidates"]} == {kinetics, stoich}
    assert {c.get("document_id") for c in request["candidates"]} - {None} == {
        str(material["lecture"]), str(material["intro"]), str(material["external"])
    }  # visible documents of this course only: no stale, foreign or unindexed document
    assert [(e["kind"], e["topic_id"], e.get("window"), e.get("correct")) for e in request["evidence"]] == [
        ("recent_window", kinetics, 3, 1)
    ]  # the caller's own graded attempts of this course only
    p = pins_of(Settings(**PINS))
    assert request["learner_ref"] == p.learner_ref(s["student"].id, s["course"])
    raw = json.dumps(request)
    for leak in (str(s["student"].id), str(s["course"]), "Stem?", "Lecture", "https://", "Kinetics", "@"):
        assert leak not in raw
    by_type = {i["type"]: i for i in body["items"] if i["topic_name"] == "Kinetics"}
    assert set(by_type) == {"review_topic", "class_material", "practice_quiz", "external_resource"}
    assert by_type["class_material"]["target"]["title"] == "Lecture 4.pdf"
    assert by_type["external_resource"]["target"]["url"] == "https://en.wikipedia.org/wiki/Reaction_rate"
    assert by_type["external_resource"]["target"]["licence"] == "CC BY-SA 4.0"
    assert by_type["review_topic"]["reason"]["text"] == "2 of your last 3 answers in Kinetics were incorrect."
    assert by_type["review_topic"]["evidence_strength"] == "limited"
    with s["engine"].connect() as c:
        own = {str(a) for a in c.execute(text("SELECT id FROM attempts WHERE user_id = :u AND course_id = :c AND "
                                              "quiz_item_id IS NOT NULL"), {"u": s["student"].id, "c": s["course"]}).scalars()}
    assert set(by_type["review_topic"]["reason"]["evidence"]["attempt_ids"]) == own
    fresh = [i for i in body["items"] if i["topic_name"] == "Stoichiometry"]
    assert fresh and all(i["reason"]["code"] == "not_practised" and i["evidence_strength"] == "none" for i in fresh)


def test_another_student_and_another_course_get_their_own_requests(ranked, course_setup, material, world):
    s = course_setup
    peer = world.user("student")
    world.enroll(peer, s["course"])
    fake = FakeRanker()
    assert recs(dash(ranked(fake, user=peer), s["course"]))["basis"] == "model_ranked/1"
    [cold] = fake.requests
    assert cold["evidence"] == []  # the first student's answers are not the peer's evidence
    assert cold["learner_ref"] != pins_of(Settings(**PINS)).learner_ref(s["student"].id, s["course"])
    recs(dash(ranked(fake), s["other_course"]))
    other = fake.requests[-1]
    assert other["course_ref"] != cold["course_ref"] and other["evidence"] == []
    assert str(s["topics"][0]) not in json.dumps(other) and str(material["lecture"]) not in json.dumps(other)


def test_only_valid_shown_predictions_are_evidence(ranked, course_setup, material):
    s = course_setup
    p = pins_of(Settings(**PINS))
    _store_prediction(s, p, through=3)
    fake = FakeRanker()
    client = ranked(fake)
    recs(dash(client, s["course"]))
    assert "prediction" not in {e["kind"] for e in fake.requests[-1]["evidence"]}  # model never confirmed
    _confirm_model(s, p)
    recs(dash(client, s["course"]))
    [pred] = [e for e in fake.requests[-1]["evidence"] if e["kind"] == "prediction"]
    assert (pred["mastery"], pred["through_seq"], pred["model_version"]) == (0.7, 3, "1.4.0")
    assert pred["next_review_at"] is not None and pred["topic_id"] == str(s["topics"][0])
    _store_prediction(s, p, through=9)  # covers attempts that do not exist
    recs(dash(client, s["course"]))
    assert "prediction" not in {e["kind"] for e in fake.requests[-1]["evidence"]}
    _store_prediction(s, p, through=3)
    with s["engine"].begin() as c:
        c.execute(text("UPDATE mastery_model_state SET status = 'incompatible', reason = 'ai_state_mismatch'"))
    recs(dash(client, s["course"]))
    assert "prediction" not in {e["kind"] for e in fake.requests[-1]["evidence"]}  # blocked model


# --- fallback to rule_based/1 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("fake", [
    FakeRanker(mock=True),  # the shipped fixture service
    FakeRanker(model={"name": "studygraph-rank", "version": "0.2.0"}),
    FakeRanker(model={"name": "other-rank", "version": "0.1.0"}),
], ids=["fixture", "wrong_version", "wrong_name"])  # fmt: skip
def test_fixture_or_unpinned_providers_are_refused(ranked, course_setup, material, fake):
    body = recs(dash(ranked(fake), course_setup["course"]))
    assert body["basis"] == "rule_based/1" and fake.probes == 1 and fake.requests == []


@pytest.mark.parametrize("mode", ["timeout", "connect", "http_503", "not_json", "slow"])
def test_unavailable_or_slow_providers_fall_back_without_breaking_the_dashboard(ranked, course_setup, material, mode):
    fake = FakeRanker(mode=mode, delay=2.0)
    response = dash(ranked(fake, ai_recommendations_deadline_seconds=0.3), course_setup["course"])
    body = recs(response)
    assert body["basis"] == "rule_based/1" and [i["type"] for i in body["items"]][:2] == ["review_topic", "class_material"]
    assert response.json()["totals"]["attempts"] == 3 and len(fake.requests) == 1


def _first(field, value):
    def change(reply):
        reply["items"][0][field] = value
        return reply

    return change


@pytest.mark.parametrize("tamper", [
    lambda r: {**r, "model": {"name": "studygraph-rank", "version": "0.1.1"}},
    lambda r: {**r, "mock": True},
    lambda r: {**r, "request_id": str(uuid.uuid4())},
    lambda r: {**r, "note": "extra"},
    _first("candidate_id", "c999"),
    lambda r: {**r, "items": r["items"] + r["items"][:1]},
    _first("evidence_ids", ["e42"]),
    _first("reason_code", "because"),
    _first("url", "https://evil.example/phish"),
], ids=["model", "mock", "request_id", "extra_key", "unknown_candidate", "duplicate", "evidence", "reason",
        "url"])  # fmt: skip
def test_invalid_replies_are_rejected_whole(ranked, course_setup, material, tamper):
    fake = FakeRanker(tamper=tamper)
    body = recs(dash(ranked(fake), course_setup["course"]))
    assert body["basis"] == "rule_based/1" and len(fake.requests) == 1
    assert "evil.example" not in json.dumps(body)


def test_missing_configuration_serves_rule_based_without_calling(ranked, course_setup, material):
    s = course_setup
    for overrides in ({"ai_service_token": None}, {"mastery_pseudonym_key": None}, {"mastery_state_epoch": None}):
        fake = FakeRanker()
        assert recs(dash(ranked(fake, **overrides), s["course"]))["basis"] == "rule_based/1"
        assert fake.probes == 0 and fake.requests == []
    assert recs(dash(ranked(None, ai_service_url="not a url"), s["course"]))["basis"] == "rule_based/1"


# --- changes while the AI is ranking ------------------------------------------------------------------------------------


def test_material_withdrawn_or_hidden_during_the_upstream_call_is_dropped(ranked, course_setup, material):
    s = course_setup

    def withdraw(_request):
        with s["engine"].begin() as c:
            c.execute(text("UPDATE documents SET status = 'withdrawn', withdrawn_at = now(), withdrawn_by = :p "
                           "WHERE id = :d"), {"d": material["lecture"], "p": s["professor"].id})  # fmt: skip
            c.execute(text("UPDATE sources SET enabled = false WHERE id = (SELECT source_id FROM documents WHERE id = :d)"),
                      {"d": material["external"]})  # fmt: skip

    fake = FakeRanker(on_request=withdraw)
    body = recs(dash(ranked(fake), s["course"]))
    assert body["basis"] == "model_ranked/1"
    shown = {i["target"].get("document_id") for i in body["items"]}
    assert str(material["lecture"]) not in shown and str(material["external"]) not in shown
    assert any(i["type"] == "review_topic" for i in body["items"])
    assert any(c.get("document_id") == str(material["lecture"]) for c in fake.requests[0]["candidates"])  # was sent


def test_access_lost_during_the_upstream_call_returns_nothing(ranked, course_setup, material):
    s = course_setup

    def unenroll(_request):
        with s["engine"].begin() as c:
            c.execute(text("DELETE FROM enrollments WHERE user_id = :u AND course_id = :c"),
                      {"u": s["student"].id, "c": s["course"]})  # fmt: skip

    response = dash(ranked(FakeRanker(on_request=unenroll)), s["course"])
    assert response.status_code == 404 and "recommendations" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_a_course_without_candidates_does_not_ask_the_ranker(ranked, course_setup):
    fake = FakeRanker()
    body = recs(dash(ranked(fake), course_setup["course"]))
    assert body == {"basis": "rule_based/1", "items": [], "empty_reason": "no_material"} and fake.requests == []


def test_timestamps_and_clock_are_not_needed_for_the_request(ranked, course_setup, material):
    """The request carries counts only: no submitted_at, no attempt id, no answer (minimal data, D5)."""
    fake = FakeRanker()
    recs(dash(ranked(fake), course_setup["course"]))
    raw = json.dumps(fake.requests[0])
    assert str(datetime.now(timezone.utc).date()) not in raw
