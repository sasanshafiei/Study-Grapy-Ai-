"""M10 reconciliation replay (decision 0005, R2-R3; app/mastery/replay.py, revision 0018).

Disposable database, in-process studygraph.mastery/1 service (tests/m8_support.FakeMastery, no socket).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.mastery import admin, delivery, replay, retention
from app.mastery.pins import pins_of
from tests.m8_support import EPOCH, FakeMastery, graded_attempt
from tests.test_mastery_delivery import cli, cli_environ, email_of, pinned_process  # noqa: F401 (fixture)
from tests.test_mastery_retention import deliver, make_ctx, rows, stream, unenrol

NEW_EPOCH = "5d6c7b8a-1e2f-4a3b-9c8d-7e6f5a4b3c2d"


@pytest.fixture
def setup(world):
    professor = world.user("professor")
    course = world.course(professor)
    topics = [world.topic(course, "Stoichiometry"), world.topic(course, "Kinetics")]
    student, leaver = world.user("student"), world.user("student")
    world.enroll(student, course)
    world.enroll(leaver, course)
    return {"world": world, "engine": world.engine, "course": course, "topics": topics, "student": student.id,
            "leaver": leaver.id, "admin": world.user("admin").id}  # fmt: skip


@pytest.fixture
def fake():
    return FakeMastery()


def attempt(s, topic_index=0, user="student"):
    return graded_attempt(s["engine"], s[user], s["course"], s["topics"][topic_index])


def factory(s):
    return sessionmaker(bind=s["engine"], autoflush=False)


def run_replay(s, epoch=NEW_EPOCH, **kwargs):
    kwargs.setdefault("max_events", 1000)
    return replay.replay(factory(s), uuid.UUID(epoch), kwargs.pop("actor", s["admin"]), "ai_state_lost", **kwargs)


def outbox(s, user="student", generation=None):
    """(generation, origin, status, topic_seq) of a learner's events, sorted (topic ids are random)."""
    found = rows(s["engine"], "SELECT generation, origin, status, topic_seq FROM mastery_outbox WHERE user_id = :u",
                 u=s[user])  # fmt: skip
    return sorted(tuple(r) for r in found if generation is None or r.generation == generation)


def snapshot(s):
    return (rows(s["engine"], "SELECT * FROM mastery_outbox ORDER BY event_id, generation"),
            rows(s["engine"], "SELECT * FROM mastery_streams ORDER BY user_id"),
            rows(s["engine"], "SELECT * FROM mastery_model_state"), rows(s["engine"], "SELECT * FROM mastery_replays"))


def test_a_replay_rebuilds_every_enrolled_learner_for_the_new_epoch(setup, fake):
    s, e = setup, setup["engine"]
    attempt(s, 0)
    attempt(s, 0)
    attempt(s, 1)
    attempt(s, 0, user="leaver")
    old = make_ctx(e, fake)
    assert deliver(s, old) == "completed"
    unenrol_leaver = {**s, "student": s["leaver"]}
    unenrol(unenrol_leaver)

    # R2 step 3: the AI service now runs the new epoch (with no state). Step 4: CE's replay.
    fake.epoch = NEW_EPOCH
    result = run_replay(s)
    assert result == replay.ReplayResult("replayed", generation=1, streams=1, events=3, skipped_streams=1)
    assert outbox(s) == [(0, "trigger", "delivered", 1), (0, "trigger", "delivered", 1), (0, "trigger", "delivered", 2),
                         (1, "replay", "pending", 1), (1, "replay", "pending", 1), (1, "replay", "pending", 2)]  # fmt: skip
    assert outbox(s, "leaver") == [(0, "trigger", "pending", 1)]  # left the course: nothing replayed
    record = rows(e, "SELECT * FROM mastery_replays")[0]
    assert (str(record.epoch), record.actor_id, record.reason) == (NEW_EPOCH, s["admin"], "ai_state_lost")
    assert rows(e, "SELECT status, state_epoch FROM mastery_model_state")[0] == ("unknown", None)
    assert stream(e, s["student"]).state == "ready"

    # A process still pinned to the old epoch claims nothing.
    claim = delivery.claim(factory(s), s["student"], s["course"], old.settings, pins_of(old.settings), 100)
    assert claim == delivery.NoClaim("model_blocked")
    assert admin.clear_model_block(factory(s), s["admin"], "pins_fixed", pins=pins_of(old.settings)) == "pin_conflict"

    # R2 step 5-6: pinned to the new epoch, the replayed events are delivered from topic_seq 1.
    new = make_ctx(e, fake, mastery_state_epoch=NEW_EPOCH)
    assert deliver(s, new) == "completed"
    new_epoch_events = sum(len(v) for k, v in fake.applied.items() if k[0] == NEW_EPOCH)
    delivered = rows(e, "SELECT count(*) AS n FROM mastery_outbox WHERE generation = 1 AND status = 'delivered'")[0].n
    assert new_epoch_events == delivered == 3
    scores = rows(e, "SELECT topic_id, model_epoch, through_seq FROM mastery_scores WHERE user_id = :u "
                     "ORDER BY through_seq", u=s["student"])  # fmt: skip
    assert [(str(r.model_epoch), r.through_seq) for r in scores] == [(NEW_EPOCH, 1), (NEW_EPOCH, 2)]
    assert admin.clear_model_block(factory(s), s["admin"], "pins_fixed", pins=pins_of(new.settings)) == "not_blocked"

    # New attempts join the new generation and continue its numbering.
    attempt(s, 1)
    assert [r for r in outbox(s, generation=1) if r[1] == "trigger"] == [(1, "trigger", "pending", 2)]
    assert deliver(s, new) == "completed"


