"""Chat history and stored recommendations (capstone schema v1 "Chat" and "Learner" groups).

- chat_sessions: one conversation of a user in a course (owner only; ON DELETE CASCADE with the user or course).
- chat_messages: the question and its verified answer, written together after verification. An answer row
  carries scope, the public citations it was delivered with, grounded, used_web, topic ids and an optional
  thumbs up (1) or down (-1) with its time. A question row carries none of those (chat_messages_shape_check).
- recommendations: each recommendation the dashboard served to a student, once per public id
  (recommendation_key, 16 hex; unique per student and course), with basis, type, topic, the authorized target
  and reason as rendered, its position, and a forward-only status (issued, shown, clicked, dismissed) with
  the time of each step.

Additive only: no existing table, routine or privilege changes. The runtime role gets row DML on the three
tables when scripts/db_privileges.sql is re-run after the upgrade (as after every upgrade); the AI groups
get nothing. Downgrade refuses while any of the three tables holds a row (learner history is never dropped
silently); an operator who really wants to downgrade deletes them deliberately first
(docs/database-migrations.md).

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

# Verbatim copies of app/schema_checks.py (tests/test_migration_0014.py compares them).
CHAT_MESSAGE_SHAPE_CHECK = (
    "((role = 'user' AND grounded IS NULL AND used_web = false AND feedback IS NULL AND feedback_at IS NULL"
    " AND citations = '[]'::jsonb AND topic_ids = '[]'::jsonb)"
    " OR (role = 'assistant' AND grounded IS NOT NULL AND (feedback IS NULL) = (feedback_at IS NULL)"
    " AND (feedback IS NULL OR feedback IN (-1, 1))"
    " AND jsonb_typeof(citations) = 'array' AND jsonb_typeof(topic_ids) = 'array'"
    " AND octet_length(citations::text) <= 262144)) IS TRUE"
)
CHAT_MESSAGE_TEXT_CHECK = "char_length(text) BETWEEN 1 AND 100000"
CHAT_SCOPE_CHECK = "scope IN ('class_only', 'class_plus_external', 'class_plus_web')"
RECOMMENDATION_TYPE_CHECK = "type IN ('review_topic', 'practice_quiz', 'class_material', 'external_resource')"
RECOMMENDATION_STATUS_CHECK = (
    "(status IN ('issued', 'shown', 'clicked', 'dismissed')"
    " AND (status <> 'shown' OR shown_at IS NOT NULL)"
    " AND (status <> 'clicked' OR clicked_at IS NOT NULL)"
    " AND (status <> 'dismissed' OR dismissed_at IS NOT NULL)) IS TRUE"
)
RECOMMENDATION_PAYLOAD_CHECK = (
    "(recommendation_key ~ '^[0-9a-f]{16}$' AND basis IN ('rule_based/1', 'model_ranked/1')"
    " AND position BETWEEN 1 AND 6"
    " AND jsonb_typeof(target) = 'object' AND octet_length(target::text) <= 4096"
    " AND jsonb_typeof(reason) = 'object' AND octet_length(reason::text) <= 4096) IS TRUE"
)
TABLES = ("chat_messages", "chat_sessions", "recommendations")


def _timestamp(name: str, nullable: bool = False) -> sa.Column:
    default = None if nullable else sa.text("now()")
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=nullable)


def upgrade():
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("course_id", sa.UUID(), nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("chat_sessions_user_id_fkey"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["course_id"], ["courses.id"], name=op.f("chat_sessions_course_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("chat_sessions_pkey")),
    )
    op.create_index("chat_sessions_user_id_course_id_updated_at_idx", "chat_sessions",
                    ["user_id", "course_id", "updated_at"])  # fmt: skip

    op.create_table(
        "chat_messages",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("scope", sa.String(length=30), nullable=False),
        sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),  # fmt: skip
        sa.Column("grounded", sa.Boolean(), nullable=True),
        sa.Column("used_web", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("topic_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),  # fmt: skip
        sa.Column("feedback", sa.SmallInteger(), nullable=True),
        _timestamp("feedback_at", nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint("role IN ('user', 'assistant')", name=op.f("chat_messages_role_check")),
        sa.CheckConstraint(CHAT_MESSAGE_TEXT_CHECK, name=op.f("chat_messages_text_check")),
        sa.CheckConstraint(CHAT_SCOPE_CHECK, name=op.f("chat_messages_scope_check")),
        sa.CheckConstraint(CHAT_MESSAGE_SHAPE_CHECK, name=op.f("chat_messages_shape_check")),
        sa.ForeignKeyConstraint(
            ["session_id"], ["chat_sessions.id"], name=op.f("chat_messages_session_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("chat_messages_pkey")),
    )
    op.create_index("chat_messages_session_id_created_at_idx", "chat_messages", ["session_id", "created_at"])

    op.create_table(
        "recommendations",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("course_id", sa.UUID(), nullable=False),
        sa.Column("recommendation_key", sa.String(length=16), nullable=False),
        sa.Column("basis", sa.String(length=30), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("topic_id", sa.UUID(), nullable=False),
        sa.Column("target", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(length=12), server_default=sa.text("'issued'::character varying"), nullable=False),
        _timestamp("issued_at"),
        _timestamp("shown_at", nullable=True),
        _timestamp("clicked_at", nullable=True),
        _timestamp("dismissed_at", nullable=True),
        sa.CheckConstraint(RECOMMENDATION_TYPE_CHECK, name=op.f("recommendations_type_check")),
        sa.CheckConstraint(RECOMMENDATION_STATUS_CHECK, name=op.f("recommendations_status_check")),
        sa.CheckConstraint(RECOMMENDATION_PAYLOAD_CHECK, name=op.f("recommendations_payload_check")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("recommendations_user_id_fkey"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["course_id"], ["courses.id"], name=op.f("recommendations_course_id_fkey"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["topic_id", "course_id"], ["topics.id", "topics.course_id"], name="recommendations_topic_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("recommendations_pkey")),
        sa.UniqueConstraint(
            "user_id", "course_id", "recommendation_key", name=op.f("recommendations_user_id_course_id_recommendation_key_key")
        ),
    )
    op.create_index("recommendations_course_id_issued_at_idx", "recommendations", ["course_id", "issued_at"])


def downgrade():
    checks = " ".join(
        f"IF EXISTS (SELECT 1 FROM {table}) THEN RAISE EXCEPTION 'downgrade to 0013 refused: {table} has rows'; END IF;"
        for table in TABLES
    )
    op.execute(f"""
        LOCK TABLE chat_messages, chat_sessions, recommendations IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            {checks}
        END
        $$;
    """)
    op.drop_index("recommendations_course_id_issued_at_idx", table_name="recommendations")
    op.drop_table("recommendations")
    op.drop_index("chat_messages_session_id_created_at_idx", table_name="chat_messages")
    op.drop_table("chat_messages")
    op.drop_index("chat_sessions_user_id_course_id_updated_at_idx", table_name="chat_sessions")
    op.drop_table("chat_sessions")
