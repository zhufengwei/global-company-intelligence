"""Database-backed source catalog, scheduler and resumable collection queue."""

import calendar
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CollectionJob, DataSource


SOURCE_CATALOG_SEEDS = (
    {
        "code": "companies_house_search",
        "name": "Companies House Search API",
        "source_url": "https://api.company-information.service.gov.uk",
        "domain_key": "api.company-information.service.gov.uk",
        "country_code": "GB",
        "source_type": "official_registry",
        "access_method": "api",
        "robots_required": False,
        "min_interval_seconds": 0.5,
        "max_requests_per_minute": 120,
        "max_concurrency": 1,
        "schedule_kind": "manual",
        "covered_sector_codes": [],
        "default_parameters": {},
    },
    {
        "code": "companies_house_bulk_snapshot",
        "name": "Companies House Free Company Data Product",
        "source_url": "https://download.companieshouse.gov.uk/en_output.html",
        "domain_key": "download.companieshouse.gov.uk",
        "country_code": "GB",
        "source_type": "official_bulk_register",
        "access_method": "bulk",
        "robots_required": False,
        "min_interval_seconds": 5.0,
        "max_requests_per_minute": 10,
        "max_concurrency": 1,
        "schedule_kind": "monthly",
        "covered_sector_codes": [],
        "default_parameters": {},
    },
    {
        "code": "abn_lookup_search",
        "name": "Australian Business Register ABN Lookup",
        "source_url": "https://abr.business.gov.au/abrxmlsearch/AbrXmlSearch.asmx",
        "domain_key": "abr.business.gov.au",
        "country_code": "AU",
        "source_type": "official_registry",
        "access_method": "api",
        "robots_required": False,
        "min_interval_seconds": 2.0,
        "max_requests_per_minute": 30,
        "max_concurrency": 1,
        "schedule_kind": "manual",
        "covered_sector_codes": [],
        "default_parameters": {},
    },
    {
        "code": "gleif_lei_search",
        "name": "GLEIF Global LEI Index API",
        "source_url": "https://api.gleif.org/api/v1",
        "domain_key": "api.gleif.org",
        "country_code": None,
        "source_type": "official_lei_registry",
        "access_method": "api",
        "terms_url": "https://www.gleif.org/en/lei-data/access-and-use-lei-data",
        "robots_required": False,
        "min_interval_seconds": 1.05,
        "max_requests_per_minute": 57,
        "max_concurrency": 1,
        "schedule_kind": "manual",
        "covered_sector_codes": [],
        "default_parameters": {},
    },
)


def next_scheduled_at(current: datetime, schedule_kind: str) -> datetime | None:
    if schedule_kind == "manual":
        return None
    if schedule_kind == "daily":
        return current + timedelta(days=1)
    if schedule_kind == "weekly":
        return current + timedelta(days=7)
    if schedule_kind == "monthly":
        month = current.month + 1
        year = current.year
        if month == 13:
            month = 1
            year += 1
        day = min(current.day, calendar.monthrange(year, month)[1])
        return current.replace(year=year, month=month, day=day)
    raise ValueError(f"Unsupported schedule_kind: {schedule_kind}")


def retry_delay_seconds(attempt_count: int, *, base_seconds: int = 60) -> int:
    if attempt_count < 1:
        return base_seconds
    return min(3600, base_seconds * (2 ** (attempt_count - 1)))


async def seed_sources(session: AsyncSession) -> tuple[int, int]:
    """Idempotently add known source metadata without activating unverified sources."""
    created = updated = 0
    for seed in SOURCE_CATALOG_SEEDS:
        result = await session.execute(
            select(DataSource).where(DataSource.code == seed["code"])
        )
        source = result.scalar_one_or_none()
        if source is None:
            source = DataSource(
                **seed,
                status="discovered",
                enabled=False,
            )
            session.add(source)
            if source.schedule_kind != "manual":
                source.next_run_at = datetime.now(timezone.utc)
            created += 1
            continue
        for field, value in seed.items():
            if field not in {"code", "schedule_kind", "default_parameters"}:
                setattr(source, field, value)
        if source.schedule_kind != "manual" and source.next_run_at is None:
            source.next_run_at = datetime.now(timezone.utc)
        updated += 1
    await session.flush()
    return created, updated


