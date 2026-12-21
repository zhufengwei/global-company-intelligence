import csv
import io
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_ui import ADMIN_HTML
from app.config import get_settings
from app.db import get_session
from app.models import (
    BuyingSignal,
    CollectionJob,
    Company,
    CompanyAuditEvent,
    CompanyFieldConflict,
    CompanyMatchCandidate,
    CompanyQualitySnapshot,
    CompanyRole,
    CompanyWebsiteCheck,
    DataSource,
    ProductFit,
    ReviewQueueItem,
    SourceRecord,
    SyncRun,
)
from app.review import get_company_audit_trail, resolve_review_item
from app.scheduler import enqueue_manual_job
from app.schemas import CollectionJobCreateRequest, ReviewDecisionRequest


api_key_header = APIKeyHeader(name="X-Admin-API-Key", auto_error=False)
app = FastAPI(
    title="Global Company Intelligence",
    version="0.2.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


async def require_admin(
    api_key: Annotated[str | None, Depends(api_key_header)],
) -> None:
    configured_key = get_settings().admin_api_key
    if not configured_key:
        raise HTTPException(
            status_code=503,
            detail="Internal admin API is not configured. Set ADMIN_API_KEY.",
        )
    if not api_key or not secrets.compare_digest(api_key, configured_key):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing internal API key.",
        )


def _company_filters(
    *,
    country_code: str | None,
    q: str | None,
    sector_code: str | None,
    role_code: str | None,
    signal_type: str | None,
    confidence_min: float | None,
) -> list:
    filters = []
    if country_code:
        filters.append(Company.country_code == country_code.upper())
    if q:
        filters.append(Company.normalized_name.ilike(f"%{q.casefold()}%"))
    if sector_code:
        filters.append(
            select(ProductFit.id)
            .where(
                ProductFit.company_id == Company.id,
                ProductFit.sector_code == sector_code,
            )
            .exists()
        )
    if role_code:
        filters.append(
            select(CompanyRole.id)
            .where(
                CompanyRole.company_id == Company.id,
                CompanyRole.role_code == role_code,
            )
            .exists()
        )
    if signal_type or confidence_min is not None:
        signal_query = select(BuyingSignal.id).where(
            BuyingSignal.company_id == Company.id
        )
        if signal_type:
            signal_query = signal_query.where(BuyingSignal.signal_type == signal_type)
        if confidence_min is not None:
            signal_query = signal_query.where(BuyingSignal.confidence >= confidence_min)
        filters.append(signal_query.exists())
    return filters


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _audit_dict(event: CompanyAuditEvent) -> dict:
    return {
        "id": event.id,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "event_type": event.event_type,
        "actor": event.actor,
        "source_record_id": event.source_record_id,
        "before_value": event.before_value,
        "after_value": event.after_value,
        "note": event.note,
        "occurred_at": event.occurred_at,
    }


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard() -> HTMLResponse:
    # The shell contains no company data; every data request requires the admin key.
    return HTMLResponse(ADMIN_HTML, headers={"Cache-Control": "no-store"})


@app.get("/openapi.json", dependencies=[Depends(require_admin)])
async def protected_openapi() -> dict:
    return app.openapi()


@app.get("/internal/docs", dependencies=[Depends(require_admin)])
async def protected_docs() -> HTMLResponse:
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="Global Company Intelligence · Internal API",
    )


