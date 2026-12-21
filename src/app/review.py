"""Conservative company matching, data-quality scoring and review audit helpers."""

from collections.abc import Sequence
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.industry import normalize_company_name, tags_for_sic_codes
from app.models import (
    MATCH_TYPES,
    REVIEW_DECISIONS,
    WEBSITE_CHECK_STATUSES,
    BuyingSignal,
    Company,
    CompanyAuditEvent,
    CompanyFieldConflict,
    CompanyMatchCandidate,
    CompanyQualitySnapshot,
    CompanyRole,
    CompanyWebsiteCheck,
    ProductFit,
    ReviewDecision,
    ReviewQueueItem,
    SourceRecord,
)


def _domain(url: str | None) -> str | None:
    if not url:
        return None
    candidate = url if "://" in url else f"//{url}"
    hostname = urlparse(candidate).hostname
    if not hostname:
        return None
    hostname = hostname.casefold().rstrip(".")
    return hostname[4:] if hostname.startswith("www.") else hostname


def assess_company_match(
    left: Company, right: Company, *, name_threshold: float = 0.88
) -> dict | None:
    """Return a review candidate only; never merge or auto-select either company."""
    if left.id == right.id:
        return None
    left_domain = _domain(left.website_url)
    right_domain = _domain(right.website_url)
    if left_domain and left_domain == right_domain:
        return {
            "match_type": "domain",
            "similarity": 1.0,
            "reason": f"Both records use the same normalized website domain: {left_domain}",
        }
    if left.country_code != right.country_code:
        return None
    left_name = normalize_company_name(left.legal_name)
    right_name = normalize_company_name(right.legal_name)
    similarity = SequenceMatcher(None, left_name, right_name).ratio()
    if similarity < name_threshold:
        return None
    return {
        "match_type": "name",
        "similarity": round(similarity, 4),
        "reason": "High legal-name similarity within the same registration country.",
    }


