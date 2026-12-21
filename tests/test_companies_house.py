import io
import os
import zipfile
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import respx
from sqlalchemy import delete, select

from app.cli import resolve_bulk_files
from app.db import SessionLocal
from app.ingest import bulk_upsert_company_batch
from app.models import (
    CollectionJob,
    Company,
    CompanyAuditEvent,
    CompanyFieldConflict,
    DataSource,
    ReviewQueueItem,
    SourceRecord,
)
from app.scheduler import claim_next_job, complete_job, enqueue_due_jobs
from app.sources.companies_house import BASE_URL, CompaniesHouseClient
from app.sources.companies_house_bulk import (
    DownloadedSnapshot,
    SnapshotFile,
    download_snapshot_file,
    parse_snapshot_index,
)
from app.sources.uk_bulk_csv import iter_companies_house_zip


@pytest.mark.asyncio
@respx.mock
async def test_search_uses_official_endpoint():
    route = respx.get(f"{BASE_URL}/search/companies").mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"company_number": "123", "title": "Example Ltd"}]},
        )
    )
    client = CompaniesHouseClient("test-key")
    try:
        payload = await client.search_companies("Example", items_per_page=10)
        assert route.called
        assert payload["items"][0]["company_number"] == "123"
    finally:
        await client.close()


def test_api_key_required():
    with pytest.raises(ValueError):
        CompaniesHouseClient(" ")


@pytest.mark.asyncio
async def test_query_required():
    client = CompaniesHouseClient("test-key")
    try:
        with pytest.raises(ValueError):
            await client.search_companies(" ")
    finally:
        await client.close()


def test_latest_single_snapshot_is_preferred():
    html = """
    <a href="BasicCompanyDataAsOneFile-2026-11-20.zip">older</a>
    <a href="BasicCompanyDataAsOneFile-2026-12-20.zip">latest</a>
    <a href="BasicCompanyData-2026-12-20-part1_2.zip">part one</a>
    <a href="BasicCompanyData-2026-12-20-part2_2.zip">part two</a>
    """
    files = parse_snapshot_index(html)
    assert len(files) == 1
    assert files[0].snapshot_date == date(2026, 12, 20)
    assert files[0].filename == "BasicCompanyDataAsOneFile-2026-12-20.zip"


def test_split_snapshot_requires_all_parts():
    html = """
    <a href="BasicCompanyData-2026-12-20-part1_2.zip">part one</a>
    <a href="BasicCompanyData-2026-12-20-part2_2.zip">part two</a>
    """
    files = parse_snapshot_index(html)
    assert [item.part_number for item in files] == [1, 2]


def test_external_download_hosts_are_ignored():
    html = '<a href="https://example.com/BasicCompanyDataAsOneFile-2026-12-20.zip">bad</a>'
    with pytest.raises(ValueError):
        parse_snapshot_index(html)


def _zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "sample.csv",
            "CompanyName,CompanyNumber,CompanyStatus,CompanyCategory,IncorporationDate,SICCode.SicText_1\n"
            "Example Ltd,01234567,active,Private limited company,2020-01-02,35130 - Distribution\n",
        )
    return buffer.getvalue()


def test_zip_parser_streams_csv_member(tmp_path):
    path = tmp_path / "snapshot.zip"
    path.write_bytes(_zip_bytes())
    row = next(iter_companies_house_zip(path))
    assert row["registry_id"] == "01234567"
    assert row["sic_codes"] == ["35130"]


@pytest.mark.asyncio
@respx.mock
async def test_download_snapshot_validates_zip_and_hash(tmp_path):
    snapshot = SnapshotFile(
        snapshot_date=date(2026, 12, 20),
        filename="BasicCompanyDataAsOneFile-2026-12-20.zip",
        url="https://download.companieshouse.gov.uk/BasicCompanyDataAsOneFile-2026-12-20.zip",
    )
    respx.get(snapshot.url).mock(return_value=httpx.Response(200, content=_zip_bytes()))
    result = await download_snapshot_file(snapshot, tmp_path)
    assert isinstance(result, DownloadedSnapshot)
    assert result.path.is_file()
    assert result.size_bytes > 0
    assert len(result.sha256) == 64


