from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.industry import normalize_company_name, tags_for_sic_codes
from app.models import Company, SourceRecord


async def upsert_company(
    session: AsyncSession,
    *,
    country_code: str,
    registry_id: str,
    legal_name: str,
    company_status: str | None = None,
    company_type: str | None = None,
    registered_address: dict | None = None,
    incorporation_date: date | None = None,
    sic_codes: list[str] | None = None,
) -> tuple[Company, bool]:
    result = await session.execute(
        select(Company).where(
            Company.country_code == country_code,
            Company.registry_id == registry_id,
        )
    )
    company = result.scalar_one_or_none()
    inserted = company is None
    if inserted:
        company = Company(
            country_code=country_code,
            registry_id=registry_id,
            legal_name=legal_name,
            normalized_name=normalize_company_name(legal_name),
        )
        session.add(company)
    company.legal_name = legal_name
    company.normalized_name = normalize_company_name(legal_name)
    company.company_status = company_status
    company.company_type = company_type
    company.registered_address = registered_address
    company.incorporation_date = incorporation_date
    company.sic_codes = sic_codes or []
    company.sector_tags = tags_for_sic_codes(company.sic_codes)
    company.last_seen_at = datetime.now(timezone.utc)
    await session.flush()
    return company, inserted


async def add_source_record(
    session: AsyncSession,
    *,
    company_id: int,
    source_name: str,
    source_url: str,
    source_type: str,
    evidence_note: str | None = None,
) -> SourceRecord:
    record = SourceRecord(
        company_id=company_id,
        source_name=source_name,
        source_url=source_url,
        source_type=source_type,
        evidence_note=evidence_note,
    )
    session.add(record)
    return record
