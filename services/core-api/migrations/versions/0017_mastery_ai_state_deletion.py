"""D9 (decision 0003): deleting a learner's AI mastery state when they leave a course.

Additive, every existing row kept as it is:
- mastery_streams_state_check gains 'deleting' (the learner has no student enrollment in the course any more;
  POST /ai/v1/mastery/delete is due or being retried) and 'deleted' (the AI service confirmed the deletion).
  Neither is ever claimed, resumed or retried by delivery; 'deleted' is terminal (app/mastery/retention.py).
- mastery_streams.ai_state_deleted_at: when the AI service confirmed the deletion, set exactly on 'deleted'
  streams (mastery_streams_deletion_check). Every existing row is NULL and in an old state.

The outbox, its history and its guards are unchanged: no row is rewritten, renumbered or removed. No new table, so
scripts/db_privileges.sql needs nothing new. Downgrade refuses while a stream is 'deleting' or 'deleted': revision
0016 has no state for it, and putting it back to 'ready' would resend events to an AI service that has forgotten
them (docs/database-migrations.md).

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

# Verbatim copies of app/schema_checks.py (tests/test_migration_0017.py compares them).
MASTERY_STREAM_STATE_CHECK = "state IN ('ready', 'delivering', 'paused', 'blocked', 'deleting', 'deleted')"
STREAM_DELETION_CHECK = "((state = 'deleted') = (ai_state_deleted_at IS NOT NULL)) IS TRUE"

# Verbatim copy of revision 0007's check, restored by the downgrade (tests/test_migration_0017.py compares it).
PREVIOUS_STREAM_STATE_CHECK = "state IN ('ready', 'delivering', 'paused', 'blocked')"


def upgrade():
    op.add_column("mastery_streams", sa.Column("ai_state_deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("mastery_streams_state_check"), "mastery_streams", type_="check")
    op.create_check_constraint(op.f("mastery_streams_state_check"), "mastery_streams", MASTERY_STREAM_STATE_CHECK)
    op.create_check_constraint(op.f("mastery_streams_deletion_check"), "mastery_streams", STREAM_DELETION_CHECK)


def downgrade():
    op.execute("""
        LOCK TABLE mastery_streams IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM mastery_streams WHERE state IN ('deleting', 'deleted')) THEN
                RAISE EXCEPTION 'downgrade to 0016 refused: AI learner state was deleted or is being deleted';
            END IF;
        END
        $$;
    """)
    op.drop_constraint(op.f("mastery_streams_deletion_check"), "mastery_streams", type_="check")
    op.drop_constraint(op.f("mastery_streams_state_check"), "mastery_streams", type_="check")
    op.create_check_constraint(op.f("mastery_streams_state_check"), "mastery_streams", PREVIOUS_STREAM_STATE_CHECK)
    op.drop_column("mastery_streams", "ai_state_deleted_at")