def test_a_replay_refuses_and_changes_nothing(setup, fake):
    s = setup
    attempt(s, 0)
    attempt(s, 1)
    ctx = make_ctx(s["engine"], fake)
    assert deliver(s, ctx) == "completed"
    attempt(s, 0)
    before = snapshot(s)

    assert run_replay(s, actor=s["student"]).outcome == "not_allowed"
    assert run_replay(s, epoch=EPOCH).outcome == "epoch_used"  # predictions exist under it
    assert run_replay(s, max_events=2) == replay.ReplayResult("too_many_events", 1, 1, 3, 0)
    assert run_replay(s, dry_run=True) == replay.ReplayResult("dry_run", 1, 1, 3, 0)
    claim = delivery.claim(ctx.session_factory, s["student"], s["course"], ctx.settings, pins_of(ctx.settings), 100)
    assert isinstance(claim, delivery.Claim)  # a batch is in flight
    in_flight = snapshot(s)
    assert run_replay(s).outcome == "delivering"
    assert snapshot(s) == in_flight and in_flight[3] == before[3] == []
    with pytest.raises(ValueError):
        run_replay(s, max_events=0)


def test_an_open_batch_of_the_old_epoch_is_kept_and_left_behind(setup, fake):
    s, e = setup, setup["engine"]
    attempt(s, 0)
    attempt(s, 0)
    fake.mode = "http_500"
    assert deliver(s, make_ctx(e, fake)) == "retry"
    held = stream(e, s["student"])
    assert held.batch_id is not None and held.failure_count == 1

    fake.mode, fake.epoch = "ok", NEW_EPOCH
    assert run_replay(s).outcome == "replayed"
    st = stream(e, s["student"])
    assert (st.state, st.batch_id, st.batch_epoch, st.failure_count) == ("ready", None, None, 0)
    old_batch = rows(e, "SELECT status, batch_id FROM mastery_outbox WHERE generation = 0")
    assert {(r.status, r.batch_id) for r in old_batch} == {("batched", held.batch_id)}  # not rewritten
    assert deliver(s, make_ctx(e, fake, mastery_state_epoch=NEW_EPOCH)) == "completed"


def test_a_learner_who_enrolled_again_after_a_deletion_is_rebuilt(setup, fake):
    s, e = setup, setup["engine"]
    attempt(s, 0)
    ctx = make_ctx(e, fake)
    assert deliver(s, ctx) == "completed"
    unenrol(s)
    retention.mark_departed(ctx.session_factory, 10)
    assert deliver(s, ctx) == "deleted"
    s["world"].enroll(type("U", (), {"id": s["student"]})(), s["course"])
    attempt(s, 0)
    assert stream(e, s["student"]).state == "deleted"

    fake.epoch = NEW_EPOCH
    assert run_replay(s).streams == 1
    st = stream(e, s["student"])
    assert (st.state, st.ai_state_deleted_at) == ("ready", None)
    assert deliver(s, make_ctx(e, fake, mastery_state_epoch=NEW_EPOCH)) == "completed"
    assert outbox(s, generation=1) == [(1, "replay", "delivered", 1), (1, "replay", "delivered", 2)]


def test_replay_records_and_event_generations_are_immutable(setup):
    s, e = setup, setup["engine"]
    attempt(s, 0)
    assert run_replay(s).outcome == "replayed"
    for sql in ("UPDATE mastery_replays SET reason = 'other'", "DELETE FROM mastery_replays",
                "UPDATE mastery_outbox SET generation = 7 WHERE generation = 1"):  # fmt: skip
        with pytest.raises(DBAPIError):
            with e.begin() as c:
                c.execute(text(sql))
    assert run_replay(s).outcome == "epoch_used"
    assert run_replay(s, epoch="6e7d8c9b-2f3a-4b5c-8d9e-0f1a2b3c4d5e").generation == 2
    assert [r.generation for r in rows(e, "SELECT generation FROM mastery_outbox WHERE user_id = :u "
                                          "ORDER BY generation", u=s["student"])] == [0, 1, 2]  # fmt: skip


def test_operator_cli_replay(setup, cli_environ, monkeypatch, capsys):  # noqa: F811
    s = setup
    attempt(s, 0)
    pinned_process(monkeypatch)
    actor = email_of(s["engine"], s["admin"])
    base = ["--actor-email", actor, "--epoch", NEW_EPOCH, "--reason", "ai_state_lost"]
    code, out, _ = cli(cli_environ, "replay", *base, "--max-events", "10", "--dry-run", capsys=capsys)
    assert code == 0 and "dry run" in out and "1 events for 1 enrolled" in out
    assert rows(s["engine"], "SELECT count(*) AS n FROM mastery_replays")[0].n == 0
    code, _, err = cli(cli_environ, "replay", "--actor-email", actor, "--epoch", NEW_EPOCH.upper(),
                       "--reason", "ai_state_lost", "--max-events", "10", capsys=capsys)  # fmt: skip
    assert code == 1 and "lower-case canonical UUID" in err
    code, out, _ = cli(cli_environ, "replay", *base, "--max-events", "10", capsys=capsys)
    assert code == 0 and "replayed, generation 1" in out
    assert str(s["student"]) not in out and actor not in out
    code, out, _ = cli(cli_environ, "status", capsys=capsys)
    assert code == 0 and f"outbox generation 1: replayed for epoch {NEW_EPOCH}; NOT the pinned epoch" in out
    assert "earlier generations 1 rows" in out
