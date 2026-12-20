"""Initial company, source provenance and sync run schema."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("registry_id", sa.String(length=100), nullable=False),
        sa.Column("legal_name", sa.String(length=500), nullable=False),
        sa.Column("normalized_name", sa.String(length=500), nullable=False),
        sa.Column("company_status", sa.String(length=100), nullable=True),
        sa.Column("company_type", sa.String(length=100), nullable=True),
        sa.Column("registered_address", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("incorporation_date", sa.Date(), nullable=True),
        sa.Column("sic_codes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("sector_tags", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("website_url", sa.String(length=1000), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("country_code", "registry_id", name="uq_company_registry"),
    )
    op.create_index("ix_companies_country_code", "companies", ["country_code"])
    op.create_index("ix_companies_legal_name", "companies", ["legal_name"])
    op.create_index("ix_companies_normalized_name", "companies", ["normalized_name"])

    op.create_table(
        "source_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("source_type", sa.String(length=80), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_note", sa.Text(), nullable=True),
    )
    op.create_index("ix_source_records_company_id", "source_records", ["company_id"])

    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_name", sa.String(length=200), nullable=False),
        sa.Column("query_parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False),
        sa.Column("inserted_count", sa.Integer(), nullable=False),
        sa.Column("updated_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("sync_runs")
    op.drop_index("ix_source_records_company_id", table_name="source_records")
    op.drop_table("source_records")
    op.drop_index("ix_companies_normalized_name", table_name="companies")
    op.drop_index("ix_companies_legal_name", table_name="companies")
    op.drop_index("ix_companies_country_code", table_name="companies")
    op.drop_table("companies")