async def enqueue_due_jobs(
    session: AsyncSession, *, now: datetime | None = None
) -> int:
    now = now or datetime.now(timezone.utc)
    result = await session.execute(
        select(DataSource)
        .where(
            DataSource.enabled.is_(True),
            DataSource.status == "operational",
            DataSource.schedule_kind != "manual",
            DataSource.next_run_at.is_not(None),
            DataSource.next_run_at <= now,
        )
        .order_by(DataSource.next_run_at, DataSource.id)
        .with_for_update(skip_locked=True)
    )
    created = 0
    for source in result.scalars():
        pending_result = await session.execute(
            select(CollectionJob.id)
            .where(
                CollectionJob.source_id == source.id,
                CollectionJob.status.in_(("queued", "running", "retry_wait")),
            )
            .limit(1)
        )
        if pending_result.scalar_one_or_none() is None:
            session.add(
                CollectionJob(
                    source_id=source.id,
                    job_type="scheduled_collection",
                    status="queued",
                    priority=100,
                    run_after=now,
                    parameters=dict(source.default_parameters or {}),
                )
            )
            created += 1
        source.next_run_at = next_scheduled_at(now, source.schedule_kind)
    await session.flush()
    return created


async def claim_next_job(
    session: AsyncSession, *, worker_id: str, now: datetime | None = None
) -> CollectionJob | None:
    if not worker_id.strip():
        raise ValueError("worker_id must not be empty")
    now = now or datetime.now(timezone.utc)
    result = await session.execute(
        select(CollectionJob, DataSource)
        .join(DataSource, DataSource.id == CollectionJob.source_id)
        .where(
            CollectionJob.status.in_(("queued", "retry_wait")),
            CollectionJob.run_after <= now,
            DataSource.enabled.is_(True),
            DataSource.status == "operational",
        )
        .order_by(CollectionJob.priority, CollectionJob.run_after, CollectionJob.id)
        .with_for_update(skip_locked=True, of=CollectionJob)
        .limit(50)
    )
    for job, source in result.all():
        domain_count_result = await session.execute(
            select(func.count(DataSource.id)).where(
                DataSource.domain_key == source.domain_key
            )
        )
        domain_count = domain_count_result.scalar_one()
        domain_lock_result = await session.execute(
            select(DataSource)
            .where(DataSource.domain_key == source.domain_key)
            .order_by(DataSource.id)
            .with_for_update(skip_locked=True)
        )
        domain_sources = domain_lock_result.scalars().all()
        if len(domain_sources) != domain_count:
            continue
        locked_source = next(
            (item for item in domain_sources if item.id == source.id), None
        )
        if locked_source is None:
            continue
        min_interval = max(
            max(item.min_interval_seconds for item in domain_sources),
            60.0 / min(item.max_requests_per_minute for item in domain_sources),
        )
        last_request_at = max(
            (item.last_request_at for item in domain_sources if item.last_request_at),
            default=None,
        )
        if last_request_at and now < last_request_at + timedelta(seconds=min_interval):
            continue
        max_concurrency = min(item.max_concurrency for item in domain_sources)
        running_result = await session.execute(
            select(CollectionJob.id)
            .join(DataSource, DataSource.id == CollectionJob.source_id)
            .where(
                DataSource.domain_key == source.domain_key,
                CollectionJob.status == "running",
            )
            .limit(max_concurrency)
        )
        if len(running_result.scalars().all()) >= max_concurrency:
            continue
        job.status = "running"
        job.attempt_count += 1
        job.locked_by = worker_id
        job.locked_at = now
        job.started_at = job.started_at or now
        for domain_source in domain_sources:
            domain_source.last_request_at = now
        await session.flush()
        return job
    return None


