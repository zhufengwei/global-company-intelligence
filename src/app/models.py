from datetime import date, datetime, timezone
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint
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
    source_record_id: Mapped[int] = mapped_column(Integer, index=True)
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
    source_record_id: Mapped[int] = mapped_column(Integer, index=True)
    evidence_excerpt: Mapped[str] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(String(20), default="observed")
    review_status: Mapped[str] = mapped_column(String(20), default="pending")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)



DATA_SOURCE_STATUSES = ("discovered", "validated", "operational", "paused", "blocked")
DATA_SOURCE_ACCESS_METHODS = ("api", "browser", "bulk", "manual")
SCHEDULE_KINDS = ("manual", "daily", "weekly", "monthly")
COLLECTION_JOB_STATUSES = (
    "queued",
    "running",
    "retry_wait",
    "completed",
    "failed",
    "cancelled",
)


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        UniqueConstraint("code", name="uq_data_sources_code"),
        CheckConstraint(
            _check_in("status", DATA_SOURCE_STATUSES),
            name="ck_data_sources_status",
        ),
        CheckConstraint(
            _check_in("access_method", DATA_SOURCE_ACCESS_METHODS),
            name="ck_data_sources_access_method",
        ),
        CheckConstraint(
            _check_in("schedule_kind", SCHEDULE_KINDS),
            name="ck_data_sources_schedule_kind",
        ),
        CheckConstraint("min_interval_seconds > 0", name="ck_data_sources_min_interval"),
        CheckConstraint(
            "max_requests_per_minute > 0",
            name="ck_data_sources_requests_per_minute",
        ),
        CheckConstraint("max_concurrency > 0", name="ck_data_sources_max_concurrency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    source_url: Mapped[str] = mapped_column(String(2000))
    domain_key: Mapped[str] = mapped_column(String(255), index=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(80))
    access_method: Mapped[str] = mapped_column(String(20))
    terms_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    robots_required: Mapped[bool] = mapped_column(Boolean, default=False)
    min_interval_seconds: Mapped[float] = mapped_column(Float, default=1.0)
    max_requests_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1)
    schedule_kind: Mapped[str] = mapped_column(String(20), default="manual")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="discovered")
    covered_sector_codes: Mapped[list] = mapped_column(JSONB, default=list)
    default_parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_request_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class CollectionJob(Base):
    __tablename__ = "collection_jobs"
    __table_args__ = (
        CheckConstraint(
            _check_in("status", COLLECTION_JOB_STATUSES),
            name="ck_collection_jobs_status",
        ),
        CheckConstraint(
            "attempt_count >= 0 AND max_attempts >= 1 AND priority >= 0",
            name="ck_collection_jobs_attempts",
        ),
        Index("ix_collection_jobs_claim", "status", "run_after", "priority"),
        Index("ix_collection_jobs_source_status", "source_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), index=True
    )
    job_type: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    checkpoint: Mapped[dict] = mapped_column(JSONB, default=dict)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    error_class: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)




MATCH_TYPES = ("name", "domain")
MATCH_STATUSES = ("pending", "accepted", "rejected")
WEBSITE_CHECK_STATUSES = ("valid", "invalid", "blocked", "error")
REVIEW_TYPES = (
    "company_match",
    "field_conflict",
    "industry_classification",
    "buying_signal_confidence",
    "website_validation",
)
REVIEW_QUEUE_STATUSES = ("pending", "in_progress", "accepted", "rejected")
REVIEW_DECISIONS = ("accepted", "rejected", "needs_more_evidence")


