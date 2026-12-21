"""Source catalog and resumable collection job queue."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_source_catalog_jobs"
down_revision = "0002_intelligence_qualification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("domain_key", sa.String(length=255), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("source_type", sa.String(length=80), nullable=False),
        sa.Column("access_method", sa.String(length=20), nullable=False),
        sa.Column("terms_url", sa.String(length=2000), nullable=True),
        sa.Column("robots_required", sa.Boolean(), nullable=False),
        sa.Column("min_interval_seconds", sa.Float(), nullable=False),
        sa.Column("max_requests_per_minute", sa.Integer(), nullable=False),
        sa.Column("max_concurrency", sa.Integer(), nullable=False),
        sa.Column("schedule_kind", sa.String(length=20), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "covered_sector_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "default_parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_request_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("code", name="uq_data_sources_code"),
        sa.CheckConstraint(
            "status IN ('discovered', 'validated', 'operational', 'paused', 'blocked')",
            name="ck_data_sources_status",
        ),
        sa.CheckConstraint(
            "access_method IN ('api', 'browser', 'bulk', 'manual')",
            name="ck_data_sources_access_method",
        ),
        sa.CheckConstraint(
            "schedule_kind IN ('manual', 'daily', 'weekly', 'monthly')",
            name="ck_data_sources_schedule_kind",
        ),
        sa.CheckConstraint(
            "min_interval_seconds > 0",
            name="ck_data_sources_min_interval",
        ),
        sa.CheckConstraint(
            "max_requests_per_minute > 0",
            name="ck_data_sources_requests_per_minute",
        ),
        sa.CheckConstraint(
            "max_concurrency > 0",
            name="ck_data_sources_max_concurrency",
        ),
    )
    op.create_index("ix_data_sources_domain_key", "data_sources", ["domain_key"])
    op.create_index("ix_data_sources_country_code", "data_sources", ["country_code"])

    op.create_table(
        "collection_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "checkpoint",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("error_class", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("locked_by", sa.String(length=100), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'retry_wait', 'completed', 'failed', 'cancelled')",
            name="ck_collection_jobs_status",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND max_attempts >= 1 AND priority >= 0",
            name="ck_collection_jobs_attempts",
        ),
    )
    op.create_index("ix_collection_jobs_source_id", "collection_jobs", ["source_id"])
    op.create_index(
        "ix_collection_jobs_claim",
        "collection_jobs",
        ["status", "run_after", "priority"],
    )
    op.create_index(
        "ix_collection_jobs_source_status",
        "collection_jobs",
        ["source_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_collection_jobs_source_status", table_name="collection_jobs")
    op.drop_index("ix_collection_jobs_claim", table_name="collection_jobs")
    op.drop_index("ix_collection_jobs_source_id", table_name="collection_jobs")
    op.drop_table("collection_jobs")
    op.drop_index("ix_data_sources_country_code", table_name="data_sources")
    op.drop_index("ix_data_sources_domain_key", table_name="data_sources")
    op.drop_table("data_sources")
