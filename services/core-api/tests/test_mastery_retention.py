"""D9 (decision 0003): a learner who leaves a course has their AI mastery state deleted (app/mastery/retention.py).

Disposable database, in-process studygraph.mastery/1 service (tests/m8_support.FakeMastery, no socket).
"""

from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.dashboard import student as dashboard
from app.mastery import admin, delivery, retention, runner
from app.mastery.client import AiMasteryClient
from app.mastery.pins import pins_of
from app.mastery.protocol import ProtocolViolation
from tests.m8_support import PINS, TOKEN, FakeMastery, graded_attempt


@pytest.fixture
def setup(world):
    professor = world.user("professor")
    course = world.course(professor)
    topics = [world.topic(course, "Stoichiometry"), world.topic(course, "Kinetics")]
    student = world.user("student")
    world.enroll(student, course)
    admin_user = world.user("admin")
    return {"world": world, "engine": world.engine, "course": course, "topics": topics, "student": student.id,
            "admin": admin_user.id}  # fmt: skip


@pytest.fixture
def fake():
    return FakeMastery()


def make_ctx(engine, fake: FakeMastery, **overrides) -> runner.MasteryContext:
    settings = Settings(
        **{**PINS, "mastery_delivery_enabled": True, "ai_service_token": SecretStr(TOKEN),
           "ai_service_url": "http://ai.test:8000", "mastery_capabilities_cache_seconds": 0, **overrides}
    )  # fmt: skip
    return runner.MasteryContext(
        sessionmaker(bind=engine, autoflush=False), settings, AiMasteryClient(settings, transport=fake.transport())
    )


class Publisher:
    def __init__(self):
        self.sent = []

    def mastery_queue_depth(self) -> int:
        return 0

    def publish_mastery(self, user_id, course_id):
        self.sent.append((user_id, course_id))


def rows(engine, sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).all()


def stream(engine, user):
    return rows(engine, "SELECT * FROM mastery_streams WHERE user_id = :u", u=user)[0]


def attempt(s, topic_index=0):
    return graded_attempt(s["engine"], s["student"], s["course"], s["topics"][topic_index])


def deliver(s, ctx):
    return runner.deliver_stream(s["student"], s["course"], ctx)


def unenrol(s):
    with s["engine"].begin() as c:
        c.execute(text("DELETE FROM enrollments WHERE user_id = :u AND course_id = :c"), {"u": s["student"], "c": s["course"]})


def make_due(engine, user):
    with engine.begin() as c:
        c.execute(text("UPDATE mastery_streams SET next_attempt_at = now() - interval '1 second', "
                       "last_dispatched_at = NULL WHERE user_id = :u"), {"u": user})  # fmt: skip


def test_a_learner_who_leaves_has_their_ai_state_deleted_once_and_for_good(setup, fake):
    e = setup["engine"]
    attempt(setup, 0)
    attempt(setup, 1)
    ctx = make_ctx(e, fake)
    assert deliver(setup, ctx) == "completed" and len(fake.applied) == 2
    attempt(setup, 0)  # still pending when the learner leaves
    unenrol(setup)

    result = runner.maintain(ctx.session_factory, publisher := Publisher(), ctx.settings)
    assert result.departed == 1 and publisher.sent == [(setup["student"], setup["course"])]
    st = stream(e, setup["student"])
    assert (st.state, st.ai_state_deleted_at, st.batch_id) == ("deleting", None, None)

    assert deliver(setup, ctx) == "deleted"
    request = fake.deletions[0]
    pins = pins_of(ctx.settings)
    assert request == retention.build_delete_request(setup["student"], setup["course"], pins,
                                                     uuid.UUID(request["request_id"]))  # fmt: skip
    assert str(setup["student"]) not in str(request) and str(setup["course"]) not in str(request)
    assert fake.applied == {} and len(fake.requests) == 1  # nothing else was sent: the pending event stays
    st = stream(e, setup["student"])
    assert (st.state, st.last_error_code, st.failure_count) == ("deleted", None, 0) and st.ai_state_deleted_at
    outbox = rows(e, "SELECT status FROM mastery_outbox WHERE user_id = :u ORDER BY created_at", u=setup["student"])
    assert [r.status for r in outbox] == ["delivered", "delivered", "pending"]  # history kept as it was

    # Terminal: never dispatched, claimed, resumed, marked again or retried by an operator.
    assert runner.maintain(ctx.session_factory, Publisher(), ctx.settings).departed == 0
    assert runner.dispatch(ctx.session_factory, Publisher(), ctx.settings) == (0, 0, None)
    assert deliver(setup, ctx) == "not_due" and len(fake.deletions) == 1
    assert admin.retry_stream(ctx.session_factory, setup["student"], setup["course"], setup["admin"],
                              "operator_check") == "not_blocked"  # fmt: skip


