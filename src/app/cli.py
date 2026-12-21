import argparse
import asyncio
import json
from datetime import date, datetime, timezone
from pathlib import Path

from app.config import get_settings
from app.db import SessionLocal
from app.ingest import add_source_record, bulk_upsert_company_batch, upsert_company
from app.models import SyncRun
from app.scheduler import enqueue_due_jobs, enqueue_manual_job, requeue_stale_jobs, seed_sources
from app.worker import run_worker
from app.sources.abn_lookup import SOURCE_NAME as ABN_SOURCE_NAME
from app.sources.abn_lookup import SOURCE_TYPE as ABN_SOURCE_TYPE
from app.sources.abn_lookup import AbnLookupClient
from app.sources.browser import BrowserSource
from app.sources.companies_house import CompaniesHouseClient
from app.sources.gleif import SOURCE_NAME as GLEIF_SOURCE_NAME
from app.sources.gleif import SOURCE_TYPE as GLEIF_SOURCE_TYPE
from app.sources.gleif import GleifClient, lei_record_to_company
from app.sources.companies_house_bulk import (
    discover_latest_snapshot,
    download_snapshot_file,
    parse_snapshot_index,
)
from app.sources.uk_bulk_csv import iter_companies_house_csv, iter_companies_house_zip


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


async def discover_gleif(name: str, limit: int, page_size: int = 100) -> None:
    settings = get_settings()
    client = GleifClient(
        timeout=settings.http_timeout_seconds,
        user_agent=settings.http_user_agent,
    )
    try:
        async with SessionLocal() as session:
            run = SyncRun(
                source_name="gleif_lei_search",
                query_parameters={"name": name, "limit": limit, "page_size": page_size},
            )
            session.add(run)
            await session.flush()
            buffers: dict[str, list[dict]] = {}
            seen = inserted = updated = 0
            page_number = 1

            async def flush_buffers() -> None:
                nonlocal inserted, updated
                for rows in buffers.values():
                    if not rows:
                        continue
                    _, batch_inserted, batch_updated = await bulk_upsert_company_batch(
                        session,
                        rows,
                        source_name=GLEIF_SOURCE_NAME,
                        source_type=GLEIF_SOURCE_TYPE,
                        snapshot_date=date.today().isoformat(),
                    )
                    inserted += batch_inserted
                    updated += batch_updated
                    run.seen_count = seen
                    run.inserted_count = inserted
                    run.updated_count = updated
                    rows.clear()
                    await session.commit()

            try:
                while seen < limit:
                    payload = await client.search_lei_records(
                        name,
                        page_number=page_number,
                        page_size=min(page_size, limit - seen),
                    )
                    records = payload.get("data", [])
                    if not records:
                        break
                    for record in records:
                        row = lei_record_to_company(record)
                        if row is None:
                            continue
                        country_rows = buffers.setdefault(row["country_code"], [])
                        country_rows.append(row)
                        seen += 1
                        if len(country_rows) >= 500:
                            await flush_buffers()
                        if seen >= limit:
                            break
                    pagination = (payload.get("meta") or {}).get("pagination") or {}
                    if page_number >= pagination.get("lastPage", page_number + 1):
                        break
                    page_number += 1
                await flush_buffers()
                run.status = "completed"
            except Exception as exc:
                await flush_buffers()
                run.status = "failed"
                run.error_message = str(exc)[:4000]
                raise
            finally:
                run.seen_count = seen
                run.inserted_count = inserted
                run.updated_count = updated
                run.finished_at = datetime.now(timezone.utc)
                await session.commit()
    finally:
        await client.close()


async def discover_au(
    name: str,
    limit: int,
    state_code: str | None = None,
    postcode: str | None = None,
) -> None:
    settings = get_settings()
    if not settings.abn_lookup_guid:
        raise SystemExit("Set ABN_LOOKUP_GUID in .env after registering for ABN Lookup Web Services")
    client = AbnLookupClient(
        settings.abn_lookup_guid,
        timeout=settings.http_timeout_seconds,
        user_agent=settings.http_user_agent,
    )
    try:
        async with SessionLocal() as session:
            run = SyncRun(
                source_name="abn_lookup_search",
                query_parameters={
                    "name": name,
                    "limit": limit,
                    "state_code": state_code,
                    "postcode": postcode,
                },
            )
            session.add(run)
            await session.flush()
            try:
                rows = await client.search_by_name(
                    name,
                    max_results=limit,
                    state_code=state_code,
                    postcode=postcode,
                )
                if rows:
                    _, inserted, updated = await bulk_upsert_company_batch(
                        session,
                        rows,
                        source_name=ABN_SOURCE_NAME,
                        source_type=ABN_SOURCE_TYPE,
                        snapshot_date=date.today().isoformat(),
                    )
                else:
                    inserted = updated = 0
                run.status = "completed"
                run.seen_count = len(rows)
                run.inserted_count = inserted
                run.updated_count = updated
            except Exception as exc:
                run.status = "failed"
                run.error_message = str(exc)[:4000]
                raise
            finally:
                run.finished_at = datetime.now(timezone.utc)
                await session.commit()
    finally:
        await client.close()


