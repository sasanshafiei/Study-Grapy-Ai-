"""Allowed sites added by an admin, and LLM usage per AI call (capstone "Admin" and "Operations" groups).

- sources.name: the display name of an allowed site. An allowed site is a sources row with kind 'website' and no
  provider, added through POST /api/v1/admin/sources; sources_website_check requires its name, a lower-case
  host name and a licence, and sources_domain_idx keeps one row per host. Every existing row is untouched: no
  existing row has kind 'website' (the check fails the upgrade, rewriting nothing, if one does).
- admin_audit_events_shape_check gains the action 'source_created' (entity kind 'source', no operation id).
  The append-only guards of revision 0012 are unchanged.
- llm_usage: one row per generative call from core-api to the AI service (chat, quiz, exam, recommendations):
  feature, course (deleted with it), outcome, HTTP status and the latency core-api measured;
  model, prompt version, token counts and the service's own latency only from the PROPOSED usage/1 headers.
  No user, question, answer or prompt text.

The runtime role gets row access to llm_usage when scripts/db_privileges.sql is re-run after the upgrade (as
after every upgrade); the AI groups get nothing. Downgrade refuses while an allowed site, a 'source_created'
audit event (append-only, so it can never be removed) or an llm_usage row exists (docs/database-migrations.md).

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

# Verbatim copies of app/schema_checks.py (tests/test_migration_0015.py compares them).
SOURCE_WEBSITE_CHECK = (
    "(kind <> 'website' OR (provider IS NULL AND name IS NOT NULL AND name = btrim(name)"
    " AND char_length(name) BETWEEN 1 AND 100 AND domain IS NOT NULL AND char_length(domain) <= 253"
    " AND domain ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$'"
    " AND licence IS NOT NULL AND licence = btrim(licence) AND char_length(licence) BETWEEN 1 AND 100)) IS TRUE"
)
LLM_USAGE_FEATURE_CHECK = "feature IN ('chat', 'quiz', 'exam', 'recommendations')"
LLM_USAGE_SHAPE_CHECK = (
    "(outcome IN ('ok', 'error', 'timeout') AND latency_ms BETWEEN 0 AND 86400000"
    " AND (http_status IS NULL OR http_status BETWEEN 100 AND 599)"
    " AND (outcome <> 'ok' OR http_status BETWEEN 200 AND 299)"
    " AND ((model IS NULL AND prompt_version IS NULL AND input_tokens IS NULL AND output_tokens IS NULL"
    " AND reported_latency_ms IS NULL)"
    " OR (outcome = 'ok' AND char_length(model) BETWEEN 1 AND 100 AND char_length(prompt_version) BETWEEN 1 AND 100"
    " AND input_tokens >= 0 AND output_tokens >= 0 AND reported_latency_ms >= 0))) IS TRUE"
)
ADMIN_AUDIT_ACTIONS = {
    "source_enabled": "source", "source_disabled": "source", "harvest_triggered": "course",
    "parse_retried": "document", "index_retried": "document",
    "source_created": "source",  # revision 0015: an admin adds an allowed site
}  # fmt: skip
ADMIN_AUDIT_SHAPE_CHECK = (
    "((" + " OR ".join(f"(action = '{a}' AND entity_kind = '{k}')" for a, k in ADMIN_AUDIT_ACTIONS.items()) + ")"
    " AND (operation_id IS NOT NULL) = (action IN ('harvest_triggered', 'parse_retried', 'index_retried'))"
    " AND jsonb_typeof(details) = 'object' AND octet_length(details::text) <= 2048) IS TRUE"
)

# Verbatim copy of revision 0012's check, restored by the downgrade (tests/test_migration_0012.py compares it).
PREVIOUS_ADMIN_AUDIT_ACTIONS = {
    "source_enabled": "source", "source_disabled": "source", "harvest_triggered": "course",
    "parse_retried": "document", "index_retried": "document",
}  # fmt: skip
PREVIOUS_ADMIN_AUDIT_SHAPE_CHECK = (
    "((" + " OR ".join(f"(action = '{a}' AND entity_kind = '{k}')" for a, k in PREVIOUS_ADMIN_AUDIT_ACTIONS.items())
    + ")"
    " AND (operation_id IS NOT NULL) = (action IN ('harvest_triggered', 'parse_retried', 'index_retried'))"
    " AND jsonb_typeof(details) = 'object' AND octet_length(details::text) <= 2048) IS TRUE"
)
AUDIT_CHECK = "admin_audit_events_shape_check"


def upgrade():
    op.add_column("sources", sa.Column("name", sa.String(length=100), nullable=True))
    op.create_check_constraint(op.f("sources_website_check"), "sources", SOURCE_WEBSITE_CHECK)
    op.create_index("sources_domain_idx", "sources", ["domain"], unique=True, postgresql_where=sa.text("kind = 'website'"))

    op.drop_constraint(op.f(AUDIT_CHECK), "admin_audit_events", type_="check")
    op.create_check_constraint(op.f(AUDIT_CHECK), "admin_audit_events", ADMIN_AUDIT_SHAPE_CHECK)

    op.create_table(
        "llm_usage",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("feature", sa.String(length=20), nullable=False),
        sa.Column("course_id", sa.UUID(), nullable=False),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("http_status", sa.SmallInteger(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("prompt_version", sa.String(length=100), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("reported_latency_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(LLM_USAGE_FEATURE_CHECK, name=op.f("llm_usage_feature_check")),
        sa.CheckConstraint(LLM_USAGE_SHAPE_CHECK, name=op.f("llm_usage_shape_check")),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], name=op.f("llm_usage_course_id_fkey"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("llm_usage_pkey")),
    )
    op.create_index("llm_usage_created_at_idx", "llm_usage", ["created_at"])


def downgrade():
    op.execute("""
        LOCK TABLE sources, admin_audit_events, llm_usage IN ACCESS EXCLUSIVE MODE;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM sources WHERE kind = 'website') THEN
                RAISE EXCEPTION 'downgrade to 0014 refused: allowed sites exist';
            END IF;
            IF EXISTS (SELECT 1 FROM admin_audit_events WHERE action = 'source_created') THEN
                RAISE EXCEPTION 'downgrade to 0014 refused: source_created audit events exist';
            END IF;
            IF EXISTS (SELECT 1 FROM llm_usage) THEN
                RAISE EXCEPTION 'downgrade to 0014 refused: llm_usage has rows';
            END IF;
        END
        $$;
    """)
    op.drop_index("llm_usage_created_at_idx", table_name="llm_usage")
    op.drop_table("llm_usage")
    op.drop_constraint(op.f(AUDIT_CHECK), "admin_audit_events", type_="check")
    op.create_check_constraint(op.f(AUDIT_CHECK), "admin_audit_events", PREVIOUS_ADMIN_AUDIT_SHAPE_CHECK)
    op.drop_index("sources_domain_idx", table_name="sources", postgresql_where=sa.text("kind = 'website'"))
    op.drop_constraint(op.f("sources_website_check"), "sources", type_="check")
    op.drop_column("sources", "name")
