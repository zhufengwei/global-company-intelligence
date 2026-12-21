from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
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


async def bulk_upsert_company_batch(
    session: AsyncSession,
    rows: list[dict],
    *,
    source_name: str,
    source_type: str,
    snapshot_date: str,
) -> tuple[int, int, int]:
    """Upsert one bounded batch with a small number of PostgreSQL round trips."""
    if not rows:
        return 0, 0, 0
    country_codes = {row["country_code"] for row in rows}
    if len(country_codes) != 1:
        raise ValueError("A bulk upsert batch must contain exactly one country")
    country_code = next(iter(country_codes))
    unique_rows = {
        (row["country_code"], row["registry_id"]): row
        for row in rows
    }
    records = []
    now = datetime.now(timezone.utc)
    for row in unique_rows.values():
        codes = row.get("sic_codes") or []
        records.append(
            {
                "country_code": row["country_code"],
                "registry_id": row["registry_id"],
                "legal_name": row["legal_name"],
                "normalized_name": normalize_company_name(row["legal_name"]),
                "company_status": row.get("company_status"),
                "company_type": row.get("company_type"),
                "registered_address": row.get("registered_address"),
                "incorporation_date": row.get("incorporation_date"),
                "sic_codes": codes,
                "sector_tags": tags_for_sic_codes(codes),
                "source_url": row.get("source_url"),
                "evidence_note": row.get("evidence_note"),
                "last_seen_at": now,
            }
        )
    registry_ids = [row["registry_id"] for row in records]
    existing_result = await session.execute(
        select(Company.registry_id).where(
            Company.country_code == country_code,
            Company.registry_id.in_(registry_ids),
        )
    )
    existing_ids = set(existing_result.scalars())

    statement = pg_insert(Company).values(records)
    statement = statement.on_conflict_do_update(
        index_elements=[Company.country_code, Company.registry_id],
        set_={
            "legal_name": statement.excluded.legal_name,
            "normalized_name": statement.excluded.normalized_name,
            "company_status": statement.excluded.company_status,
            "company_type": statement.excluded.company_type,
            "registered_address": statement.excluded.registered_address,
            "incorporation_date": statement.excluded.incorporation_date,
            "sic_codes": statement.excluded.sic_codes,
            "sector_tags": statement.excluded.sector_tags,
            "last_seen_at": statement.excluded.last_seen_at,
        },
    )
    await session.execute(statement)

    company_result = await session.execute(
        select(Company.id, Company.registry_id).where(
            Company.country_code == country_code,
            Company.registry_id.in_(registry_ids),
        )
    )
    company_ids = {registry_id: company_id for company_id, registry_id in company_result}
    source_records = [
        SourceRecord(
            company_id=company_ids[row["registry_id"]],
            source_name=source_name,
            source_url=row.get(
                "source_url",
                "https://find-and-update.company-information.service.gov.uk/company/"
                f"{row['registry_id']}",
            ),
            source_type=source_type,
            evidence_note=row.get(
                "evidence_note",
                f"Companies House Free Company Data Product snapshot: {snapshot_date}. "
                "The official snapshot covers live companies, not the full historical register.",
            ),
        )
        for row in records
    ]
    session.add_all(source_records)
    inserted_count = len(set(registry_ids) - existing_ids)
    updated_count = len(existing_ids)
    return len(records), inserted_count, updated_count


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
