from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.scheduler import claim_next_job, enqueue_manual_job
from app.worker import dispatch_collection_job, run_worker


class FakeResult:
    def __init__(self, *, scalar=None, rows=None, scalars=None):
        self.scalar = scalar
        self.rows = rows or []
        self.scalar_values = scalars or []

    def all(self):
        return self.rows

    def scalar_one(self):
        return self.scalar

    def scalar_one_or_none(self):
        return self.scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self.scalar_values)


class FakeSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.added = []
        self.flush_count = 0

    async def execute(self, statement):
        if not self.responses:
            raise AssertionError("unexpected database query")
        return self.responses.pop(0)

    def add(self, item):
        self.added.append(item)

    async def flush(self):
        self.flush_count += 1
        for item in self.added:
            if getattr(item, "id", None) is None:
                item.id = 101


@pytest.mark.asyncio
async def test_claim_next_job_respects_source_domain_policy_and_sets_lease():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    job = SimpleNamespace(
        id=55,
        status="queued",
        run_after=now,
        priority=100,
        attempt_count=0,
        locked_by=None,
        locked_at=None,
        started_at=None,
    )
    source = SimpleNamespace(
        id=9,
        domain_key="registry.example",
        min_interval_seconds=2.0,
        max_requests_per_minute=30,
        max_concurrency=1,
        last_request_at=None,
        enabled=True,
        status="operational",
    )
    session = FakeSession(
        responses=[
            FakeResult(rows=[(job, source)]),
            FakeResult(scalar=1),
            FakeResult(scalars=[source]),
            FakeResult(scalars=[]),
        ]
    )
    claimed = await claim_next_job(session, worker_id="worker-a", now=now)
    assert claimed is job
    assert job.status == "running"
    assert job.attempt_count == 1
    assert job.locked_by == "worker-a"
    assert job.locked_at == now
    assert job.started_at == now
    assert source.last_request_at == now


@pytest.mark.asyncio
async def test_manual_job_enqueue_requires_activated_source():
    source = SimpleNamespace(id=3, enabled=True, status="operational")
    session = FakeSession(
        responses=[
            FakeResult(scalar=source),
            FakeResult(scalar=None),
        ]
    )
    job = await enqueue_manual_job(
        session,
        source_code="gleif_lei_search",
        parameters={"name": "Example Holdings", "limit": 50},
        priority=25,
    )
    assert job.source_id == 3
    assert job.job_type == "scheduled_collection"
    assert job.status == "queued"
    assert job.priority == 25
    assert job.parameters == {"name": "Example Holdings", "limit": 50}


@pytest.mark.asyncio
async def test_manual_job_enqueue_rejects_discovered_disabled_source():
    source = SimpleNamespace(id=3, enabled=False, status="discovered")
    session = FakeSession(responses=[FakeResult(scalar=source)])
    with pytest.raises(ValueError, match="enabled and operational"):
        await enqueue_manual_job(
            session,
            source_code="abn_lookup_search",
            parameters={"name": "Example"},
        )


@pytest.mark.asyncio
async def test_worker_dispatch_refuses_unactivated_source():
    job = SimpleNamespace(job_type="scheduled_collection", parameters={})
    source = SimpleNamespace(
        code="gleif_lei_search",
        enabled=False,
        status="discovered",
        default_parameters={},
    )
    with pytest.raises(ValueError, match="enabled and operational"):
        await dispatch_collection_job(
            FakeSession(), job, source, worker_id="worker-a"
        )


@pytest.mark.asyncio
async def test_worker_poll_interval_has_a_safe_minimum():
    with pytest.raises(ValueError, match="at least 0.5"):
        await run_worker("worker-a", poll_seconds=0.1, once=True)
