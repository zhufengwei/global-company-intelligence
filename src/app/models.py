from datetime import date, datetime, timezone
from sqlalchemy import CheckConstraint, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


COMPANY_ROLE_CODES = (
    "importer",
    "distributor",
    "wholesaler",
    "manufacturer",
    "oem_odm_brand",
    "integrator",
    "installer",
    "retailer",
    "service_repair",
)
TARGET_SECTOR_CODES = (
    "power_accessories",
    "solar_pv_bos_accessories",
    "heat_pump_components",
    "machine_tool_machining",
    "energy_storage_accessories",
)
BUYING_SIGNAL_TYPES = (
    "new_product",
    "expansion",
    "inventory_replenishment",
    "supplier_search",
    "outsourcing",
    "hiring",
    "tender_award",
)
EVIDENCE_STATUSES = ("observed", "inferred", "verified")
REVIEW_STATUSES = ("pending", "accepted", "rejected")


def _check_in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"




class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("country_code", "registry_id", name="uq_company_registry"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    country_code: Mapped[str] = mapped_column(String(2), index=True)
    registry_id: Mapped[str] = mapped_column(String(100))
    legal_name: Mapped[str] = mapped_column(String(500), index=True)
    normalized_name: Mapped[str] = mapped_column(String(500), index=True)
    company_status: Mapped[str | None] = mapped_column(String(100), nullable=True)
    company_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    registered_address: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    incorporation_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sic_codes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    sector_tags: Mapped[list] = mapped_column(JSONB, default=list)
    website_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SourceRecord(Base):
    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint("id", "company_id", name="uq_source_record_id_company"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    source_name: Mapped[str] = mapped_column(String(200))
    source_url: Mapped[str] = mapped_column(String(2000))
    source_type: Mapped[str] = mapped_column(String(80))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    evidence_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class CompanyRole(Base):
    __tablename__ = "company_roles"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "role_code", "source_record_id",
            name="uq_company_role_source",
        ),
        CheckConstraint(
            _check_in("role_code", COMPANY_ROLE_CODES),
            name="ck_company_roles_role_code",
        ),
        CheckConstraint(
            _check_in("evidence_status", EVIDENCE_STATUSES),
            name="ck_company_roles_evidence_status",
        ),
        CheckConstraint(
            _check_in("review_status", REVIEW_STATUSES),
            name="ck_company_roles_review_status",
        ),
        ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_company_roles_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    role_code: Mapped[str] = mapped_column(String(50))
    source_record_id: Mapped[int] = mapped_column(Integer, index=True)
    evidence_excerpt: Mapped[str] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(String(20), default="observed")
    review_status: Mapped[str] = mapped_column(String(20), default="pending")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProductFit(Base):
    __tablename__ = "product_fits"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "sector_code", "product_label", "source_record_id",
            name="uq_product_fit_source",
        ),
        CheckConstraint(
            _check_in("sector_code", TARGET_SECTOR_CODES),
            name="ck_product_fits_sector_code",
        ),
        CheckConstraint(
            _check_in("evidence_status", EVIDENCE_STATUSES),
            name="ck_product_fits_evidence_status",
        ),
        CheckConstraint(
            _check_in("review_status", REVIEW_STATUSES),
            name="ck_product_fits_review_status",
        ),
        ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_product_fits_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    sector_code: Mapped[str] = mapped_column(String(50), index=True)
    product_label: Mapped[str] = mapped_column(String(200))
    source_record_id: Mapped[int] = mapped_column(
        ForeignKey("source_records.id", ondelete="RESTRICT"), index=True
    )
    evidence_excerpt: Mapped[str] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(String(20), default="observed")
    review_status: Mapped[str] = mapped_column(String(20), default="pending")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class BuyingSignal(Base):
    __tablename__ = "buying_signals"
    __table_args__ = (
        Index("ix_buying_signals_review_queue", "review_status", "observed_at"),
        UniqueConstraint(
            "company_id", "signal_type", "source_record_id",
            name="uq_buying_signal_source",
        ),
        CheckConstraint(
            _check_in("signal_type", BUYING_SIGNAL_TYPES),
            name="ck_buying_signals_signal_type",
        ),
        CheckConstraint(
            _check_in("evidence_status", EVIDENCE_STATUSES),
            name="ck_buying_signals_evidence_status",
        ),
        CheckConstraint(
            _check_in("review_status", REVIEW_STATUSES),
            name="ck_buying_signals_review_status",
        ),
        ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_buying_signals_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    signal_type: Mapped[str] = mapped_column(String(50))
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_record_id: Mapped[int] = mapped_column(
        ForeignKey("source_records.id", ondelete="RESTRICT"), index=True
    )
    evidence_excerpt: Mapped[str] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(String(20), default="observed")
    review_status: Mapped[str] = mapped_column(String(20), default="pending")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)




class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(200))
    query_parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="running")
    seen_count: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
