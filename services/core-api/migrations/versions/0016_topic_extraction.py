"""Topic extraction (REQ-036) over the PROPOSED studygraph.topics/1: extracted topics, query candidates, and up to
five approved harvest queries per topic.

Additive, every existing row kept as it is:
- topics.origin: 'manual' (operator import, demo seed: every existing row, by the column default) or 'extracted'
  (created by the topic extractor). Topics are never renamed or deleted by extraction.
- topic_query_candidates: 1..5 search queries the extractor proposed per topic (position 1..5, exact text unique
  per topic), with the topic name they were proposed for and the model identity. Proposals only: nothing is
  approved or searched automatically.
- topic_extractions: one row per course, the digest of the indexed class material of the last attempt and its
  outcome, so unchanged material is not extracted again (app/topics/extraction.py).
- harvest_queries.slot (1..5, existing rows 1): revision 0005's partial unique index "one approved query per
  (course, topic)" is replaced by "one approved query per (topic, slot)" and "each exact text approved once per
  topic". At most five approved queries per topic, enforced by the database. Every existing approved row
  already satisfies both (one per topic, slot 1).
- llm_usage_feature_check gains 'topics' (one llm_usage row per extraction call, app/usage.py).

The runtime role gets row access to the two new tables when scripts/db_privileges.sql is re-run after the upgrade
(as after every upgrade); the AI groups get nothing. Downgrade refuses while any of the new state exists: an
extracted topic, a candidate, an extraction row, a topic with more than one approved query (or an approved query
outside slot 1) or a 'topics' usage row (docs/database-migrations.md).

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

# Verbatim copies of app/schema_checks.py (tests/test_migration_0016.py compares them).
ERROR_CODE = "^[a-z][a-z0-9_]{0,39}$"
LLM_USAGE_FEATURE_CHECK = "feature IN ('chat', 'quiz', 'exam', 'recommendations', 'topics')"
TOPIC_ORIGIN_CHECK = "origin IN ('manual', 'extracted')"
TOPIC_CANDIDATE_CHECK = (
    "(position BETWEEN 1 AND 5 AND query_text = btrim(query_text) AND char_length(query_text) BETWEEN 2 AND 120"
    " AND query_text !~ '[[:cntrl:]]' AND char_length(topic_name) BETWEEN 1 AND 150"
    " AND model_name ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,99}$'"
    " AND model_version ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,99}$') IS TRUE"
)
HARVEST_QUERY_SLOT_CHECK = "slot BETWEEN 1 AND 5"
TOPIC_EXTRACTION_CHECK = (
    "(outcome IN ('pending', 'extracted', 'insufficient_material', 'failed')"
    " AND material_digest ~ '^[0-9a-f]{64}$' AND failures >= 0 AND topics_created >= 0 AND topics_matched >= 0"
    f" AND (error_code IS NULL OR error_code ~ '{ERROR_CODE}')"
    " AND (outcome = 'failed') = (error_code IS NOT NULL)"
    " AND (model_name IS NULL) = (model_version IS NULL)"
    " AND (outcome <> 'extracted' OR (model_name IS NOT NULL AND extracted_at IS NOT NULL))) IS TRUE"
)

# Verbatim copy of revision 0015's check, restored by the downgrade (tests/test_migration_0015.py compares it).
PREVIOUS_LLM_USAGE_FEATURE_CHECK = "feature IN ('chat', 'quiz', 'exam', 'recommendations')"
APPROVED = sa.text("status = 'approved'")


def upgrade():
    op.add_column(
        "topics",
        sa.Column("origin", sa.String(length=20), server_default=sa.text("'manual'::character varying"), nullable=False),
    )
    op.create_check_constraint(op.f("topics_origin_check"), "topics", TOPIC_ORIGIN_CHECK)

    op.create_table(
        "topic_query_candidates",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("course_id", sa.UUID(), nullable=False),
        sa.Column("topic_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("query_text", sa.String(length=120), nullable=False),
        sa.Column("topic_name", sa.String(length=150), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(TOPIC_CANDIDATE_CHECK, name=op.f("topic_query_candidates_shape_check")),
        sa.ForeignKeyConstraint(
            ["topic_id", "course_id"], ["topics.id", "topics.course_id"],
            name=op.f("topic_query_candidates_topic_id_fkey"), ondelete="CASCADE",
        ),  # fmt: skip
        sa.PrimaryKeyConstraint("id", name=op.f("topic_query_candidates_pkey")),
        sa.UniqueConstraint("topic_id", "position", name=op.f("topic_query_candidates_topic_id_position_key")),
        sa.UniqueConstraint("topic_id", "query_text", name=op.f("topic_query_candidates_topic_id_query_text_key")),
    )

    op.create_table(
        "topic_extractions",
        sa.Column("course_id", sa.UUID(), nullable=False),
        sa.Column("material_digest", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("failures", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=True),
        sa.Column("model_version", sa.String(length=100), nullable=True),
        sa.Column("topics_created", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("topics_matched", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(TOPIC_EXTRACTION_CHECK, name=op.f("topic_extractions_state_check")),
        sa.ForeignKeyConstraint(
            ["course_id"], ["courses.id"], name=op.f("topic_extractions_course_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("course_id", name=op.f("topic_extractions_pkey")),
    )

    op.add_column("harvest_queries", sa.Column("slot", sa.SmallInteger(), server_default=sa.text("1"), nullable=False))
    op.create_check_constraint(op.f("harvest_queries_slot_check"), "harvest_queries", HARVEST_QUERY_SLOT_CHECK)
    op.drop_index(op.f("harvest_queries_course_id_topic_id_idx"), table_name="harvest_queries", postgresql_where=APPROVED)
    op.create_index(op.f("harvest_queries_topic_id_slot_idx"), "harvest_queries", ["topic_id", "slot"], unique=True,
                    postgresql_where=APPROVED)  # fmt: skip
    op.create_index(op.f("harvest_queries_topic_id_query_text_idx"), "harvest_queries", ["topic_id", "query_text"],
                    unique=True, postgresql_where=APPROVED)  # fmt: skip

    op.drop_constraint(op.f("llm_usage_feature_check"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("llm_usage_feature_check"), "llm_usage", LLM_USAGE_FEATURE_CHECK)


def downgrade():
    op.execute("""
        LOCK TABLE topics, topic_query_candidates, topic_extractions, harvest_queries, llm_usage
            IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM topics WHERE origin <> 'manual') THEN
                RAISE EXCEPTION 'downgrade to 0015 refused: extracted topics exist';
            END IF;
            IF EXISTS (SELECT 1 FROM topic_query_candidates) THEN
                RAISE EXCEPTION 'downgrade to 0015 refused: topic query candidates exist';
            END IF;
            IF EXISTS (SELECT 1 FROM topic_extractions) THEN
                RAISE EXCEPTION 'downgrade to 0015 refused: topic extraction state exists';
            END IF;
            IF EXISTS (SELECT 1 FROM harvest_queries WHERE status = 'approved' AND slot <> 1) THEN
                RAISE EXCEPTION 'downgrade to 0015 refused: a topic has more than one approved query';
            END IF;
            IF EXISTS (SELECT 1 FROM llm_usage WHERE feature = 'topics') THEN
                RAISE EXCEPTION 'downgrade to 0015 refused: llm_usage has topics rows';
            END IF;
        END
        $$;
    """)
    op.drop_constraint(op.f("llm_usage_feature_check"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("llm_usage_feature_check"), "llm_usage", PREVIOUS_LLM_USAGE_FEATURE_CHECK)
    op.drop_index(op.f("harvest_queries_topic_id_query_text_idx"), table_name="harvest_queries", postgresql_where=APPROVED)
    op.drop_index(op.f("harvest_queries_topic_id_slot_idx"), table_name="harvest_queries", postgresql_where=APPROVED)
    op.create_index(op.f("harvest_queries_course_id_topic_id_idx"), "harvest_queries", ["course_id", "topic_id"],
                    unique=True, postgresql_where=APPROVED)  # fmt: skip
    op.drop_constraint(op.f("harvest_queries_slot_check"), "harvest_queries", type_="check")
    op.drop_column("harvest_queries", "slot")
    op.drop_table("topic_extractions")
    op.drop_table("topic_query_candidates")
    op.drop_constraint(op.f("topics_origin_check"), "topics", type_="check")
    op.drop_column("topics", "origin")
