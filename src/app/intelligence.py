"""Evidence-validated write helpers for company qualification records."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    BUYING_SIGNAL_TYPES,
    COMPANY_ROLE_CODES,
    EVIDENCE_STATUSES,
    REVIEW_STATUSES,
    TARGET_SECTOR_CODES,
    BuyingSignal,
    CompanyAuditEvent,
    CompanyRole,
    ProductFit,
    SourceRecord,
)


async def _validate_evidence_source(
    session: AsyncSession, company_id: int, source_record_id: int
) -> str:
    result = await session.execute(
        select(SourceRecord.source_type).where(
            SourceRecord.id == source_record_id,
            SourceRecord.company_id == company_id,
        )
    )
    source_type = result.scalar_one_or_none()
    if source_type is None:
        raise ValueError("source_record_id must belong to the same company")
    return source_type


def _validate_evidence(
    *, evidence_excerpt: str, evidence_status: str, review_status: str, confidence: float
) -> None:
    if not evidence_excerpt.strip():
        raise ValueError("evidence_excerpt must not be empty")
    if evidence_status not in EVIDENCE_STATUSES:
        raise ValueError(f"evidence_status must be one of {EVIDENCE_STATUSES}")
    if review_status not in REVIEW_STATUSES:
        raise ValueError(f"review_status must be one of {REVIEW_STATUSES}")
    if not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")


async def add_company_role(
    session: AsyncSession,
    *,
    company_id: int,
    source_record_id: int,
    role_code: str,
    evidence_excerpt: str,
    evidence_status: str = "observed",
    review_status: str = "pending",
    confidence: float = 0.5,
    notes: str | None = None,
) -> CompanyRole:
    if role_code not in COMPANY_ROLE_CODES:
        raise ValueError(f"role_code must be one of {COMPANY_ROLE_CODES}")
    _validate_evidence(
        evidence_excerpt=evidence_excerpt,
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
    )
    await _validate_evidence_source(session, company_id, source_record_id)
    record = CompanyRole(
        company_id=company_id,
        source_record_id=source_record_id,
        role_code=role_code,
        evidence_excerpt=evidence_excerpt.strip(),
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
        notes=notes,
    )
    session.add(record)
    await session.flush()
    session.add(
        CompanyAuditEvent(
            company_id=company_id,
            entity_type="company_role",
            entity_id=record.id,
            event_type="company_role_created",
            source_record_id=source_record_id,
            after_value={
                "role_code": role_code,
                "evidence_status": evidence_status,
                "confidence": confidence,
            },
            note=evidence_excerpt.strip(),
        )
    )
    await session.flush()
    return record


async def add_product_fit(
    session: AsyncSession,
    *,
    company_id: int,
    source_record_id: int,
    sector_code: str,
    product_label: str,
    evidence_excerpt: str,
    evidence_status: str = "observed",
    review_status: str = "pending",
    confidence: float = 0.5,
    notes: str | None = None,
) -> ProductFit:
    if sector_code not in TARGET_SECTOR_CODES:
        raise ValueError(f"sector_code must be one of {TARGET_SECTOR_CODES}")
    if not product_label.strip():
        raise ValueError("product_label must not be empty")
    _validate_evidence(
        evidence_excerpt=evidence_excerpt,
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
    )
    await _validate_evidence_source(session, company_id, source_record_id)
    record = ProductFit(
        company_id=company_id,
        source_record_id=source_record_id,
        sector_code=sector_code,
        product_label=product_label.strip(),
        evidence_excerpt=evidence_excerpt.strip(),
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
        notes=notes,
    )
    session.add(record)
    await session.flush()
    session.add(
        CompanyAuditEvent(
            company_id=company_id,
            entity_type="product_fit",
            entity_id=record.id,
            event_type="product_fit_created",
            source_record_id=source_record_id,
            after_value={
                "sector_code": sector_code,
                "product_label": product_label.strip(),
                "evidence_status": evidence_status,
                "confidence": confidence,
            },
            note=evidence_excerpt.strip(),
        )
    )
    await session.flush()
    return record


async def add_buying_signal(
    session: AsyncSession,
    *,
    company_id: int,
    source_record_id: int,
    signal_type: str,
    evidence_excerpt: str,
    title: str | None = None,
    evidence_status: str = "observed",
    review_status: str = "pending",
    confidence: float = 0.5,
    published_at: datetime | None = None,
    expires_at: datetime | None = None,
    notes: str | None = None,
) -> BuyingSignal:
    if signal_type not in BUYING_SIGNAL_TYPES:
        raise ValueError(f"signal_type must be one of {BUYING_SIGNAL_TYPES}")
    _validate_evidence(
        evidence_excerpt=evidence_excerpt,
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
    )
    source_type = await _validate_evidence_source(session, company_id, source_record_id)
    if source_type in {"official_registry", "official_bulk_register", "official_lei_registry"}:
        raise ValueError("registry-only records cannot establish buying intent")
    record = BuyingSignal(
        company_id=company_id,
        source_record_id=source_record_id,
        signal_type=signal_type,
        title=title,
        evidence_excerpt=evidence_excerpt.strip(),
        evidence_status=evidence_status,
        review_status=review_status,
        confidence=confidence,
        published_at=published_at,
        expires_at=expires_at,
        notes=notes,
    )
    session.add(record)
    await session.flush()
    session.add(
        CompanyAuditEvent(
            company_id=company_id,
            entity_type="buying_signal",
            entity_id=record.id,
            event_type="buying_signal_created",
            source_record_id=source_record_id,
            after_value={
                "signal_type": signal_type,
                "title": title,
                "evidence_status": evidence_status,
                "review_status": review_status,
                "confidence": confidence,
            },
            note=evidence_excerpt.strip(),
        )
    )
    await session.flush()
    return record
