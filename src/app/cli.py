import argparse
import asyncio
from datetime import datetime, timezone

from app.config import get_settings
from app.db import SessionLocal
from app.ingest import add_source_record, upsert_company
from app.models import SyncRun
from app.sources.companies_house import CompaniesHouseClient
from app.sources.uk_bulk_csv import iter_companies_house_csv


async def discover_uk(query: str, limit: int) -> None:
    settings = get_settings()
    if not settings.companies_house_api_key:
        raise SystemExit("Set COMPANIES_HOUSE_API_KEY in .env")
    client = CompaniesHouseClient(
        settings.companies_house_api_key,
        settings.http_timeout_seconds,
        settings.http_user_agent,
    )
    try:
        async with SessionLocal() as session:
            run = SyncRun(
                source_name="companies_house_search",
                query_parameters={"query": query, "limit": limit},
            )
            session.add(run)
            await session.flush()
            seen = inserted = offset = 0
            while seen < limit:
                payload = await client.search_companies(
                    query, items_per_page=min(100, limit - seen), start_index=offset
                )
                items = payload.get("items", [])
                if not items:
                    break
                for item in items:
                    number, name = item.get("company_number"), item.get("title")
                    if not number or not name:
                        continue
                    company, is_new = await upsert_company(
                        session,
                        country_code="GB",
                        registry_id=number,
                        legal_name=name,
                        company_status=item.get("company_status"),
                        company_type=item.get("company_type"),
                    )
                    await add_source_record(
                        session,
                        company_id=company.id,
                        source_name="Companies House search API",
                        source_url=f"https://find-and-update.company-information.service.gov.uk/company/{number}",
                        source_type="official_registry",
                        evidence_note="Search result; not a complete company census.",
                    )
                    seen += 1
                    inserted += int(is_new)
                    if seen >= limit:
                        break
                offset += len(items)
                if offset >= payload.get("total_results", offset):
                    break
            run.status = "completed"
            run.seen_count = seen
            run.inserted_count = inserted
            run.finished_at = datetime.now(timezone.utc)
            await session.commit()
    finally:
        await client.close()


async def import_uk_csv(path: str, limit: int | None, snapshot_date: str) -> None:
    async with SessionLocal() as session:
        run = SyncRun(
            source_name="companies_house_bulk_csv",
            query_parameters={"path": path, "limit": limit, "snapshot_date": snapshot_date},
        )
        session.add(run)
        await session.flush()
        seen = inserted = 0
        for row in iter_companies_house_csv(path):
            if limit is not None and seen >= limit:
                break
            company, is_new = await upsert_company(session, **row)
            await add_source_record(
                session,
                company_id=company.id,
                source_name="Companies House basic data bulk CSV",
                source_url="https://www.gov.uk/government/organisations/companies-house",
                source_type="official_bulk_register",
                evidence_note=f"Snapshot date: {snapshot_date}; source file: {path}",
            )
            seen += 1
            inserted += int(is_new)
            if seen % 500 == 0:
                run.seen_count = seen
                run.inserted_count = inserted
                await session.commit()
        run.status = "completed"
        run.seen_count = seen
        run.inserted_count = inserted
        run.finished_at = datetime.now(timezone.utc)
        await session.commit()


async def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("discover-uk")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=100)
    bulk = commands.add_parser("import-uk-csv")
    bulk.add_argument("--path", required=True)
    bulk.add_argument("--snapshot-date", required=True, help="Official snapshot date, YYYY-MM-DD")
    bulk.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.command == "discover-uk":
        if args.limit < 1:
            raise SystemExit("--limit must be at least 1")
        await discover_uk(args.query, args.limit)
    else:
        await import_uk_csv(args.path, args.limit, args.snapshot_date)


if __name__ == "__main__":
    asyncio.run(main())