@app.get("/companies", dependencies=[Depends(require_admin)])
@app.get("/api/companies", dependencies=[Depends(require_admin)])
async def list_companies(
    country_code: str | None = Query(default=None, min_length=2, max_length=2),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    sector_code: str | None = Query(default=None, max_length=50),
    role_code: str | None = Query(default=None, max_length=50),
    signal_type: str | None = Query(default=None, max_length=50),
    confidence_min: float | None = Query(default=None, ge=0, le=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict:
    filters = _company_filters(
        country_code=country_code,
        q=q,
        sector_code=sector_code,
        role_code=role_code,
        signal_type=signal_type,
        confidence_min=confidence_min,
    )
    total_result = await session.execute(
        select(func.count(Company.id)).where(*filters)
    )
    result = await session.execute(
        select(Company)
        .where(*filters)
        .order_by(Company.last_seen_at.desc(), Company.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        {
            "id": company.id,
            "country_code": company.country_code,
            "registry_id": company.registry_id,
            "legal_name": company.legal_name,
            "status": company.company_status,
            "company_type": company.company_type,
            "website_url": company.website_url,
            "sector_tags": company.sector_tags,
            "last_seen_at": company.last_seen_at,
        }
        for company in result.scalars()
    ]
    return {
        "total": total_result.scalar_one(),
        "items": items,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/companies/export.csv", dependencies=[Depends(require_admin)])
async def export_companies_csv(
    country_code: str | None = Query(default=None, min_length=2, max_length=2),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    sector_code: str | None = Query(default=None, max_length=50),
    role_code: str | None = Query(default=None, max_length=50),
    signal_type: str | None = Query(default=None, max_length=50),
    confidence_min: float | None = Query(default=None, ge=0, le=1),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    filters = _company_filters(
        country_code=country_code,
        q=q,
        sector_code=sector_code,
        role_code=role_code,
        signal_type=signal_type,
        confidence_min=confidence_min,
    )
    result = await session.execute(
        select(Company)
        .where(*filters)
        .order_by(Company.country_code, Company.legal_name)
        .limit(50000)
    )
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "country_code",
            "registry_id",
            "legal_name",
            "company_status",
            "company_type",
            "website_url",
            "sector_tags",
            "last_seen_at",
        ]
    )
    for company in result.scalars():
        writer.writerow(
            [
                _csv_safe(company.country_code),
                _csv_safe(company.registry_id),
                _csv_safe(company.legal_name),
                _csv_safe(company.company_status),
                _csv_safe(company.company_type),
                _csv_safe(company.website_url),
                _csv_safe(",".join(company.sector_tags or [])),
                _csv_safe(company.last_seen_at.isoformat() if company.last_seen_at else ""),
            ]
        )
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="gci-companies.csv"'},
    )


@app.get("/api/companies/{company_id}", dependencies=[Depends(require_admin)])
async def company_dossier(
    company_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    company_result = await session.execute(
        select(Company).where(Company.id == company_id)
    )
    company = company_result.scalar_one_or_none()
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    sources_result = await session.execute(
        select(SourceRecord)
        .where(SourceRecord.company_id == company_id)
        .order_by(SourceRecord.retrieved_at.desc())
        .limit(100)
    )
    roles_result = await session.execute(
        select(CompanyRole)
        .where(CompanyRole.company_id == company_id)
        .order_by(CompanyRole.observed_at.desc())
    )
    fits_result = await session.execute(
        select(ProductFit)
        .where(ProductFit.company_id == company_id)
        .order_by(ProductFit.observed_at.desc())
    )
    signals_result = await session.execute(
        select(BuyingSignal)
        .where(BuyingSignal.company_id == company_id)
        .order_by(BuyingSignal.observed_at.desc())
    )
    conflicts_result = await session.execute(
        select(CompanyFieldConflict)
        .where(CompanyFieldConflict.company_id == company_id)
        .order_by(CompanyFieldConflict.created_at.desc())
    )
    checks_result = await session.execute(
        select(CompanyWebsiteCheck)
        .where(CompanyWebsiteCheck.company_id == company_id)
        .order_by(CompanyWebsiteCheck.checked_at.desc())
        .limit(30)
    )
    quality_result = await session.execute(
        select(CompanyQualitySnapshot)
        .where(CompanyQualitySnapshot.company_id == company_id)
        .order_by(CompanyQualitySnapshot.computed_at.desc())
        .limit(1)
    )
    candidates_result = await session.execute(
        select(CompanyMatchCandidate)
        .where(
            or_(
                CompanyMatchCandidate.company_id == company_id,
                CompanyMatchCandidate.candidate_company_id == company_id,
            )
        )
        .order_by(CompanyMatchCandidate.created_at.desc())
        .limit(50)
    )
    quality = quality_result.scalars().first()
    return {
        "company": {
            "id": company.id,
            "country_code": company.country_code,
            "registry_id": company.registry_id,
            "legal_name": company.legal_name,
            "normalized_name": company.normalized_name,
            "status": company.company_status,
            "company_type": company.company_type,
            "registered_address": company.registered_address,
            "incorporation_date": company.incorporation_date,
            "sic_codes": company.sic_codes,
            "sector_tags": company.sector_tags,
            "website_url": company.website_url,
            "last_seen_at": company.last_seen_at,
        },
        "sources": [
            {
                "id": item.id,
                "source_name": item.source_name,
                "source_url": item.source_url,
                "source_type": item.source_type,
                "retrieved_at": item.retrieved_at,
                "evidence_note": item.evidence_note,
            }
            for item in sources_result.scalars()
        ],
        "roles": [
            {
                "id": item.id,
                "role_code": item.role_code,
                "evidence_excerpt": item.evidence_excerpt,
                "evidence_status": item.evidence_status,
                "review_status": item.review_status,
                "confidence": item.confidence,
                "source_record_id": item.source_record_id,
            }
            for item in roles_result.scalars()
        ],
        "product_fits": [
            {
                "id": item.id,
                "sector_code": item.sector_code,
                "product_label": item.product_label,
                "evidence_excerpt": item.evidence_excerpt,
                "evidence_status": item.evidence_status,
                "review_status": item.review_status,
                "confidence": item.confidence,
                "source_record_id": item.source_record_id,
            }
            for item in fits_result.scalars()
        ],
        "buying_signals": [
            {
                "id": item.id,
                "signal_type": item.signal_type,
                "title": item.title,
                "evidence_excerpt": item.evidence_excerpt,
                "evidence_status": item.evidence_status,
                "review_status": item.review_status,
                "confidence": item.confidence,
                "published_at": item.published_at,
                "observed_at": item.observed_at,
                "source_record_id": item.source_record_id,
            }
            for item in signals_result.scalars()
        ],
        "conflicts": [
            {
                "id": item.id,
                "field_name": item.field_name,
                "existing_value": item.existing_value,
                "incoming_value": item.incoming_value,
                "resolved_value": item.resolved_value,
                "status": item.status,
                "source_record_id": item.source_record_id,
                "created_at": item.created_at,
            }
            for item in conflicts_result.scalars()
        ],
        "website_checks": [
            {
                "id": item.id,
                "website_url": item.website_url,
                "final_url": item.final_url,
                "status": item.status,
                "http_status": item.http_status,
                "robots_allowed": item.robots_allowed,
                "checked_at": item.checked_at,
                "error_message": item.error_message,
            }
            for item in checks_result.scalars()
        ],
        "quality": (
            {
                "identity_completeness": quality.identity_completeness,
                "source_freshness": quality.source_freshness,
                "website_validation": quality.website_validation,
                "evidence_coverage": quality.evidence_coverage,
                "overall_score": quality.overall_score,
                "issues": quality.issues,
                "computed_at": quality.computed_at,
            }
            if quality
            else None
        ),
        "match_candidates": [
            {
                "id": item.id,
                "company_id": item.company_id,
                "candidate_company_id": item.candidate_company_id,
                "match_type": item.match_type,
                "similarity": item.similarity,
                "reason": item.reason,
                "status": item.status,
            }
            for item in candidates_result.scalars()
        ],
        "audit_trail": [
            _audit_dict(event)
            for event in await get_company_audit_trail(
                session, company_id=company_id, limit=200
            )
        ],
    }


@app.get("/api/admin/summary", dependencies=[Depends(require_admin)])
async def admin_summary(
    session: AsyncSession = Depends(get_session),
) -> dict:
    counts = {}
    for key, model in (
        ("companies", Company),
        ("sources", DataSource),
        ("pending_reviews", ReviewQueueItem),
        ("failed_jobs", CollectionJob),
    ):
        statement = select(func.count(model.id))
        if key == "pending_reviews":
            statement = statement.where(ReviewQueueItem.status.in_(("pending", "in_progress")))
        elif key == "failed_jobs":
            statement = statement.where(CollectionJob.status == "failed")
        result = await session.execute(statement)
        counts[key] = result.scalar_one()
    return counts


@app.get("/api/admin/sources", dependencies=[Depends(require_admin)])
async def list_sources(
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    result = await session.execute(
        select(DataSource).order_by(DataSource.status, DataSource.name)
    )
    return [
        {
            "id": item.id,
            "code": item.code,
            "name": item.name,
            "source_url": item.source_url,
            "domain_key": item.domain_key,
            "country_code": item.country_code,
            "source_type": item.source_type,
            "access_method": item.access_method,
            "terms_url": item.terms_url,
            "robots_required": item.robots_required,
            "status": item.status,
            "enabled": item.enabled,
            "schedule_kind": item.schedule_kind,
            "min_interval_seconds": item.min_interval_seconds,
            "max_requests_per_minute": item.max_requests_per_minute,
            "max_concurrency": item.max_concurrency,
            "next_run_at": item.next_run_at,
            "last_success_at": item.last_success_at,
        }
        for item in result.scalars()
    ]


@app.get("/api/admin/sync-runs", dependencies=[Depends(require_admin)])
async def list_sync_runs(
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    result = await session.execute(
        select(SyncRun).order_by(SyncRun.started_at.desc()).limit(limit)
    )
    return [
        {
            "id": item.id,
            "source_name": item.source_name,
            "query_parameters": item.query_parameters,
            "status": item.status,
            "seen_count": item.seen_count,
            "inserted_count": item.inserted_count,
            "updated_count": item.updated_count,
            "error_message": item.error_message,
            "started_at": item.started_at,
            "finished_at": item.finished_at,
        }
        for item in result.scalars()
    ]


@app.post("/api/admin/jobs", dependencies=[Depends(require_admin)])
async def enqueue_collection_job(
    payload: CollectionJobCreateRequest,
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        job = await enqueue_manual_job(
            session,
            source_code=payload.source_code,
            parameters=payload.parameters,
            priority=payload.priority,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return {
        "id": job.id,
        "source_id": job.source_id,
        "job_type": job.job_type,
        "status": job.status,
        "priority": job.priority,
        "run_after": job.run_after,
    }


@app.get("/api/admin/jobs", dependencies=[Depends(require_admin)])
async def list_collection_jobs(
    limit: int = Query(default=100, ge=1, le=500),
    status: str | None = Query(default=None, max_length=20),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    statement = (
        select(CollectionJob, DataSource.code)
        .join(DataSource, DataSource.id == CollectionJob.source_id)
        .order_by(CollectionJob.created_at.desc())
        .limit(limit)
    )
    if status:
        statement = statement.where(CollectionJob.status == status)
    result = await session.execute(statement)
    return [
        {
            "id": job.id,
            "source_id": job.source_id,
            "source_code": source_code,
            "job_type": job.job_type,
            "status": job.status,
            "priority": job.priority,
            "run_after": job.run_after,
            "attempt_count": job.attempt_count,
            "max_attempts": job.max_attempts,
            "checkpoint": job.checkpoint,
            "metrics": job.metrics,
            "error_class": job.error_class,
            "error_message": job.error_message,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
        }
        for job, source_code in result
    ]


@app.get("/api/admin/review-queue", dependencies=[Depends(require_admin)])
async def list_review_queue(
    status: str | None = Query(default="pending", max_length=20),
    review_type: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    statement = (
        select(ReviewQueueItem, Company)
        .join(Company, Company.id == ReviewQueueItem.company_id)
        .order_by(ReviewQueueItem.priority, ReviewQueueItem.created_at)
        .limit(limit)
    )
    if status:
        statement = statement.where(ReviewQueueItem.status == status)
    if review_type:
        statement = statement.where(ReviewQueueItem.review_type == review_type)
    result = await session.execute(statement)
    return [
        {
            "id": item.id,
            "company_id": company.id,
            "company_name": company.legal_name,
            "country_code": company.country_code,
            "registry_id": company.registry_id,
            "review_type": item.review_type,
            "subject_type": item.subject_type,
            "subject_id": item.subject_id,
            "status": item.status,
            "priority": item.priority,
            "reason": item.reason,
            "assigned_to": item.assigned_to,
            "created_at": item.created_at,
        }
        for item, company in result
    ]


@app.post(
    "/api/admin/review-queue/{review_item_id}/decision",
    dependencies=[Depends(require_admin)],
)
async def decide_review_item(
    review_item_id: int,
    payload: ReviewDecisionRequest,
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        item = await resolve_review_item(
            session,
            review_item_id=review_item_id,
            reviewer=payload.reviewer,
            decision=payload.decision,
            rationale=payload.rationale,
            before_value=payload.before_value,
            after_value=payload.after_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return {
        "id": item.id,
        "status": item.status,
        "resolved_at": item.resolved_at,
    }


@app.get("/api/admin/audit/{company_id}", dependencies=[Depends(require_admin)])
async def company_audit(
    company_id: int,
    limit: int = Query(default=200, ge=1, le=5000),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    return [
        _audit_dict(event)
        for event in await get_company_audit_trail(
            session, company_id=company_id, limit=limit
        )
    ]
