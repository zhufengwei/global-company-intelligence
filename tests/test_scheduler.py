from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.scheduler import (
    SOURCE_CATALOG_SEEDS,
    next_scheduled_at,
    fail_job,
    heartbeat_job,
    retry_delay_seconds,
    requeue_stale_jobs,
    seed_sources,
)


def test_daily_and_weekly_schedules_advance_from_the_previous_run():
    current = datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc)
    assert next_scheduled_at(current, "daily") == datetime(
        2026, 12, 22, 8, 30, tzinfo=timezone.utc
    )
    assert next_scheduled_at(current, "weekly") == datetime(
        2026, 12, 28, 8, 30, tzinfo=timezone.utc
    )


def test_monthly_schedule_clamps_to_last_day_and_handles_leap_year():
    january_31 = datetime(2027, 1, 31, 9, 0, tzinfo=timezone.utc)
    february_28 = datetime(2027, 2, 28, 9, 0, tzinfo=timezone.utc)
    leap_january_31 = datetime(2028, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert next_scheduled_at(january_31, "monthly") == february_28
    assert next_scheduled_at(leap_january_31, "monthly") == datetime(
        2028, 2, 29, 9, 0, tzinfo=timezone.utc
    )


def test_manual_sources_are_not_automatically_scheduled():
    current = datetime(2026, 12, 21, tzinfo=timezone.utc)
    assert next_scheduled_at(current, "manual") is None
    with pytest.raises(ValueError, match="Unsupported"):
        next_scheduled_at(current, "quarterly")


def test_retry_backoff_is_exponential_and_capped():
    assert retry_delay_seconds(1) == 60
    assert retry_delay_seconds(2) == 120
    assert retry_delay_seconds(3) == 240
    assert retry_delay_seconds(20) == 3600


def test_source_catalog_keeps_unverified_sources_disabled():
    assert {item["code"] for item in SOURCE_CATALOG_SEEDS} == {
        "companies_house_search",
        "companies_house_bulk_snapshot",
        "gleif_lei_search",
        "abn_lookup_search",
    }
    assert all(item["schedule_kind"] in {"manual", "daily", "weekly", "monthly"} for item in SOURCE_CATALOG_SEEDS)
    assert next(
        item for item in SOURCE_CATALOG_SEEDS
        if item["code"] == "companies_house_bulk_snapshot"
    )["schedule_kind"] == "monthly"



class FakeSchedulerSession:
    def __init__(self, jobs):
        self.jobs = jobs
        self.flush_count = 0

    async def execute(self, statement):
        return SimpleNamespace(scalars=lambda: iter(self.jobs))

    async def flush(self):
        self.flush_count += 1


@pytest.mark.asyncio
async def test_stale_running_job_is_requeued_with_checkpoint_preserved():
    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    checkpoint = {"page": 4, "last_seen_id": "ABC123"}
    job = SimpleNamespace(
        status="running",
        locked_at=now - timedelta(minutes=30),
        locked_by="worker-lost",
        attempt_count=1,
        max_attempts=3,
        run_after=now,
        finished_at=None,
        error_class=None,
        error_message=None,
        checkpoint=checkpoint,
    )
    session = FakeSchedulerSession([job])
    recovered = await requeue_stale_jobs(session, stale_after_seconds=900, now=now)
    assert recovered == 1
    assert job.status == "retry_wait"
    assert job.locked_by is None
    assert job.locked_at is None
    assert job.run_after == now + timedelta(seconds=60)
    assert job.checkpoint == checkpoint
    assert job.error_class == "WorkerLeaseExpired"


@pytest.mark.asyncio
async def test_stale_job_at_max_attempts_is_failed():
    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    job = SimpleNamespace(
        status="running",
        locked_at=now - timedelta(hours=1),
        locked_by="worker-lost",
        attempt_count=3,
        max_attempts=3,
        run_after=now,
        finished_at=None,
        error_class=None,
        error_message=None,
        checkpoint={},
    )
    session = FakeSchedulerSession([job])
    recovered = await requeue_stale_jobs(session, now=now)
    assert recovered == 1
    assert job.status == "failed"
    assert job.finished_at == now
    assert job.locked_by is None



class FakeSeedSession:
    def __init__(self):
        self.sources = {}

    async def execute(self, statement):
        code = next(iter(statement.compile().params.values()))
        return SimpleNamespace(scalar_one_or_none=lambda: self.sources.get(code))

    def add(self, source):
        self.sources[source.code] = source

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_source_catalog_seed_is_idempotent_and_preserves_operator_activation():
    session = FakeSeedSession()
    created, updated = await seed_sources(session)
    assert (created, updated) == (4, 0)
    source = session.sources["companies_house_search"]
    assert source.status == "discovered"
    assert source.enabled is False
    assert session.sources["companies_house_bulk_snapshot"].next_run_at is not None
    assert session.sources["companies_house_search"].next_run_at is None

    source.status = "operational"
    source.enabled = True
    created, updated = await seed_sources(session)
    assert (created, updated) == (0, 4)
    assert source.status == "operational"
    assert source.enabled is True



@pytest.mark.asyncio
async def test_failed_job_persists_error_and_checkpoint_for_retry():
    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    checkpoint = {"page": 8, "cursor": "next-page-token"}
    job = SimpleNamespace(
        status="running",
        attempt_count=2,
        max_attempts=4,
        run_after=now,
        locked_by="worker-1",
        locked_at=now,
        error_class=None,
        error_message=None,
        checkpoint={},
        finished_at=None,
    )
    session = FakeSchedulerSession([])
    await fail_job(
        session,
        job,
        RuntimeError("temporary upstream error"),
        checkpoint=checkpoint,
        now=now,
    )
    assert job.status == "retry_wait"
    assert job.run_after == now + timedelta(seconds=120)
    assert job.error_class == "RuntimeError"
    assert job.error_message == "temporary upstream error"
    assert job.checkpoint == checkpoint
    assert job.locked_by is None



@pytest.mark.asyncio
async def test_only_current_worker_can_extend_running_job_lease():
    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    job = SimpleNamespace(status="running", locked_by="worker-1", locked_at=now)
    session = FakeSchedulerSession([])
    await heartbeat_job(
        session,
        job,
        worker_id="worker-1",
        now=now + timedelta(minutes=1),
    )
    assert job.locked_at == now + timedelta(minutes=1)
    with pytest.raises(ValueError, match="current worker"):
        await heartbeat_job(session, job, worker_id="worker-2", now=now)