async def complete_job(
    session: AsyncSession,
    job: CollectionJob,
    *,
    metrics: dict | None = None,
    checkpoint: dict | None = None,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(timezone.utc)
    job.status = "completed"
    job.metrics = metrics or {}
    if checkpoint is not None:
        job.checkpoint = checkpoint
    job.finished_at = now
    job.error_class = None
    job.error_message = None
    job.locked_by = None
    job.locked_at = None
    source_result = await session.execute(
        select(DataSource).where(DataSource.id == job.source_id)
    )
    source = source_result.scalar_one_or_none()
    if source:
        source.last_success_at = now
    await session.flush()


async def fail_job(
    session: AsyncSession,
    job: CollectionJob,
    error: Exception,
    *,
    checkpoint: dict | None = None,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(timezone.utc)
    job.error_class = type(error).__name__
    job.error_message = str(error)[:4000]
    if checkpoint is not None:
        job.checkpoint = checkpoint
    job.locked_by = None
    job.locked_at = None
    if job.attempt_count < job.max_attempts:
        job.status = "retry_wait"
        job.run_after = now + timedelta(
            seconds=retry_delay_seconds(job.attempt_count)
        )
    else:
        job.status = "failed"
        job.finished_at = now
    await session.flush()



async def heartbeat_job(
    session: AsyncSession,
    job: CollectionJob,
    *,
    worker_id: str,
    now: datetime | None = None,
) -> None:
    if job.status != "running" or job.locked_by != worker_id:
        raise ValueError("only the job's current worker may extend its lease")
    job.locked_at = now or datetime.now(timezone.utc)
    await session.flush()


async def requeue_stale_jobs(
    session: AsyncSession,
    *,
    stale_after_seconds: int = 900,
    now: datetime | None = None,
) -> int:
    if stale_after_seconds < 1:
        raise ValueError("stale_after_seconds must be positive")
    now = now or datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=stale_after_seconds)
    result = await session.execute(
        select(CollectionJob)
        .where(
            CollectionJob.status == "running",
            CollectionJob.locked_at.is_not(None),
            CollectionJob.locked_at <= stale_before,
        )
        .order_by(CollectionJob.locked_at, CollectionJob.id)
        .with_for_update(skip_locked=True)
    )
    recovered = 0
    for job in result.scalars():
        job.error_class = "WorkerLeaseExpired"
        job.error_message = (
            "Worker lease expired; the job can resume from its saved checkpoint."
        )
        job.locked_by = None
        job.locked_at = None
        if job.attempt_count < job.max_attempts:
            job.status = "retry_wait"
            job.run_after = now + timedelta(
                seconds=retry_delay_seconds(job.attempt_count)
            )
        else:
            job.status = "failed"
            job.finished_at = now
        recovered += 1
    await session.flush()
    return recovered


async def enqueue_manual_job(
    session: AsyncSession,
    *,
    source_code: str,
    parameters: dict | None = None,
    priority: int = 100,
    now: datetime | None = None,
) -> CollectionJob:
    """Queue a one-off run only for a source an operator has activated."""
    if not source_code.strip():
        raise ValueError("source_code must not be empty")
    if priority < 0:
        raise ValueError("priority must be non-negative")
    if parameters is not None and not isinstance(parameters, dict):
        raise ValueError("parameters must be a JSON object")
    result = await session.execute(
        select(DataSource)
        .where(DataSource.code == source_code)
        .with_for_update()
    )
    source = result.scalar_one_or_none()
    if source is None:
        raise ValueError("data source not found")
    if not source.enabled or source.status != "operational":
        raise ValueError("data source must be enabled and operational before enqueue")
    pending_result = await session.execute(
        select(CollectionJob.id)
        .where(
            CollectionJob.source_id == source.id,
            CollectionJob.status.in_(("queued", "running", "retry_wait")),
        )
        .limit(1)
    )
    if pending_result.scalar_one_or_none() is not None:
        raise ValueError("this source already has a pending or running job")
    job = CollectionJob(
        source_id=source.id,
        job_type="scheduled_collection",
        status="queued",
        priority=priority,
        run_after=now or datetime.now(timezone.utc),
        parameters=dict(parameters or {}),
    )
    session.add(job)
    await session.flush()
    return job