async def download_uk_snapshot(directory: str) -> None:
    settings = get_settings()
    snapshots = await discover_latest_snapshot(user_agent=settings.http_user_agent)
    downloaded = []
    for snapshot in snapshots:
        result = await download_snapshot_file(
            snapshot,
            directory,
            timeout_seconds=settings.http_timeout_seconds,
            user_agent=settings.http_user_agent,
        )
        downloaded.append(
            {
                "snapshot_date": result.snapshot.snapshot_date.isoformat(),
                "filename": result.snapshot.filename,
                "path": str(result.path),
                "size_bytes": result.size_bytes,
                "sha256": result.sha256,
            }
        )
    print(json.dumps(downloaded, ensure_ascii=False, indent=2))


async def browse_public(url: str, click_selectors: list[str]) -> None:
    result = await BrowserSource().read_public_page(url, click_selectors)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def resolve_bulk_files(path: str | Path, snapshot_date: str) -> list[Path]:
    expected_date = date.fromisoformat(snapshot_date)
    source = Path(path)
    if source.is_dir():
        archives = list(source.glob("BasicCompanyData*.zip"))
        if archives:
            html = "".join(f'<a href="{archive.name}"></a>' for archive in archives)
            snapshots = parse_snapshot_index(html)
            if any(item.snapshot_date != expected_date for item in snapshots):
                raise ValueError("The selected snapshot date does not match the latest ZIP files in this directory")
            return [source / item.filename for item in snapshots]
        csv_files = sorted(source.glob("BasicCompanyData*.csv"))
        if csv_files:
            return csv_files
        raise FileNotFoundError(f"No Companies House ZIP or CSV files found in {source}")
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() == ".zip":
        snapshots = parse_snapshot_index(f'<a href="{source.name}"></a>')
        if snapshots[0].snapshot_date != expected_date:
            raise ValueError("The snapshot date does not match the ZIP filename")
    return [source]


def iter_bulk_records(paths: list[Path]):
    for source in paths:
        if source.suffix.lower() == ".zip":
            yield from iter_companies_house_zip(source)
        else:
            yield from iter_companies_house_csv(source)


async def import_uk_snapshot(
    path: str, limit: int | None, snapshot_date: str, batch_size: int = 1000
) -> None:
    date.fromisoformat(snapshot_date)
    files = resolve_bulk_files(path, snapshot_date)
    async with SessionLocal() as session:
        run = SyncRun(
            source_name="companies_house_bulk_snapshot",
            query_parameters={
                "path": path,
                "files": [str(item) for item in files],
                "limit": limit,
                "snapshot_date": snapshot_date,
                "batch_size": batch_size,
            },
        )
        session.add(run)
        await session.flush()
        batch: list[dict] = []
        seen = inserted = updated = 0
        for row in iter_bulk_records(files):
            if limit is not None and seen >= limit:
                break
            batch.append(row)
            if len(batch) >= batch_size:
                batch_seen, batch_inserted, batch_updated = await bulk_upsert_company_batch(
                    session,
                    batch,
                    source_name="Companies House Free Company Data Product",
                    source_type="official_bulk_register",
                    snapshot_date=snapshot_date,
                )
                seen += batch_seen
                inserted += batch_inserted
                updated += batch_updated
                run.seen_count = seen
                run.inserted_count = inserted
                run.updated_count = updated
                await session.commit()
                batch = []
        if batch:
            batch_seen, batch_inserted, batch_updated = await bulk_upsert_company_batch(
                session,
                batch,
                source_name="Companies House Free Company Data Product",
                source_type="official_bulk_register",
                snapshot_date=snapshot_date,
            )
            seen += batch_seen
            inserted += batch_inserted
            updated += batch_updated
        run.status = "completed"
        run.seen_count = seen
        run.inserted_count = inserted
        run.updated_count = updated
        run.finished_at = datetime.now(timezone.utc)
        await session.commit()



async def seed_source_catalog() -> None:
    async with SessionLocal() as session:
        created, updated = await seed_sources(session)
        await session.commit()
    print(json.dumps({"created": created, "updated": updated}, ensure_ascii=False))


async def enqueue_scheduled_jobs() -> None:
    async with SessionLocal() as session:
        created = await enqueue_due_jobs(session)
        await session.commit()
    print(json.dumps({"jobs_enqueued": created}, ensure_ascii=False))