def test_directory_import_selects_only_latest_snapshot(tmp_path):
    older = tmp_path / "BasicCompanyDataAsOneFile-2026-11-20.zip"
    latest = tmp_path / "BasicCompanyDataAsOneFile-2026-12-20.zip"
    older.touch()
    latest.touch()
    selected = resolve_bulk_files(tmp_path, "2026-12-20")
    assert selected == [latest]


@pytest.mark.asyncio
async def test_bulk_upsert_insert_then_update():
    if not os.getenv("DATABASE_URL"):
        pytest.skip("PostgreSQL integration test requires DATABASE_URL")
    registry_id = "GCI_TEST_0001"
    async with SessionLocal() as session:
        company_result = await session.execute(
            select(Company).where(
                Company.country_code == "GB",
                Company.registry_id == registry_id,
            )
        )
        old_company = company_result.scalar_one_or_none()
        if old_company:
            await session.execute(
                delete(CompanyAuditEvent).where(
                    CompanyAuditEvent.company_id == old_company.id
                )
            )
            await session.execute(
                delete(ReviewQueueItem).where(
                    ReviewQueueItem.company_id == old_company.id
                )
            )
            await session.execute(
                delete(CompanyFieldConflict).where(
                    CompanyFieldConflict.company_id == old_company.id
                )
            )
            await session.execute(
                delete(SourceRecord).where(SourceRecord.company_id == old_company.id)
            )
            await session.delete(old_company)
            await session.commit()

        row = {
            "country_code": "GB",
            "registry_id": registry_id,
            "legal_name": "GCI Test Company Ltd",
            "company_status": "active",
            "company_type": "ltd",
            "registered_address": {"posttown": "London"},
            "incorporation_date": date(2020, 1, 2),
            "sic_codes": ["35130"],
            "source_url": "https://api.gleif.org/api/v1/lei-records/TEST00000000000000001",
            "evidence_note": "GLEIF Level 1 reference record.",
        }
        counts = await bulk_upsert_company_batch(
            session,
            [row],
            source_name="GLEIF CI test",
            source_type="official_lei_registry",
            snapshot_date="2026-12-20",
        )
        assert counts == (1, 1, 0)
        await session.commit()

        company_result = await session.execute(
            select(Company).where(
                Company.country_code == "GB",
                Company.registry_id == registry_id,
            )
        )
        company = company_result.scalar_one()
        source_result = await session.execute(
            select(SourceRecord).where(SourceRecord.company_id == company.id)
        )
        source = source_result.scalar_one()
        assert source.source_url == row["source_url"]
        assert source.evidence_note == row["evidence_note"]

        row["legal_name"] = "GCI Test Company Updated Ltd"
        counts = await bulk_upsert_company_batch(
            session,
            [row],
            source_name="GLEIF CI test",
            source_type="official_lei_registry",
            snapshot_date="2026-12-20",
        )
        assert counts == (1, 0, 1)
        await session.commit()

        result = await session.execute(
            select(Company).where(
                Company.country_code == "GB",
                Company.registry_id == registry_id,
            )
        )
        company = result.scalar_one()
        await session.refresh(company)
        assert company.legal_name == "GCI Test Company Updated Ltd"

        row["legal_name"] = "GCI Alternate Name Ltd"
        row["source_url"] = "https://alternate.example/company/gci-test"
        row["evidence_note"] = "Public company website profile."
        counts = await bulk_upsert_company_batch(
            session,
            [row],
            source_name="Alternate Public Source",
            source_type="public_website",
            snapshot_date="2026-12-20",
        )
        assert counts == (1, 0, 1)
        await session.commit()
        company_result = await session.execute(
            select(Company).where(
                Company.country_code == "GB",
                Company.registry_id == registry_id,
            )
        )
        company = company_result.scalar_one()
        await session.refresh(company)
        assert company.legal_name == "GCI Test Company Updated Ltd"

        conflict_result = await session.execute(
            select(CompanyFieldConflict).where(
                CompanyFieldConflict.company_id == company.id,
                CompanyFieldConflict.field_name == "legal_name",
            )
        )
        conflict = conflict_result.scalar_one()
        assert conflict.existing_value == {"value": "GCI Test Company Updated Ltd"}
        assert conflict.incoming_value == {"value": "GCI Alternate Name Ltd"}
        review_result = await session.execute(
            select(ReviewQueueItem).where(
                ReviewQueueItem.company_id == company.id,
                ReviewQueueItem.subject_id == conflict.id,
            )
        )
        assert review_result.scalar_one().status == "pending"

        await session.execute(
            delete(CompanyAuditEvent).where(CompanyAuditEvent.company_id == company.id)
        )
        await session.execute(
            delete(ReviewQueueItem).where(ReviewQueueItem.company_id == company.id)
        )
        await session.execute(
            delete(CompanyFieldConflict).where(
                CompanyFieldConflict.company_id == company.id
            )
        )
        await session.execute(delete(SourceRecord).where(SourceRecord.company_id == company.id))
        await session.delete(company)
        await session.commit()

        now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
        source_values = {
            "name": "CI scheduler source",
            "source_url": "https://shared-ci.example/api",
            "domain_key": "shared-ci.example",
            "country_code": "GB",
            "source_type": "test",
            "access_method": "api",
            "robots_required": False,
            "min_interval_seconds": 1.0,
            "max_requests_per_minute": 60,
            "max_concurrency": 1,
            "enabled": True,
            "status": "operational",
            "covered_sector_codes": [],
            "default_parameters": {},
        }
        source = DataSource(
            code="ci_scheduler_source",
            schedule_kind="daily",
            next_run_at=now - timedelta(days=1),
            **source_values,
        )
        peer_source = DataSource(
            code="ci_scheduler_peer",
            schedule_kind="manual",
            next_run_at=None,
            **source_values,
        )
        session.add_all([source, peer_source])
        await session.flush()

        assert await enqueue_due_jobs(session, now=now) == 1
        await session.commit()
        job_result = await session.execute(
            select(CollectionJob).where(CollectionJob.source_id == source.id)
        )
        first_job = job_result.scalar_one()
        assert first_job.status == "queued"
        claimed = await claim_next_job(session, worker_id="ci-worker-1", now=now)
        assert claimed is not None
        assert claimed.id == first_job.id
        await session.commit()

        second_job = CollectionJob(
            source_id=peer_source.id,
            job_type="test",
            status="queued",
            priority=100,
            run_after=now,
            parameters={},
            checkpoint={},
            metrics={},
        )
        session.add(second_job)
        await session.flush()
        assert await claim_next_job(
            session,
            worker_id="ci-worker-2",
            now=now + timedelta(milliseconds=500),
        ) is None
        await session.commit()

        await complete_job(
            session,
            first_job,
            metrics={"records_seen": 3},
            checkpoint={"cursor": "next-page"},
            now=now + timedelta(seconds=2),
        )
        await session.commit()
        claimed_second = await claim_next_job(
            session,
            worker_id="ci-worker-2",
            now=now + timedelta(seconds=2),
        )
        assert claimed_second is not None
        assert claimed_second.id == second_job.id
        await complete_job(
            session,
            claimed_second,
            metrics={"records_seen": 1},
            checkpoint={"finished": True},
            now=now + timedelta(seconds=3),
        )
        await session.commit()

        await session.execute(
            delete(CollectionJob).where(
                CollectionJob.source_id.in_([source.id, peer_source.id])
            )
        )
        await session.delete(source)
        await session.delete(peer_source)
        await session.commit()



@pytest.mark.asyncio
@respx.mock
async def test_search_client_applies_local_request_pacing(monkeypatch):
    respx.get(f"{BASE_URL}/search/companies").mock(
        return_value=httpx.Response(200, json={"items": [], "total_results": 0})
    )
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("app.sources.companies_house.asyncio.sleep", fake_sleep)
    client = CompaniesHouseClient("test-key", min_request_interval_seconds=60)
    try:
        await client.search_companies("Example")
        await client.search_companies("Example")
        assert len(delays) == 1
        assert delays[0] > 0
    finally:
        await client.close()
