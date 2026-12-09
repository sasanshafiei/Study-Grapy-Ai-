"""M10 (decision 0005, R2 step 4 and R3): replaying the mastery outbox for a new state epoch.

Additive, every existing row kept as it is:
- mastery_replays: one row per replay (app/mastery/replay.py), append-only by trigger: the generation it created,
  the new state epoch (unique), the admin who ran it, a reason code and counts (streams rebuilt, events, streams
  skipped because the learner left the course). No learner is named.
- mastery_outbox.generation (integer, default 0): every existing row is generation 0, the outbox before any
  replay. A replay adds one new row per graded attempt of every learner still enrolled, in a new generation, with
  origin 'replay'. Old rows are never rewritten (the M8 guard, which now also keeps the generation immutable).
- The outbox key becomes (event_id, generation) and the per-topic sequence key (user_id, topic_id, topic_seq,
  generation): one event per attempt and generation. The pending index leads with the stream and generation.
- The enqueue trigger writes a new graded attempt into the current generation (the highest in mastery_replays,
  0 when there is none). A replay locks the attempts like revision 0007's backfill, so no attempt commits between
  the copy and the new generation becoming current.

scripts/db_privileges.sql grants the runtime role every table, so the new one needs no new line. Downgrade
refuses while a replay exists: revision 0017 has a single generation.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

# Verbatim copies of app/schema_checks.py (tests/test_migration_0018.py compares them).
ERROR_CODE = "^[a-z][a-z0-9_]{0,39}$"
OUTBOX_ORIGIN_CHECK = "origin IN ('trigger', 'backfill', 'replay')"
OUTBOX_GENERATION_CHECK = "generation >= 0"
MASTERY_REPLAY_CHECK = (
    f"generation >= 1 AND reason ~ '{ERROR_CODE}' AND streams >= 0 AND events >= 0 AND skipped_streams >= 0"
)

# Revision 0007's origin check, restored by the downgrade.
PREVIOUS_OUTBOX_ORIGIN_CHECK = "origin IN ('trigger', 'backfill')"

ENQUEUE = """
CREATE OR REPLACE FUNCTION studygraph_attempts_mastery_outbox() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    -- DO NOTHING never waits for, or locks, an existing stream row; the outbox key below takes only a KEY SHARE lock
    -- on it, which the delivery transactions (FOR NO KEY UPDATE) never block.
    INSERT INTO mastery_streams (user_id, course_id) VALUES (NEW.user_id, NEW.course_id) ON CONFLICT DO NOTHING;
    -- Revision 0018: the current outbox generation (the last M10 replay, 0 before any).
    INSERT INTO mastery_outbox (event_id, user_id, course_id, topic_id, topic_seq, origin, generation)
    VALUES (NEW.id, NEW.user_id, NEW.course_id, NEW.topic_id, NEW.stats_attempts, 'trigger',
            (SELECT coalesce(max(generation), 0) FROM mastery_replays));
    RETURN NULL;
END
$fn$;
"""

PREVIOUS_ENQUEUE = """
CREATE OR REPLACE FUNCTION studygraph_attempts_mastery_outbox() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    -- DO NOTHING never waits for, or locks, an existing stream row; the outbox key below takes only a KEY SHARE lock
    -- on it, which the delivery transactions (FOR NO KEY UPDATE) never block.
    INSERT INTO mastery_streams (user_id, course_id) VALUES (NEW.user_id, NEW.course_id) ON CONFLICT DO NOTHING;
    INSERT INTO mastery_outbox (event_id, user_id, course_id, topic_id, topic_seq, origin)
    VALUES (NEW.id, NEW.user_id, NEW.course_id, NEW.topic_id, NEW.stats_attempts, 'trigger');
    RETURN NULL;
END
$fn$;
"""

_GUARD = """
CREATE OR REPLACE FUNCTION studygraph_mastery_outbox_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF NEW.event_id <> OLD.event_id OR NEW.user_id <> OLD.user_id OR NEW.course_id <> OLD.course_id
       OR NEW.topic_id <> OLD.topic_id OR NEW.topic_seq <> OLD.topic_seq OR NEW.origin <> OLD.origin
       OR NEW.created_at <> OLD.created_at{generation} THEN
        RAISE EXCEPTION 'the identity of a mastery event is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.batch_id IS NOT NULL AND NEW.batch_id IS DISTINCT FROM OLD.batch_id THEN
        RAISE EXCEPTION 'the batch membership of a mastery event is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.batched_at IS NOT NULL AND NEW.batched_at IS DISTINCT FROM OLD.batched_at THEN
        RAISE EXCEPTION 'the batch membership of a mastery event is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'delivered' THEN
        RAISE EXCEPTION 'a delivered mastery event is final' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'pending' AND NEW.status = 'batched')
        OR (OLD.status = 'batched' AND NEW.status IN ('delivered', 'failed'))
        OR (OLD.status = 'failed' AND NEW.status = 'batched')) THEN
        RAISE EXCEPTION 'invalid mastery event transition' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$;
