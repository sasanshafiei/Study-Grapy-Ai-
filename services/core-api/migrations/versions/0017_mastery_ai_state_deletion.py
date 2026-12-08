"""D9 (decision 0003): deleting a learner's AI mastery state when they leave a course.

Additive, every existing row kept as it is:
- mastery_streams_state_check gains 'deleting' (the learner has no student enrollment in the course any more;
  POST /ai/v1/mastery/delete is due or being retried) and 'deleted' (the AI service confirmed the deletion).
  Neither is ever claimed, resumed or retried by delivery; 'deleted' is terminal (app/mastery/retention.py).
- mastery_streams.ai_state_deleted_at: when the AI service confirmed the deletion, set exactly on 'deleted'
  streams (mastery_streams_deletion_check). Every existing row is NULL and in an old state.

Also (usage/1, issue #68): llm_usage_shape_check lets an 'error' row carry the usage/1 values, as app/usage.py
already stores them for a provider that failed after its LLM calls (0015 allowed them only on 'ok' rows, so such an
insert was refused and dropped). 'timeout' rows still carry none.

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

LLM_USAGE_SHAPE_CHECK = (
    "(outcome IN ('ok', 'error', 'timeout') AND latency_ms BETWEEN 0 AND 86400000"
    " AND (http_status IS NULL OR http_status BETWEEN 100 AND 599)"
    " AND (outcome <> 'ok' OR http_status BETWEEN 200 AND 299)"
    " AND ((model IS NULL AND prompt_version IS NULL AND input_tokens IS NULL AND output_tokens IS NULL"
    " AND reported_latency_ms IS NULL)"
    " OR (outcome IN ('ok', 'error') AND char_length(model) BETWEEN 1 AND 100"
    " AND char_length(prompt_version) BETWEEN 1 AND 100"
    " AND input_tokens >= 0 AND output_tokens >= 0 AND reported_latency_ms >= 0))) IS TRUE"
)

# Verbatim copies of revision 0007's and 0015's checks, restored by the downgrade (tests compare them).
PREVIOUS_STREAM_STATE_CHECK = "state IN ('ready', 'delivering', 'paused', 'blocked')"
PREVIOUS_LLM_USAGE_SHAPE_CHECK = (
    "(outcome IN ('ok', 'error', 'timeout') AND latency_ms BETWEEN 0 AND 86400000"
    " AND (http_status IS NULL OR http_status BETWEEN 100 AND 599)"
    " AND (outcome <> 'ok' OR http_status BETWEEN 200 AND 299)"
    " AND ((model IS NULL AND prompt_version IS NULL AND input_tokens IS NULL AND output_tokens IS NULL"
    " AND reported_latency_ms IS NULL)"
    " OR (outcome = 'ok' AND char_length(model) BETWEEN 1 AND 100 AND char_length(prompt_version) BETWEEN 1 AND 100"
    " AND input_tokens >= 0 AND output_tokens >= 0 AND reported_latency_ms >= 0))) IS TRUE"
)


def upgrade():
    op.add_column("mastery_streams", sa.Column("ai_state_deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("mastery_streams_state_check"), "mastery_streams", type_="check")
    op.create_check_constraint(op.f("mastery_streams_state_check"), "mastery_streams", MASTERY_STREAM_STATE_CHECK)
    op.create_check_constraint(op.f("mastery_streams_deletion_check"), "mastery_streams", STREAM_DELETION_CHECK)
    op.drop_constraint(op.f("llm_usage_shape_check"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("llm_usage_shape_check"), "llm_usage", LLM_USAGE_SHAPE_CHECK)


def downgrade():
    op.execute("""
        LOCK TABLE mastery_streams, llm_usage IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM mastery_streams WHERE state IN ('deleting', 'deleted')) THEN
                RAISE EXCEPTION 'downgrade to 0016 refused: AI learner state was deleted or is being deleted';
            END IF;
            IF EXISTS (SELECT 1 FROM llm_usage WHERE outcome <> 'ok' AND model IS NOT NULL) THEN
                RAISE EXCEPTION 'downgrade to 0016 refused: llm_usage has usage values on failed calls';
            END IF;
        END
        $$;
    """)
    op.drop_constraint(op.f("mastery_streams_deletion_check"), "mastery_streams", type_="check")
    op.drop_constraint(op.f("mastery_streams_state_check"), "mastery_streams", type_="check")
    op.create_check_constraint(op.f("mastery_streams_state_check"), "mastery_streams", PREVIOUS_STREAM_STATE_CHECK)
    op.drop_column("mastery_streams", "ai_state_deleted_at")
    op.drop_constraint(op.f("llm_usage_shape_check"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("llm_usage_shape_check"), "llm_usage", PREVIOUS_LLM_USAGE_SHAPE_CHECK)