def _json_safe(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


async def create_match_candidate(
    session: AsyncSession,
    *,
    company_id: int,
    candidate_company_id: int,
    match_type: str,
    similarity: float,
    reason: str,
    priority: int = 80,
) -> CompanyMatchCandidate:
    if company_id == candidate_company_id:
        raise ValueError("a company cannot be a match candidate for itself")
    if match_type not in MATCH_TYPES:
        raise ValueError(f"match_type must be one of {MATCH_TYPES}")
    if not 0 <= similarity <= 1:
        raise ValueError("similarity must be between 0 and 1")
    if not reason.strip():
        raise ValueError("reason must not be empty")
    company_id, candidate_company_id = sorted((company_id, candidate_company_id))
    existing_result = await session.execute(
        select(CompanyMatchCandidate).where(
            CompanyMatchCandidate.company_id == company_id,
            CompanyMatchCandidate.candidate_company_id == candidate_company_id,
            CompanyMatchCandidate.match_type == match_type,
        )
    )
    existing = existing_result.scalar_one_or_none()
    if existing:
        return existing
    company_result = await session.execute(
        select(Company.id).where(Company.id.in_([company_id, candidate_company_id]))
    )
    if set(company_result.scalars().all()) != {company_id, candidate_company_id}:
        raise ValueError("both company records must exist")
    candidate = CompanyMatchCandidate(
        company_id=company_id,
        candidate_company_id=candidate_company_id,
        match_type=match_type,
        similarity=similarity,
        reason=reason.strip(),
        status="pending",
    )
    session.add(candidate)
    await session.flush()
    session.add(
        ReviewQueueItem(
            company_id=company_id,
            review_type="company_match",
            subject_type="match_candidate",
            subject_id=candidate.id,
            status="pending",
            priority=priority,
            reason=reason.strip(),
        )
    )
    audit_value = {
        "candidate_company_id": candidate_company_id,
        "match_type": match_type,
        "similarity": similarity,
    }
    session.add_all(
        [
            CompanyAuditEvent(
                company_id=company_id,
                entity_type="match_candidate",
                entity_id=candidate.id,
                event_type="match_candidate_created",
                after_value=audit_value,
                note=reason.strip(),
            ),
            CompanyAuditEvent(
                company_id=candidate_company_id,
                entity_type="match_candidate",
                entity_id=candidate.id,
                event_type="match_candidate_created",
                after_value={"company_id": company_id, **audit_value},
                note=reason.strip(),
            ),
        ]
    )
    await session.flush()
    return candidate


async def record_field_conflict(
    session: AsyncSession,
    *,
    company_id: int,
    source_record_id: int,
    field_name: str,
    existing_value,
    incoming_value,
    reason: str,
) -> CompanyFieldConflict | None:
    if not field_name.strip() or not reason.strip():
        raise ValueError("field_name and reason must not be empty")
    if existing_value == incoming_value:
        return None
    source_result = await session.execute(
        select(SourceRecord.id).where(
            SourceRecord.id == source_record_id,
            SourceRecord.company_id == company_id,
        )
    )
    if source_result.scalar_one_or_none() is None:
        raise ValueError("source_record_id must belong to the same company")
    existing_result = await session.execute(
        select(CompanyFieldConflict).where(
            CompanyFieldConflict.company_id == company_id,
            CompanyFieldConflict.field_name == field_name,
            CompanyFieldConflict.source_record_id == source_record_id,
        )
    )
    existing_conflict = existing_result.scalar_one_or_none()
    if existing_conflict:
        return existing_conflict
    before_value = {"value": _json_safe(existing_value)}
    after_value = {"value": _json_safe(incoming_value)}
    conflict = CompanyFieldConflict(
        company_id=company_id,
        field_name=field_name,
        existing_value=before_value,
        incoming_value=after_value,
        source_record_id=source_record_id,
        status="pending",
    )
    session.add(conflict)
    await session.flush()
    session.add(
        ReviewQueueItem(
            company_id=company_id,
            review_type="field_conflict",
            subject_type="field_conflict",
            subject_id=conflict.id,
            status="pending",
            priority=60,
            reason=reason.strip(),
        )
    )
    session.add(
        CompanyAuditEvent(
            company_id=company_id,
            entity_type="field_conflict",
            entity_id=conflict.id,
            event_type="field_conflict_detected",
            source_record_id=source_record_id,
            before_value=before_value,
            after_value=after_value,
            note=reason.strip(),
        )
    )
    await session.flush()
    return conflict


async def record_website_check(
    session: AsyncSession,
    *,
    company_id: int,
    website_url: str,
    status: str,
    final_url: str | None = None,
    http_status: int | None = None,
    robots_allowed: bool | None = None,
    error_message: str | None = None,
    priority: int = 70,
) -> CompanyWebsiteCheck:
    if status not in WEBSITE_CHECK_STATUSES:
        raise ValueError(f"status must be one of {WEBSITE_CHECK_STATUSES}")
    if not website_url.strip():
        raise ValueError("website_url must not be empty")
    check = CompanyWebsiteCheck(
        company_id=company_id,
        website_url=website_url.strip(),
        final_url=final_url,
        status=status,
        http_status=http_status,
        robots_allowed=robots_allowed,
        error_message=error_message,
    )
    session.add(check)
    await session.flush()
    if status != "valid":
        reason = error_message or f"Website validation returned status: {status}"
        session.add(
            ReviewQueueItem(
                company_id=company_id,
                review_type="website_validation",
                subject_type="website_check",
                subject_id=check.id,
                status="pending",
                priority=priority,
                reason=reason,
            )
        )
    session.add(
        CompanyAuditEvent(
            company_id=company_id,
            entity_type="website_check",
            entity_id=check.id,
            event_type="website_checked",
            after_value={
                "website_url": website_url,
                "final_url": final_url,
                "status": status,
                "http_status": http_status,
                "robots_allowed": robots_allowed,
            },
            note=error_message,
        )
    )
    await session.flush()
    return check


def compute_company_quality(
    company: Company,
    *,
    source_records: Sequence[SourceRecord],
    website_checks: Sequence[CompanyWebsiteCheck],
    roles: Sequence[CompanyRole],
    product_fits: Sequence[ProductFit],
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    identity_values = (
        company.country_code,
        company.registry_id,
        company.legal_name,
        company.normalized_name,
        company.registered_address,
        company.company_status,
        company.company_type,
    )
    identity = sum(value not in (None, "", {}, []) for value in identity_values) / len(
        identity_values
    )

    latest_source = max(
        (item.retrieved_at for item in source_records),
        default=None,
    )
    if latest_source is None:
        freshness = 0.0
    else:
        age_days = max(0.0, (now - latest_source).total_seconds() / 86400)
        freshness = max(0.0, 1.0 - age_days / 365.0)

    latest_website_check = max(
        website_checks,
        key=lambda item: item.checked_at,
        default=None,
    )
    if latest_website_check is None:
        website_score = 0.25 if company.website_url else 0.0
    elif latest_website_check.status == "valid":
        age_days = max(
            0.0,
            (now - latest_website_check.checked_at).total_seconds() / 86400,
        )
        website_score = max(0.0, 1.0 - age_days / 180.0)
    elif latest_website_check.status == "blocked":
        website_score = 0.25
    elif latest_website_check.status == "error":
        website_score = 0.1
    else:
        website_score = 0.0

    evidence_score = (
        (1.0 if source_records else 0.0)
        + min(1.0, len(roles) / 2.0)
        + min(1.0, len(product_fits) / 2.0)
    ) / 3.0
    overall = (
        identity * 0.30
        + freshness * 0.25
        + website_score * 0.20
        + evidence_score * 0.25
    )
    issues = []
    if not company.registered_address:
        issues.append("missing_registered_address")
    if not source_records:
        issues.append("no_source_records")
    elif freshness < 0.5:
        issues.append("stale_source_evidence")
    if not company.website_url:
        issues.append("missing_website")
    elif latest_website_check is None:
        issues.append("website_not_validated")
    elif latest_website_check.status != "valid":
        issues.append(f"website_{latest_website_check.status}")
    if not roles:
        issues.append("no_company_role_evidence")
    if not product_fits:
        issues.append("no_product_fit_evidence")

    return {
        "identity_completeness": round(identity, 4),
        "source_freshness": round(freshness, 4),
        "website_validation": round(website_score, 4),
        "evidence_coverage": round(evidence_score, 4),
        "overall_score": round(overall, 4),
        "issues": issues,
    }


async def save_company_quality_snapshot(
    session: AsyncSession, *, company_id: int, scores: dict
) -> CompanyQualitySnapshot:
    snapshot = CompanyQualitySnapshot(company_id=company_id, **scores)
    session.add(snapshot)
    await session.flush()
    return snapshot


async def resolve_review_item(
    session: AsyncSession,
    *,
    review_item_id: int,
    reviewer: str,
    decision: str,
    rationale: str,
    before_value: dict | None = None,
    after_value: dict | None = None,
    now: datetime | None = None,
) -> ReviewQueueItem:
    if decision not in REVIEW_DECISIONS:
        raise ValueError(f"decision must be one of {REVIEW_DECISIONS}")
    if not reviewer.strip() or not rationale.strip():
        raise ValueError("reviewer and rationale must not be empty")
    result = await session.execute(
        select(ReviewQueueItem).where(ReviewQueueItem.id == review_item_id)
    )
    item = result.scalar_one_or_none()
    if item is None:
        raise ValueError("review item not found")
    if item.status in {"accepted", "rejected"}:
        raise ValueError("review item is already resolved")
    now = now or datetime.now(timezone.utc)
    session.add(
        ReviewDecision(
            review_item_id=item.id,
            decision=decision,
            reviewer=reviewer.strip(),
            rationale=rationale.strip(),
            before_value=before_value,
            after_value=after_value,
        )
    )
    if decision == "needs_more_evidence":
        item.status = "in_progress"
    else:
        item.status = decision
        item.resolved_at = now
        subject_models = {
            "match_candidate": CompanyMatchCandidate,
            "field_conflict": CompanyFieldConflict,
            "buying_signal": BuyingSignal,
            "product_fit": ProductFit,
            "company_role": CompanyRole,
        }
        model = subject_models.get(item.subject_type)
        if model:
            subject_result = await session.execute(
                select(model).where(
                    model.id == item.subject_id,
                    model.company_id == item.company_id,
                )
            )
            subject = subject_result.scalar_one_or_none()
            if subject:
                if item.subject_type in {"match_candidate", "field_conflict"}:
                    subject.status = decision
                else:
                    subject.review_status = decision
                if isinstance(subject, CompanyMatchCandidate):
                    subject.reviewed_at = now
                    subject.reviewed_by = reviewer.strip()
                    subject.review_notes = rationale.strip()
                if isinstance(subject, CompanyFieldConflict):
                    subject.resolved_at = now
                    subject.reviewed_by = reviewer.strip()
                    selected = after_value or (
                        subject.incoming_value
                        if decision == "accepted"
                        else subject.existing_value
                    )
                    subject.resolved_value = selected
                    subject.notes = rationale.strip()
                    if isinstance(selected, dict) and "value" in selected:
                        selected_value = selected["value"]
                        company_result = await session.execute(
                            select(Company).where(Company.id == item.company_id)
                        )
                        company = company_result.scalar_one_or_none()
                        allowed_fields = {
                            "legal_name",
                            "company_status",
                            "company_type",
                            "registered_address",
                            "incorporation_date",
                            "sic_codes",
                            "website_url",
                        }
                        if company and subject.field_name in allowed_fields:
                            if subject.field_name == "incorporation_date" and isinstance(
                                selected_value, str
                            ):
                                selected_value = date.fromisoformat(selected_value)
                            setattr(company, subject.field_name, selected_value)
                            if subject.field_name == "legal_name":
                                company.normalized_name = normalize_company_name(
                                    selected_value
                                )
                            elif subject.field_name == "sic_codes":
                                company.sector_tags = tags_for_sic_codes(
                                    selected_value or []
                                )
                            session.add(
                                CompanyAuditEvent(
                                    company_id=company.id,
                                    entity_type="company",
                                    entity_id=company.id,
                                    event_type="company_field_conflict_resolved",
                                    actor=reviewer.strip(),
                                    source_record_id=subject.source_record_id,
                                    before_value=subject.existing_value,
                                    after_value=subject.resolved_value,
                                    note=rationale.strip(),
                                )
                            )
    session.add(
        CompanyAuditEvent(
            company_id=item.company_id,
            entity_type=item.subject_type,
            entity_id=item.subject_id,
            event_type=f"review_{decision}",
            actor=reviewer.strip(),
            before_value=before_value,
            after_value=after_value,
            note=rationale.strip(),
        )
    )
    await session.flush()
    return item


async def get_company_audit_trail(
    session: AsyncSession, *, company_id: int, limit: int = 500
) -> list[CompanyAuditEvent]:
    if not 1 <= limit <= 5000:
        raise ValueError("limit must be between 1 and 5000")
    result = await session.execute(
        select(CompanyAuditEvent)
        .where(CompanyAuditEvent.company_id == company_id)
        .order_by(CompanyAuditEvent.occurred_at.desc(), CompanyAuditEvent.id.desc())
        .limit(limit)
    )
    return list(result.scalars().all())
