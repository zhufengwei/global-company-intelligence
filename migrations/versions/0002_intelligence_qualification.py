"""Evidence-backed company qualification and buying signal tables."""

from alembic import op
import sqlalchemy as sa

revision = "0002_intelligence_qualification"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_source_record_id_company", "source_records", ["id", "company_id"]
    )

    op.create_table(
        "company_roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("role_code", sa.String(length=50), nullable=False),
        sa.Column("source_record_id", sa.Integer(), nullable=False),
        sa.Column("evidence_excerpt", sa.Text(), nullable=False),
        sa.Column("evidence_status", sa.String(length=20), nullable=False),
        sa.Column("review_status", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id", "role_code", "source_record_id",
            name="uq_company_role_source",
        ),
        sa.CheckConstraint(
            "role_code IN ('importer', 'distributor', 'wholesaler', 'manufacturer', "
            "'oem_odm_brand', 'integrator', 'installer', 'retailer', 'service_repair')",
            name="ck_company_roles_role_code",
        ),
        sa.CheckConstraint(
            "evidence_status IN ('observed', 'inferred', 'verified')",
            name="ck_company_roles_evidence_status",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'accepted', 'rejected')",
            name="ck_company_roles_review_status",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_company_roles_confidence",
        ),
    )
    op.create_index("ix_company_roles_company_id", "company_roles", ["company_id"])
    op.create_index("ix_company_roles_source_record_id", "company_roles", ["source_record_id"])

    op.create_table(
        "product_fits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(length=50), nullable=False),
        sa.Column("product_label", sa.String(length=200), nullable=False),
        sa.Column("source_record_id", sa.Integer(), nullable=False),
        sa.Column("evidence_excerpt", sa.Text(), nullable=False),
        sa.Column("evidence_status", sa.String(length=20), nullable=False),
        sa.Column("review_status", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id", "sector_code", "product_label", "source_record_id",
            name="uq_product_fit_source",
        ),
        sa.CheckConstraint(
            "sector_code IN ('power_accessories', 'solar_pv_bos_accessories', "
            "'heat_pump_components', 'machine_tool_machining', "
            "'energy_storage_accessories')",
            name="ck_product_fits_sector_code",
        ),
        sa.CheckConstraint(
            "evidence_status IN ('observed', 'inferred', 'verified')",
            name="ck_product_fits_evidence_status",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'accepted', 'rejected')",
            name="ck_product_fits_review_status",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_product_fits_confidence",
        ),
    )
    op.create_index("ix_product_fits_company_id", "product_fits", ["company_id"])
    op.create_index("ix_product_fits_sector_code", "product_fits", ["sector_code"])
    op.create_index("ix_product_fits_source_record_id", "product_fits", ["source_record_id"])

    op.create_table(
        "buying_signals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("signal_type", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("source_record_id", sa.Integer(), nullable=False),
        sa.Column("evidence_excerpt", sa.Text(), nullable=False),
        sa.Column("evidence_status", sa.String(length=20), nullable=False),
        sa.Column("review_status", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id", "signal_type", "source_record_id",
            name="uq_buying_signal_source",
        ),
        sa.CheckConstraint(
            "signal_type IN ('new_product', 'expansion', 'inventory_replenishment', "
            "'supplier_search', 'outsourcing', 'hiring', 'tender_award')",
            name="ck_buying_signals_signal_type",
        ),
        sa.CheckConstraint(
            "evidence_status IN ('observed', 'inferred', 'verified')",
            name="ck_buying_signals_evidence_status",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'accepted', 'rejected')",
            name="ck_buying_signals_review_status",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_buying_signals_confidence",
        ),
    )
    op.create_index("ix_buying_signals_company_id", "buying_signals", ["company_id"])
    op.create_index("ix_buying_signals_source_record_id", "buying_signals", ["source_record_id"])
    op.create_index(
        "ix_buying_signals_review_queue",
        "buying_signals",
        ["review_status", "observed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_buying_signals_review_queue", table_name="buying_signals")
    op.drop_index("ix_buying_signals_source_record_id", table_name="buying_signals")
    op.drop_index("ix_buying_signals_company_id", table_name="buying_signals")
    op.drop_table("buying_signals")

    op.drop_index("ix_product_fits_source_record_id", table_name="product_fits")
    op.drop_index("ix_product_fits_sector_code", table_name="product_fits")
    op.drop_index("ix_product_fits_company_id", table_name="product_fits")
    op.drop_table("product_fits")

    op.drop_index("ix_company_roles_source_record_id", table_name="company_roles")
    op.drop_index("ix_company_roles_company_id", table_name="company_roles")
    op.drop_table("company_roles")
    op.drop_constraint(
        "uq_source_record_id_company", "source_records", type_="unique"
    )