def test_re_enrolment_after_a_deletion_keeps_the_stream_deleted_and_hides_predictions(setup, fake):
    e = setup["engine"]
    attempt(setup, 0)
    ctx = make_ctx(e, fake)
    assert deliver(setup, ctx) == "completed"

    def shown():
        with ctx.session_factory() as session:
            as_of: datetime = session.execute(text("SELECT now()")).scalar_one()
            result = dashboard._predictions(session, {"u": setup["student"], "c": setup["course"]}, ctx.settings,
                                            as_of, {setup["topics"][0]: 1})  # fmt: skip
            session.rollback()
        return result

    assert set(shown()) == {setup["topics"][0]}
    unenrol(setup)
    retention.mark_departed(ctx.session_factory, 10)
    assert shown() == {}  # already while the deletion is pending
    assert deliver(setup, ctx) == "deleted"
    setup["world"].enroll(type("U", (), {"id": setup["student"]})(), setup["course"])
    attempt(setup, 0)  # continues the old numbering: sending it would be reported as lost state
    assert delivery.resume_paused(ctx.session_factory, 10) == 0
    assert runner.dispatch(ctx.session_factory, Publisher(), ctx.settings) == (0, 0, None)
    assert deliver(setup, ctx) == "not_due" and len(fake.requests) == 1
    assert stream(e, setup["student"]).state == "deleted" and shown() == {}


@pytest.mark.parametrize("mode", ["timeout", "http_409", "http_500", "mock", "wrong_learner", "negative"])
def test_a_failed_deletion_is_retried_with_backoff_until_confirmed(setup, fake, mode):
    e = setup["engine"]
    attempt(setup, 0)
    ctx = make_ctx(e, fake)
    assert deliver(setup, ctx) == "completed"
    unenrol(setup)
    retention.mark_departed(ctx.session_factory, 10)
    if mode == "mock":
        fake.delete_tamper = lambda body: {**body, "mock": True}
    elif mode == "wrong_learner":
        fake.delete_tamper = lambda body: {**body, "learner_ref": "c" * 64}
    elif mode == "negative":
        fake.delete_tamper = lambda body: {**body, "deleted_events": -1}
    else:
        fake.delete_mode = mode
    for failures in (1, 2):
        assert deliver(setup, ctx) == "deletion_retry"
        st = stream(e, setup["student"])
        assert (st.state, st.failure_count, st.ai_state_deleted_at) == ("deleting", failures, None)
        assert st.last_error_code.startswith(("upstream_", "protocol_"))
        assert deliver(setup, ctx) == "not_due"  # backoff
        make_due(e, setup["student"])
    # Never given up, whatever MASTERY_MAX_FAILURES says: retention must happen eventually.
    for _ in range(ctx.settings.mastery_max_failures):
        assert deliver(setup, ctx) == "deletion_retry"
        make_due(e, setup["student"])
    assert stream(e, setup["student"]).state == "deleting"
    fake.delete_mode, fake.delete_tamper = "ok", None
    assert deliver(setup, ctx) == "deleted"
    st = stream(e, setup["student"])
    assert (st.state, st.failure_count, st.last_error_code) == ("deleted", 0, None)
    assert len({d["request_id"] for d in fake.deletions}) == len(fake.deletions)  # a fresh request id per attempt


def test_a_stream_is_marked_only_when_no_batch_can_be_in_flight(setup, fake):
    e = setup["engine"]
    attempt(setup, 0)
    ctx = make_ctx(e, fake)
    claim = delivery.claim(ctx.session_factory, setup["student"], setup["course"], ctx.settings,
                           pins_of(ctx.settings), 100)  # fmt: skip
    assert isinstance(claim, delivery.Claim)
    unenrol(setup)
    assert retention.mark_departed(ctx.session_factory, 10) == 0  # delivering: left alone
    assert stream(e, setup["student"]).state == "delivering"
    assert delivery.pause(ctx.session_factory, claim) == "paused"  # the claim ends: access is gone
    assert retention.mark_departed(ctx.session_factory, 10) == 1
    st = stream(e, setup["student"])
    assert (st.state, st.batch_id) == ("deleting", claim.batch_id)  # the unsent batch is kept, never sent
    assert deliver(setup, ctx) == "deleted" and fake.requests == []
    assert {r.status for r in rows(e, "SELECT status FROM mastery_outbox WHERE user_id = :u", u=setup["student"])} == {
        "batched"}