class CompanyMatchCandidate(Base):
    __tablename__ = "company_match_candidates"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "candidate_company_id", "match_type",
            name="uq_company_match_candidate",
        ),
        CheckConstraint("company_id < candidate_company_id", name="ck_company_match_pair"),
        CheckConstraint(
            _check_in("match_type", MATCH_TYPES),
            name="ck_company_match_type",
        ),
        CheckConstraint(
            _check_in("status", MATCH_STATUSES),
            name="ck_company_match_status",
        ),
        CheckConstraint(
            "similarity >= 0 AND similarity <= 1",
            name="ck_company_match_similarity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    candidate_company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    match_type: Mapped[str] = mapped_column(String(20))
    similarity: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class CompanyFieldConflict(Base):
    __tablename__ = "company_field_conflicts"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "field_name", "source_record_id",
            name="uq_company_field_conflict_source",
        ),
        CheckConstraint(
            _check_in("status", MATCH_STATUSES),
            name="ck_company_field_conflict_status",
        ),
        ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    field_name: Mapped[str] = mapped_column(String(100))
    existing_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSONB)
    incoming_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSONB)
    source_record_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    resolved_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class CompanyWebsiteCheck(Base):
    __tablename__ = "company_website_checks"
    __table_args__ = (
        CheckConstraint(
            _check_in("status", WEBSITE_CHECK_STATUSES),
            name="ck_company_website_check_status",
        ),
        Index("ix_company_website_checks_latest", "company_id", "checked_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    website_url: Mapped[str] = mapped_column(String(1000))
    final_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    robots_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class CompanyQualitySnapshot(Base):
    __tablename__ = "company_quality_snapshots"
    __table_args__ = (
        CheckConstraint(
            "identity_completeness >= 0 AND identity_completeness <= 1",
            name="ck_quality_identity_score",
        ),
        CheckConstraint(
            "source_freshness >= 0 AND source_freshness <= 1",
            name="ck_quality_source_freshness",
        ),
        CheckConstraint(
            "website_validation >= 0 AND website_validation <= 1",
            name="ck_quality_website_validation",
        ),
        CheckConstraint(
            "evidence_coverage >= 0 AND evidence_coverage <= 1",
            name="ck_quality_evidence_coverage",
        ),
        CheckConstraint(
            "overall_score >= 0 AND overall_score <= 1",
            name="ck_quality_overall_score",
        ),
        Index("ix_company_quality_latest", "company_id", "computed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    identity_completeness: Mapped[float] = mapped_column(Float)
    source_freshness: Mapped[float] = mapped_column(Float)
    website_validation: Mapped[float] = mapped_column(Float)
    evidence_coverage: Mapped[float] = mapped_column(Float)
    overall_score: Mapped[float] = mapped_column(Float)
    issues: Mapped[list] = mapped_column(JSONB, default=list)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReviewQueueItem(Base):
    __tablename__ = "review_queue_items"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "review_type", "subject_type", "subject_id",
            name="uq_review_queue_subject",
        ),
        CheckConstraint(
            _check_in("review_type", REVIEW_TYPES),
            name="ck_review_queue_type",
        ),
        CheckConstraint(
            _check_in("status", REVIEW_QUEUE_STATUSES),
            name="ck_review_queue_status",
        ),
        CheckConstraint("priority >= 0", name="ck_review_queue_priority"),
        Index("ix_review_queue_worklist", "status", "priority", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    review_type: Mapped[str] = mapped_column(String(40))
    subject_type: Mapped[str] = mapped_column(String(50))
    subject_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    reason: Mapped[str] = mapped_column(Text)
    assigned_to: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReviewDecision(Base):
    __tablename__ = "review_decisions"
    __table_args__ = (
        CheckConstraint(
            _check_in("decision", REVIEW_DECISIONS),
            name="ck_review_decisions_decision",
        ),
        Index("ix_review_decisions_item_created", "review_item_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_item_id: Mapped[int] = mapped_column(
        ForeignKey("review_queue_items.id", ondelete="CASCADE"), index=True
    )
    decision: Mapped[str] = mapped_column(String(30))
    reviewer: Mapped[str] = mapped_column(String(200))
    rationale: Mapped[str] = mapped_column(Text)
    before_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    after_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CompanyAuditEvent(Base):
    __tablename__ = "company_audit_events"
    __table_args__ = (
        Index("ix_company_audit_events_company_time", "company_id", "occurred_at"),
        ForeignKeyConstraint(
            ["source_record_id", "company_id"],
            ["source_records.id", "source_records.company_id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_type: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    before_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    after_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)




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