"""
GUARD = _GUARD.replace("{generation}", " OR NEW.generation <> OLD.generation")
PREVIOUS_GUARD = _GUARD.replace("{generation}", "")

REPLAY_GUARD = """
CREATE FUNCTION studygraph_mastery_replay_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION 'a mastery replay record is immutable' USING ERRCODE = 'check_violation';
END
$fn$;
CREATE TRIGGER mastery_replays_guard BEFORE UPDATE OR DELETE ON mastery_replays
    FOR EACH ROW EXECUTE FUNCTION studygraph_mastery_replay_guard();
"""


def upgrade():
    op.create_table(
        "mastery_replays",
        sa.Column("generation", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("epoch", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column("streams", sa.Integer(), nullable=False),
        sa.Column("events", sa.Integer(), nullable=False),
        sa.Column("skipped_streams", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(MASTERY_REPLAY_CHECK, name=op.f("mastery_replays_values_check")),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], name=op.f("mastery_replays_actor_id_fkey")),
        sa.PrimaryKeyConstraint("generation", name=op.f("mastery_replays_pkey")),
        sa.UniqueConstraint("epoch", name=op.f("mastery_replays_epoch_key")),
    )
    op.execute(REPLAY_GUARD)

    op.execute("LOCK TABLE attempts, mastery_outbox IN SHARE ROW EXCLUSIVE MODE")
    op.add_column("mastery_outbox", sa.Column("generation", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.create_check_constraint(op.f("mastery_outbox_generation_check"), "mastery_outbox", OUTBOX_GENERATION_CHECK)
    op.drop_constraint(op.f("mastery_outbox_origin_check"), "mastery_outbox", type_="check")
    op.create_check_constraint(op.f("mastery_outbox_origin_check"), "mastery_outbox", OUTBOX_ORIGIN_CHECK)
    op.drop_constraint(op.f("mastery_outbox_pkey"), "mastery_outbox", type_="primary")
    op.create_primary_key(op.f("mastery_outbox_pkey"), "mastery_outbox", ["event_id", "generation"])
    op.drop_constraint(op.f("mastery_outbox_user_id_topic_id_topic_seq_key"), "mastery_outbox", type_="unique")
    op.create_unique_constraint(
        op.f("mastery_outbox_user_id_topic_id_topic_seq_generation_key"),
        "mastery_outbox",
        ["user_id", "topic_id", "topic_seq", "generation"],
    )
    op.drop_index("mastery_outbox_pending_idx", table_name="mastery_outbox")
    op.create_index(
        "mastery_outbox_pending_idx",
        "mastery_outbox",
        ["user_id", "course_id", "generation", "topic_seq", "topic_id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.execute(ENQUEUE)
    op.execute(GUARD)


def downgrade():
    op.execute("""
        LOCK TABLE attempts, mastery_outbox, mastery_replays IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM mastery_replays) OR EXISTS (SELECT 1 FROM mastery_outbox WHERE generation <> 0) THEN
                RAISE EXCEPTION 'downgrade to 0017 refused: the mastery outbox was replayed for a new state epoch';
            END IF;
        END
        $$;
    """)
    op.execute(PREVIOUS_GUARD)
    op.execute(PREVIOUS_ENQUEUE)
    op.drop_index("mastery_outbox_pending_idx", table_name="mastery_outbox")
    op.create_index(
        "mastery_outbox_pending_idx",
        "mastery_outbox",
        ["user_id", "course_id", "topic_seq", "topic_id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_constraint(op.f("mastery_outbox_user_id_topic_id_topic_seq_generation_key"), "mastery_outbox", type_="unique")
    op.create_unique_constraint(
        op.f("mastery_outbox_user_id_topic_id_topic_seq_key"), "mastery_outbox", ["user_id", "topic_id", "topic_seq"]
    )
    op.drop_constraint(op.f("mastery_outbox_pkey"), "mastery_outbox", type_="primary")
    op.create_primary_key(op.f("mastery_outbox_pkey"), "mastery_outbox", ["event_id"])
    op.drop_constraint(op.f("mastery_outbox_origin_check"), "mastery_outbox", type_="check")
    op.create_check_constraint(op.f("mastery_outbox_origin_check"), "mastery_outbox", PREVIOUS_OUTBOX_ORIGIN_CHECK)
    op.drop_constraint(op.f("mastery_outbox_generation_check"), "mastery_outbox", type_="check")
    op.drop_column("mastery_outbox", "generation")
    op.execute("DROP TRIGGER mastery_replays_guard ON mastery_replays; DROP FUNCTION studygraph_mastery_replay_guard();")
    op.drop_table("mastery_replays")