def test_departure_means_no_student_enrollment_not_a_deactivated_account(setup, fake):
    e = setup["engine"]
    attempt(setup, 0)
    ctx = make_ctx(e, fake)
    with e.begin() as c:
        c.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": setup["student"]})
    assert deliver(setup, ctx) == "paused"
    assert retention.mark_departed(ctx.session_factory, 10) == 0
    assert stream(e, setup["student"]).state == "paused"
    with e.begin() as c:  # enrolled under another role only: no longer a student of the course
        c.execute(text("UPDATE enrollments SET role = 'ta' WHERE user_id = :u AND course_id = :c"),
                  {"u": setup["student"], "c": setup["course"]})  # fmt: skip
    if rows(e, "SELECT 1 FROM enrollments WHERE user_id = :u AND role = 'ta'", u=setup["student"]):
        assert retention.mark_departed(ctx.session_factory, 10) == 1


def test_deletion_waits_for_a_compatible_model_and_enabled_delivery(setup, fake):
    e = setup["engine"]
    attempt(setup, 0)
    unenrol(setup)
    off = make_ctx(e, fake, mastery_delivery_enabled=False)
    assert runner.maintain(off.session_factory, Publisher(), off.settings).departed == 1  # marking needs no AI
    assert deliver(setup, off) == "disabled" and fake.deletions == []
    fake.model = {"name": "ai2-bkt", "version": "9.9.9"}
    ctx = make_ctx(e, fake)
    assert deliver(setup, ctx) == "probe_incompatible" and fake.deletions == []
    assert runner.dispatch(ctx.session_factory, Publisher(), ctx.settings)[2] == "model_blocked"
    assert stream(e, setup["student"]).state == "deleting"


def test_the_database_keeps_the_deletion_record_consistent(setup, fake):
    attempt(setup, 0)
    with pytest.raises(IntegrityError, match="mastery_streams_deletion_check"):
        with setup["engine"].begin() as c:
            c.execute(text("UPDATE mastery_streams SET state = 'deleted' WHERE user_id = :u"), {"u": setup["student"]})
    with pytest.raises(IntegrityError, match="mastery_streams_deletion_check"):
        with setup["engine"].begin() as c:
            c.execute(text("UPDATE mastery_streams SET ai_state_deleted_at = now() WHERE user_id = :u"),
                      {"u": setup["student"]})  # fmt: skip
    with pytest.raises(IntegrityError, match="mastery_streams_state_check"):
        with setup["engine"].begin() as c:
            c.execute(text("UPDATE mastery_streams SET state = 'forgotten' WHERE user_id = :u"), {"u": setup["student"]})


def test_the_answer_must_confirm_exactly_this_deletion():
    request = {"protocol": "studygraph.mastery/1", "request_id": str(uuid.UUID(int=1)), "state_epoch": PINS[
        "mastery_state_epoch"], "course_ref": "a" * 64, "learner_ref": "b" * 64}  # fmt: skip
    good = {**request, "mock": False, "deleted_topics": 2, "deleted_events": 7}
    assert retention.validate_delete(good, request) == (2, 7)
    assert retention.validate_delete({**good, "deleted_topics": 0, "deleted_events": 0}, request) == (0, 0)
    for change, code in (
        ({"mock": True}, "mock_response"), ({"mock": "false"}, "mock_malformed"),
        ({"request_id": str(uuid.UUID(int=2))}, "request_id_mismatch"), ({"course_ref": "c" * 64}, "course_ref_mismatch"),
        ({"learner_ref": "c" * 64}, "learner_ref_mismatch"), ({"state_epoch": str(uuid.UUID(int=3))}, "state_epoch_mismatch"),
        ({"protocol": "studygraph.mastery/2"}, "protocol_mismatch"), ({"deleted_events": -1}, "deleted_counts"),
        ({"deleted_topics": True}, "deleted_counts"), ({"deleted_events": 1.0}, "deleted_counts"),
        ({"extra": 1}, "delete_response_shape"),
    ):  # fmt: skip
        with pytest.raises(ProtocolViolation) as caught:
            retention.validate_delete({**good, **change}, request)
        assert caught.value.reason == code, change
    with pytest.raises(ProtocolViolation):
        retention.validate_delete([], request)