async def recover_stale_collection_jobs(stale_after_seconds: int) -> None:
    async with SessionLocal() as session:
        recovered = await requeue_stale_jobs(
            session, stale_after_seconds=stale_after_seconds
        )
        await session.commit()
    print(json.dumps({"jobs_recovered": recovered}, ensure_ascii=False))


async def enqueue_manual_collection_job(
    source_code: str, parameters: dict, priority: int
) -> None:
    async with SessionLocal() as session:
        job = await enqueue_manual_job(
            session,
            source_code=source_code,
            parameters=parameters,
            priority=priority,
        )
        await session.commit()
    print(json.dumps({"job_id": job.id, "status": job.status}, ensure_ascii=False))


async def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("discover-uk")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=100)
    gleif = commands.add_parser("discover-gleif")
    gleif.add_argument("--name", required=True, help="Legal entity name to search in GLEIF")
    gleif.add_argument("--limit", type=int, default=100)
    gleif.add_argument("--page-size", type=int, default=100)
    au = commands.add_parser("discover-au")
    au.add_argument("--name", required=True, help="Organisation name to search in ABN Lookup")
    au.add_argument("--limit", type=int, default=100, help="Maximum results from one search (1-500)")
    au.add_argument("--state", choices=("ACT", "NSW", "NT", "QLD", "SA", "TAS", "VIC", "WA"))
    au.add_argument("--postcode", help="Four-digit Australian postcode")
    download = commands.add_parser("download-uk-snapshot")
    download.add_argument("--directory", default="data/companies_house")
    browser = commands.add_parser("browse-public")
    browser.add_argument("--url", required=True)
    browser.add_argument(
        "--click",
        action="append",
        default=[],
        help="CSS selector for a public link or non-submit button; repeat to click a sequence",
    )
    bulk = commands.add_parser("import-uk-snapshot", aliases=["import-uk-csv"])
    bulk.add_argument("--path", required=True, help="Downloaded ZIP, CSV, or directory of snapshot parts")
    bulk.add_argument("--snapshot-date", required=True, help="Official snapshot date, YYYY-MM-DD")
    bulk.add_argument("--limit", type=int)
    bulk.add_argument("--batch-size", type=int, default=1000)
    commands.add_parser("seed-sources")
    commands.add_parser("enqueue-due-jobs")
    recover = commands.add_parser("recover-stale-jobs")
    recover.add_argument("--stale-after-seconds", type=int, default=900)
    enqueue = commands.add_parser("enqueue-job")
    enqueue.add_argument("--source-code", required=True)
    enqueue.add_argument("--parameters-json", default="{}")
    enqueue.add_argument("--priority", type=int, default=100)
    worker = commands.add_parser("worker")
    worker.add_argument("--worker-id")
    worker.add_argument("--poll-seconds", type=float, default=5)
    worker.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.command == "discover-uk":
        if args.limit < 1:
            raise SystemExit("--limit must be at least 1")
        await discover_uk(args.query, args.limit)
    elif args.command == "discover-gleif":
        if args.limit < 1 or not 1 <= args.page_size <= 200:
            raise SystemExit("--limit must be positive and --page-size must be between 1 and 200")
        await discover_gleif(args.name, args.limit, args.page_size)
    elif args.command == "discover-au":
        if not 1 <= args.limit <= 500:
            raise SystemExit("--limit must be between 1 and 500")
        await discover_au(args.name, args.limit, args.state, args.postcode)
    elif args.command == "download-uk-snapshot":
        await download_uk_snapshot(args.directory)
    elif args.command == "browse-public":
        await browse_public(args.url, args.click)
    elif args.command == "seed-sources":
        await seed_source_catalog()
    elif args.command == "enqueue-due-jobs":
        await enqueue_scheduled_jobs()
    elif args.command == "recover-stale-jobs":
        if args.stale_after_seconds < 1:
            raise SystemExit("--stale-after-seconds must be positive")
        await recover_stale_collection_jobs(args.stale_after_seconds)
    elif args.command == "enqueue-job":
        try:
            parameters = json.loads(args.parameters_json)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"--parameters-json is invalid JSON: {exc}") from exc
        if not isinstance(parameters, dict):
            raise SystemExit("--parameters-json must be a JSON object")
        if args.priority < 0:
            raise SystemExit("--priority must be non-negative")
        await enqueue_manual_collection_job(
            args.source_code, parameters, args.priority
        )
    elif args.command == "worker":
        if args.poll_seconds < 0.5:
            raise SystemExit("--poll-seconds must be at least 0.5")
        await run_worker(
            args.worker_id,
            poll_seconds=args.poll_seconds,
            once=args.once,
        )
    else:
        if args.batch_size < 1:
            raise SystemExit("--batch-size must be at least 1")
        await import_uk_snapshot(args.path, args.limit, args.snapshot_date, args.batch_size)


if __name__ == "__main__":
    asyncio.run(main())
