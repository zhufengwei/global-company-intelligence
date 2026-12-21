import os

import httpx
import pytest
import respx
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.ingest import bulk_upsert_company_batch
from app.models import Company, SourceRecord
from app.sources.gleif import BASE_URL, GleifClient, lei_record_to_company


@pytest.mark.asyncio
@respx.mock
async def test_search_uses_official_lei_records_endpoint_and_pagination():
    route = respx.get(f"{BASE_URL}/lei-records").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"id": "5493001KJTIIGC8Y1R12", "attributes": {}}],
                "meta": {"pagination": {"currentPage": 2, "lastPage": 4}},
            },
        )
    )
    client = GleifClient()
    try:
        payload = await client.search_lei_records(
            "Example Holdings", page_number=2, page_size=50
        )
        assert route.called
        assert route.calls.last.request.url.params["filter[entity.legalName]"] == "Example Holdings"
        assert route.calls.last.request.url.params["page[number]"] == "2"
        assert route.calls.last.request.url.params["page[size]"] == "50"
        assert payload["meta"]["pagination"]["lastPage"] == 4
    finally:
        await client.close()


@pytest.mark.asyncio
@respx.mock
async def test_rate_limit_is_reported_clearly():
    respx.get(f"{BASE_URL}/lei-records").mock(return_value=httpx.Response(429))
    client = GleifClient()
    try:
        with pytest.raises(RuntimeError, match="GLEIF API rate limit"):
            await client.search_lei_records("Example")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_search_validates_query_and_pagination():
    client = GleifClient()
    try:
        with pytest.raises(ValueError, match="name must not be empty"):
            await client.search_lei_records(" ")
        with pytest.raises(ValueError, match="pagination"):
            await client.search_lei_records("Example", page_number=0)
        with pytest.raises(ValueError, match="pagination"):
            await client.search_lei_records("Example", page_size=201)
    finally:
        await client.close()


def test_normalize_lei_record_preserves_identity_and_address_provenance():
    record = {
        "id": "5493001KJTIIGC8Y1R12",
        "attributes": {
            "entity": {
                "legalName": {"name": "Example Holdings Limited"},
                "status": "ACTIVE",
                "legalForm": {"id": "8888"},
                "legalAddress": {
                    "addressLines": ["1 Market Street"],
                    "city": "Singapore",
                    "postalCode": "048940",
                    "country": "SG",
                },
            },
            "registration": {"status": "ISSUED"},
        },
    }
    company = lei_record_to_company(record)
    assert company is not None
    assert company["country_code"] == "SG"
    assert company["registry_id"] == "LEI:5493001KJTIIGC8Y1R12"
    assert company["legal_name"] == "Example Holdings Limited"
    assert company["company_status"] == "ACTIVE"
    assert company["registered_address"]["city"] == "Singapore"
    assert company["source_url"] == f"{BASE_URL}/lei-records/5493001KJTIIGC8Y1R12"
    assert "not evidence of" in company["evidence_note"]


def test_normalize_lei_record_uses_jurisdiction_fallback_and_skips_bad_records():
    record = {
        "id": "5493001KJTIIGC8Y1R12",
        "attributes": {
            "entity": {
                "legalName": {"name": "Example Inc."},
                "legalAddress": {},
            },
            "registration": {"jurisdiction": "US-DE"},
        },
    }
    company = lei_record_to_company(record)
    assert company is not None
    assert company["country_code"] == "US"
    assert company["registered_address"] is None
    assert lei_record_to_company({"id": "bad", "attributes": {}}) is None



@pytest.mark.asyncio
async def test_bulk_import_keeps_gleif_source_url_and_evidence():
    if not os.getenv("DATABASE_URL"):
        pytest.skip("PostgreSQL integration test requires DATABASE_URL")
    registry_id = "LEI:5493001KJTIIGC8Y1R12"
    source_url = f"{BASE_URL}/lei-records/5493001KJTIIGC8Y1R12"
    async with SessionLocal() as session:
        existing = await session.execute(
            select(Company).where(
                Company.country_code == "SG",
                Company.registry_id == registry_id,
            )
        )
        company = existing.scalar_one_or_none()
        if company:
            await session.execute(
                delete(SourceRecord).where(SourceRecord.company_id == company.id)
            )
            await session.delete(company)
            await session.commit()

        await bulk_upsert_company_batch(
            session,
            [{
                "country_code": "SG",
                "registry_id": registry_id,
                "legal_name": "Example Holdings Limited",
                "source_url": source_url,
                "evidence_note": "GLEIF Level 1 reference record.",
            }],
            source_name="GLEIF test",
            source_type="official_lei_registry",
            snapshot_date="2026-12-21",
        )
        await session.commit()
        company_result = await session.execute(
            select(Company).where(
                Company.country_code == "SG",
                Company.registry_id == registry_id,
            )
        )
        company = company_result.scalar_one()
        source_result = await session.execute(
            select(SourceRecord).where(SourceRecord.company_id == company.id)
        )
        source = source_result.scalar_one()
        assert source.source_url == source_url
        assert source.evidence_note == "GLEIF Level 1 reference record."

        await session.execute(
            delete(SourceRecord).where(SourceRecord.company_id == company.id)
        )
        await session.delete(company)
        await session.commit()
