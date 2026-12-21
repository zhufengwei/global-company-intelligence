"""Company data quality, conflict review and audit workflow."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_data_quality_review"
down_revision = "0003_source_catalog_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "company_match_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("candidate_company_id", sa.Integer(), nullable=False),
        sa.Column("match_type", sa.String(length=20), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=200), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["candidate_company_id"], ["companies.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "company_id", "candidate_company_id", "match_type",
            name="uq_company_match_candidate",
        ),
        sa.CheckConstraint(
            "company_id < candidate_company_id",
            name="ck_company_match_pair",
        ),
        sa.CheckConstraint(
            "match_type IN ('name', 'domain')",
            name="ck_company_match_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')",
            name="ck_company_match_status",
        ),
        sa.CheckConstraint(
            "similarity >= 0 AND similarity <= 1",
            name="ck_company_match_similarity",
        ),
    )
    op.create_index(
        "ix_company_match_candidates_company_id",
        "company_match_candidates",
        ["company_id"],
    )
    op.create_index(
        "ix_company_match_candidates_candidate_company_id",
        "company_match_candidates",
        ["candidate_company_id"],
    )

    op.create_table(
        "company_field_conflicts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(length=100), nullable=False),
        sa.Column(
            "existing_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "incoming_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("source_record_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "resolved_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id", "field_name", "source_record_id",
            name="uq_company_field_conflict_source",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')",
            name="ck_company_field_conflict_status",
        ),
    )
    op.create_index(
        "ix_company_field_conflicts_company_id",
        "company_field_conflicts",
        ["company_id"],
    )
    op.create_index(
        "ix_company_field_conflicts_source_record_id",
        "company_field_conflicts",
        ["source_record_id"],
    )

    op.create_table(
        "company_website_checks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("website_url", sa.String(length=1000), nullable=False),
        sa.Column("final_url", sa.String(length=1000), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("robots_allowed", sa.Boolean(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('valid', 'invalid', 'blocked', 'error')",
            name="ck_company_website_check_status",
        ),
    )
    op.create_index(
        "ix_company_website_checks_company_id",
        "company_website_checks",
        ["company_id"],
    )
    op.create_index(
        "ix_company_website_checks_latest",
        "company_website_checks",
        ["company_id", "checked_at"],
    )

    op.create_table(
        "company_quality_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("identity_completeness", sa.Float(), nullable=False),
        sa.Column("source_freshness", sa.Float(), nullable=False),
        sa.Column("website_validation", sa.Float(), nullable=False),
        sa.Column("evidence_coverage", sa.Float(), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=False),
        sa.Column(
            "issues",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "identity_completeness >= 0 AND identity_completeness <= 1",
            name="ck_quality_identity_score",
        ),
        sa.CheckConstraint(
            "source_freshness >= 0 AND source_freshness <= 1",
            name="ck_quality_source_freshness",
        ),
        sa.CheckConstraint(
            "website_validation >= 0 AND website_validation <= 1",
            name="ck_quality_website_validation",
        ),
        sa.CheckConstraint(
            "evidence_coverage >= 0 AND evidence_coverage <= 1",
            name="ck_quality_evidence_coverage",
        ),
        sa.CheckConstraint(
            "overall_score >= 0 AND overall_score <= 1",
            name="ck_quality_overall_score",
        ),
    )
    op.create_index(
        "ix_company_quality_snapshots_company_id",
        "company_quality_snapshots",
        ["company_id"],
    )
    op.create_index(
        "ix_company_quality_latest",
        "company_quality_snapshots",
        ["company_id", "computed_at"],
    )

    op.create_table(
        "review_queue_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("review_type", sa.String(length=40), nullable=False),
        sa.Column("subject_type", sa.String(length=50), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("assigned_to", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "company_id", "review_type", "subject_type", "subject_id",
            name="uq_review_queue_subject",
        ),
        sa.CheckConstraint(
            "review_type IN ('company_match', 'field_conflict', "
            "'industry_classification', 'buying_signal_confidence', "
            "'website_validation')",
            name="ck_review_queue_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'accepted', 'rejected')",
            name="ck_review_queue_status",
        ),
        sa.CheckConstraint("priority >= 0", name="ck_review_queue_priority"),
    )
    op.create_index("ix_review_queue_items_company_id", "review_queue_items", ["company_id"])
    op.create_index(
        "ix_review_queue_worklist",
        "review_queue_items",
        ["status", "priority", "created_at"],
    )

    op.create_table(
        "review_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("review_item_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False),
        sa.Column("reviewer", sa.String(length=200), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column(
            "before_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "after_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["review_item_id"], ["review_queue_items.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "decision IN ('accepted', 'rejected', 'needs_more_evidence')",
            name="ck_review_decisions_decision",
        ),
    )
    op.create_index("ix_review_decisions_review_item_id", "review_decisions", ["review_item_id"])
    op.create_index(
        "ix_review_decisions_item_created",
        "review_decisions",
        ["review_item_id", "created_at"],
    )

    op.create_table(
        "company_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=True),
        sa.Column("source_record_id", sa.Integer(), nullable=True),
        sa.Column(
            "before_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "after_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_company_audit_events_company_id",
        "company_audit_events",
        ["company_id"],
    )
    op.create_index(
        "ix_company_audit_events_source_record_id",
        "company_audit_events",
        ["source_record_id"],
    )
    op.create_index(
        "ix_company_audit_events_company_time",
        "company_audit_events",
        ["company_id", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_company_audit_events_company_time", table_name="company_audit_events"
    )
    op.drop_index(
        "ix_company_audit_events_source_record_id", table_name="company_audit_events"
    )
    op.drop_index(
        "ix_company_audit_events_company_id", table_name="company_audit_events"
    )
    op.drop_table("company_audit_events")

    op.drop_index("ix_review_decisions_item_created", table_name="review_decisions")
    op.drop_index("ix_review_decisions_review_item_id", table_name="review_decisions")
    op.drop_table("review_decisions")

    op.drop_index("ix_review_queue_worklist", table_name="review_queue_items")
    op.drop_index("ix_review_queue_items_company_id", table_name="review_queue_items")
    op.drop_table("review_queue_items")

    op.drop_index("ix_company_quality_latest", table_name="company_quality_snapshots")
    op.drop_index(
        "ix_company_quality_snapshots_company_id",
        table_name="company_quality_snapshots",
    )
    op.drop_table("company_quality_snapshots")

    op.drop_index("ix_company_website_checks_latest", table_name="company_website_checks")
    op.drop_index(
        "ix_company_website_checks_company_id",
        table_name="company_website_checks",
    )
    op.drop_table("company_website_checks")

    op.drop_index(
        "ix_company_field_conflicts_source_record_id",
        table_name="company_field_conflicts",
    )
    op.drop_index(
        "ix_company_field_conflicts_company_id",
        table_name="company_field_conflicts",
    )
    op.drop_table("company_field_conflicts")

    op.drop_index(
        "ix_company_match_candidates_candidate_company_id",
        table_name="company_match_candidates",
    )
    op.drop_index(
        "ix_company_match_candidates_company_id",
        table_name="company_match_candidates",
    )
    op.drop_table("company_match_candidates")
