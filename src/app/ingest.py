from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.industry import normalize_company_name, tags_for_sic_codes
from app.models import (
    Company,
    CompanyAuditEvent,
    CompanyFieldConflict,
    ReviewQueueItem,
    SourceRecord,
)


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
    """Upsert one bounded batch and preserve cross-source field conflicts."""
    if not rows:
        return 0, 0, 0
    country_codes = {row["country_code"] for row in rows}
    if len(country_codes) != 1:
        raise ValueError("A bulk upsert batch must contain exactly one country")
    country_code = next(iter(country_codes))
    unique_rows = {
        (row["country_code"], row["registry_id"]): dict(row)
        for row in rows
    }
    registry_ids = [row["registry_id"] for row in unique_rows.values()]
    existing_result = await session.execute(
        select(
            Company.id,
            Company.registry_id,
            Company.legal_name,
            Company.company_status,
            Company.company_type,
            Company.registered_address,
            Company.incorporation_date,
            Company.sic_codes,
            Company.website_url,
        ).where(
            Company.country_code == country_code,
            Company.registry_id.in_(registry_ids),
        )
    )
    existing_by_registry = {
        row.registry_id: {
            "id": row.id,
            "legal_name": row.legal_name,
            "company_status": row.company_status,
            "company_type": row.company_type,
            "registered_address": row.registered_address,
            "incorporation_date": row.incorporation_date,
            "sic_codes": row.sic_codes,
            "website_url": row.website_url,
        }
        for row in existing_result
    }
    existing_company_ids = [
        item["id"] for item in existing_by_registry.values()
    ]
    source_names_by_company: dict[int, set[str]] = {}
    if existing_company_ids:
        source_result = await session.execute(
            select(SourceRecord.company_id, SourceRecord.source_name).where(
                SourceRecord.company_id.in_(existing_company_ids)
            )
        )
        for company_id, existing_source_name in source_result:
            source_names_by_company.setdefault(company_id, set()).add(
                existing_source_name
            )

    conflict_candidates: list[dict] = []
    conflict_fields = (
        "legal_name",
        "company_status",
        "company_type",
        "registered_address",
        "incorporation_date",
        "sic_codes",
        "website_url",
    )
    for row in unique_rows.values():
        existing = existing_by_registry.get(row["registry_id"])
        if existing is None:
            continue
        known_sources = source_names_by_company.get(existing["id"], set())
        is_new_source = bool(known_sources) and source_name not in known_sources
        for field_name in conflict_fields:
            existing_value = existing.get(field_name)
            incoming_value = row.get(field_name)
            existing_has_value = existing_value not in (None, "", {}, [])
            incoming_has_value = incoming_value not in (None, "", {}, [])
            if existing_has_value and not incoming_has_value:
                row[field_name] = existing_value
            elif (
                is_new_source
                and existing_has_value
                and incoming_has_value
                and existing_value != incoming_value
            ):
                conflict_candidates.append(
                    {
                        "registry_id": row["registry_id"],
                        "field_name": field_name,
                        "existing_value": existing_value,
                        "incoming_value": incoming_value,
                    }
                )
                row[field_name] = existing_value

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
                "last_seen_at": now,
            }
        )
    existing_ids = set(existing_by_registry)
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
    source_records = []
    source_registry_ids = []
    for row in unique_rows.values():
        source_records.append(
            SourceRecord(
                company_id=company_ids[row["registry_id"]],
                source_name=source_name,
                source_url=row.get("source_url")
                or (
                    "https://find-and-update.company-information.service.gov.uk/company/"
                    f"{row['registry_id']}"
                ),
                source_type=source_type,
                evidence_note=row.get("evidence_note")
                or (
                    f"Companies House Free Company Data Product snapshot: {snapshot_date}. "
                    "The official snapshot covers live companies, not the full historical register."
                ),
            )
        )
        source_registry_ids.append(row["registry_id"])
    session.add_all(source_records)
    await session.flush()
    source_record_by_registry = dict(zip(source_registry_ids, source_records, strict=True))

    conflict_records = []
    for candidate in conflict_candidates:
        registry_id = candidate["registry_id"]
        company_id = company_ids[registry_id]
        source_record_id = source_record_by_registry[registry_id].id
        existing_value = {"value": _json_safe_value(candidate["existing_value"])}
        incoming_value = {"value": _json_safe_value(candidate["incoming_value"])}
        conflict_records.append(
            CompanyFieldConflict(
                company_id=company_id,
                field_name=candidate["field_name"],
                existing_value=existing_value,
                incoming_value=incoming_value,
                source_record_id=source_record_id,
                status="pending",
            )
        )
    session.add_all(conflict_records)
    if conflict_records:
        await session.flush()
        for conflict in conflict_records:
            reason = (
                f"Different sources report different values for {conflict.field_name}; "
                "the existing company value was preserved pending review."
            )
            session.add(
                ReviewQueueItem(
                    company_id=conflict.company_id,
                    review_type="field_conflict",
                    subject_type="field_conflict",
                    subject_id=conflict.id,
                    status="pending",
                    priority=60,
                    reason=reason,
                )
            )
            session.add(
                CompanyAuditEvent(
                    company_id=conflict.company_id,
                    entity_type="field_conflict",
                    entity_id=conflict.id,
                    event_type="field_conflict_detected",
                    source_record_id=conflict.source_record_id,
                    before_value=conflict.existing_value,
                    after_value=conflict.incoming_value,
                    note=reason,
                )
            )

    inserted_count = len(set(registry_ids) - existing_ids)
    updated_count = len(existing_ids)
    return len(records), inserted_count, updated_count


def _json_safe_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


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
