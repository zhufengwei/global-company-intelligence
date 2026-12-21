"""Long-running collection worker and source adapter dispatch."""

import asyncio
import logging
import os
import socket
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import SessionLocal
from app.ingest import bulk_upsert_company_batch
from app.models import CollectionJob, DataSource
from app.scheduler import (
    claim_next_job,
    complete_job,
    enqueue_due_jobs,
    fail_job,
    heartbeat_job,
    requeue_stale_jobs,
)
from app.sources.abn_lookup import SOURCE_NAME as ABN_SOURCE_NAME
from app.sources.abn_lookup import SOURCE_TYPE as ABN_SOURCE_TYPE
from app.sources.abn_lookup import AbnLookupClient
from app.sources.companies_house import CompaniesHouseClient
from app.sources.companies_house_bulk import (
    discover_latest_snapshot,
    download_snapshot_file,
    parse_snapshot_index,
)
from app.sources.gleif import SOURCE_NAME as GLEIF_SOURCE_NAME
from app.sources.gleif import SOURCE_TYPE as GLEIF_SOURCE_TYPE
from app.sources.gleif import GleifClient, lei_record_to_company
from app.sources.uk_bulk_csv import iter_companies_house_csv, iter_companies_house_zip

logger = logging.getLogger(__name__)

COMPANIES_HOUSE_SOURCE_NAME = "Companies House Search API"
COMPANIES_HOUSE_SOURCE_TYPE = "official_registry"
COMPANIES_HOUSE_BULK_SOURCE_NAME = "Companies House Free Company Data Product"
COMPANIES_HOUSE_BULK_SOURCE_TYPE = "official_bulk_register"


async def _save_progress(
    session: AsyncSession,
    job: CollectionJob,
    *,
    checkpoint: dict,
    metrics: dict,
) -> None:
    job.checkpoint = checkpoint
    job.metrics = metrics
    await session.commit()


async def _run_companies_house_search(
    session: AsyncSession, job: CollectionJob, parameters: dict
) -> dict:
    settings = get_settings()
    query = (parameters.get("query") or parameters.get("name") or "").strip()
    if not query:
        raise ValueError("Companies House search job requires parameters.query")
    limit = int(parameters.get("limit", 100))
    if not 1 <= limit <= 10000:
        raise ValueError("Companies House search limit must be between 1 and 10000")
    if not settings.companies_house_api_key:
        raise ValueError("COMPANIES_HOUSE_API_KEY is required for this source")
    client = CompaniesHouseClient(
        settings.companies_house_api_key,
        settings.http_timeout_seconds,
        settings.http_user_agent,
    )
    checkpoint = dict(job.checkpoint or {})
    offset = int(checkpoint.get("start_index", 0))
    seen = int(checkpoint.get("seen_count", 0))
    inserted = int(checkpoint.get("inserted_count", 0))
    updated = int(checkpoint.get("updated_count", 0))
    try:
        while seen < limit:
            payload = await client.search_companies(
                query,
                items_per_page=min(100, limit - seen),
                start_index=offset,
            )
            items = payload.get("items", [])
            if not items:
                break
            rows = []
            for item in items:
                number = item.get("company_number")
                name = item.get("title")
                if not number or not name:
                    continue
                rows.append(
                    {
                        "country_code": "GB",
                        "registry_id": number,
                        "legal_name": name,
                        "company_status": item.get("company_status"),
                        "company_type": item.get("company_type"),
                        "source_url": (
                            "https://find-and-update.company-information.service.gov.uk/company/"
                            f"{number}"
                        ),
                        "evidence_note": "Companies House search result; not a complete company census.",
                    }
                )
            if rows:
                _, new_count, update_count = await bulk_upsert_company_batch(
                    session,
                    rows,
                    source_name=COMPANIES_HOUSE_SOURCE_NAME,
                    source_type=COMPANIES_HOUSE_SOURCE_TYPE,
                    snapshot_date=date.today().isoformat(),
                )
                inserted += new_count
                updated += update_count
            seen += len(items)
            offset += len(items)
            checkpoint = {
                "start_index": offset,
                "seen_count": seen,
                "inserted_count": inserted,
                "updated_count": updated,
            }
            metrics = {
                "seen_count": seen,
                "inserted_count": inserted,
                "updated_count": updated,
            }
            await _save_progress(session, job, checkpoint=checkpoint, metrics=metrics)
            if offset >= payload.get("total_results", offset):
                break
        return {
            "seen_count": seen,
            "inserted_count": inserted,
            "updated_count": updated,
        }
    finally:
        await client.close()


async def _run_gleif_search(
    session: AsyncSession, job: CollectionJob, parameters: dict
) -> dict:
    name = (parameters.get("name") or parameters.get("query") or "").strip()
    if not name:
        raise ValueError("GLEIF search job requires parameters.name")
    limit = int(parameters.get("limit", 100))
    page_size = int(parameters.get("page_size", 100))
    if not 1 <= limit <= 10000:
        raise ValueError("GLEIF search limit must be between 1 and 10000")
    if not 1 <= page_size <= 200:
        raise ValueError("GLEIF page_size must be between 1 and 200")
    settings = get_settings()
    client = GleifClient(
        timeout=settings.http_timeout_seconds,
        user_agent=settings.http_user_agent,
    )
    checkpoint = dict(job.checkpoint or {})
    page_number = int(checkpoint.get("page_number", 1))
    seen = int(checkpoint.get("seen_count", 0))
    inserted = int(checkpoint.get("inserted_count", 0))
    updated = int(checkpoint.get("updated_count", 0))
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
            rows_by_country: dict[str, list[dict]] = {}
            for record in records:
                row = lei_record_to_company(record)
                if row is None:
                    continue
                rows_by_country.setdefault(row["country_code"], []).append(row)
            for rows in rows_by_country.values():
                _, new_count, update_count = await bulk_upsert_company_batch(
                    session,
                    rows,
                    source_name=GLEIF_SOURCE_NAME,
                    source_type=GLEIF_SOURCE_TYPE,
                    snapshot_date=date.today().isoformat(),
                )
                inserted += new_count
                updated += update_count
            seen += len(records)
            pagination = (payload.get("meta") or {}).get("pagination") or {}
            last_page = int(pagination.get("lastPage", page_number))
            next_page = page_number + 1
            checkpoint = {
                "page_number": next_page,
                "seen_count": seen,
                "inserted_count": inserted,
                "updated_count": updated,
            }
            metrics = {
                "seen_count": seen,
                "inserted_count": inserted,
                "updated_count": updated,
            }
            await _save_progress(session, job, checkpoint=checkpoint, metrics=metrics)
            if page_number >= last_page:
                break
            page_number = next_page
        return {
            "seen_count": seen,
            "inserted_count": inserted,
            "updated_count": updated,
        }
    finally:
        await client.close()


async def _run_abn_search(
    session: AsyncSession, job: CollectionJob, parameters: dict
) -> dict:
    if (job.checkpoint or {}).get("completed"):
        return dict(job.metrics or {})
    settings = get_settings()
    if not settings.abn_lookup_guid:
        raise ValueError("ABN_LOOKUP_GUID is required for ABN Lookup jobs")
    name = (parameters.get("name") or parameters.get("query") or "").strip()
    if not name:
        raise ValueError("ABN Lookup job requires parameters.name")
    limit = int(parameters.get("limit", 100))
    state_code = parameters.get("state_code")
    postcode = parameters.get("postcode")
    client = AbnLookupClient(
        settings.abn_lookup_guid,
        timeout=settings.http_timeout_seconds,
        user_agent=settings.http_user_agent,
    )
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
        metrics = {
            "seen_count": len(rows),
            "inserted_count": inserted,
            "updated_count": updated,
        }
        job.checkpoint = {"completed": True, "seen_count": len(rows)}
        job.metrics = metrics
        await session.commit()
        return metrics
    finally:
        await client.close()


def _resolve_bulk_files(
    path: str | Path, snapshot_date: str | None
) -> tuple[list[Path], str]:
    source = Path(path)
    if source.is_dir():
        archives = sorted(source.glob("BasicCompanyData*.zip"))
        if archives:
            html = "".join(f'<a href="{archive.name}"></a>' for archive in archives)
            snapshots = parse_snapshot_index(html)
            if not snapshots:
                raise FileNotFoundError(f"No dated Companies House ZIP files in {source}")
            expected = date.fromisoformat(snapshot_date) if snapshot_date else max(
                item.snapshot_date for item in snapshots
            )
            selected = [item for item in snapshots if item.snapshot_date == expected]
            if not selected:
                raise ValueError("No ZIP files match the requested snapshot date")
            return [source / item.filename for item in selected], expected.isoformat()
        csv_files = sorted(source.glob("BasicCompanyData*.csv"))
        if csv_files:
            return csv_files, snapshot_date or date.today().isoformat()
        raise FileNotFoundError(f"No Companies House ZIP or CSV files found in {source}")
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() == ".zip":
        snapshots = parse_snapshot_index(f'<a href="{source.name}"></a>')
        expected = date.fromisoformat(snapshot_date) if snapshot_date else snapshots[0].snapshot_date
        if snapshots[0].snapshot_date != expected:
            raise ValueError("The snapshot date does not match the ZIP filename")
        return [source], expected.isoformat()
    return [source], snapshot_date or date.today().isoformat()


def _iter_bulk_file(path: Path):
    if path.suffix.lower() == ".zip":
        yield from iter_companies_house_zip(path)
    else:
        yield from iter_companies_house_csv(path)


async def _run_companies_house_bulk(
    session: AsyncSession,
    job: CollectionJob,
    parameters: dict,
    *,
    worker_id: str,
) -> dict:
    settings = get_settings()
    checkpoint = dict(job.checkpoint or {})
    directory = Path(parameters.get("directory") or "data/companies_house")
    download_manifest = list(checkpoint.get("download_manifest") or [])
    if checkpoint.get("files") and checkpoint.get("snapshot_date"):
        files = [Path(value) for value in checkpoint["files"]]
        snapshot_date = checkpoint["snapshot_date"]
    elif parameters.get("path"):
        files, snapshot_date = _resolve_bulk_files(
            parameters["path"], parameters.get("snapshot_date")
        )
    else:
        snapshots = await discover_latest_snapshot(user_agent=settings.http_user_agent)
        if not snapshots:
            raise RuntimeError("Companies House did not publish a downloadable snapshot")
        snapshot_date = snapshots[0].snapshot_date.isoformat()
        files = []
        for snapshot in snapshots:
            # One index request plus one request per ZIP part; keep the source
            # below its conservative local 10-requests/minute budget.
            await asyncio.sleep(6)
            result = await download_snapshot_file(
                snapshot,
                str(directory),
                timeout_seconds=settings.http_timeout_seconds,
                user_agent=settings.http_user_agent,
            )
            files.append(result.path)
            download_manifest.append(
                {
                    "filename": result.snapshot.filename,
                    "path": str(result.path),
                    "size_bytes": result.size_bytes,
                    "sha256": result.sha256,
                }
            )
    if not files:
        raise FileNotFoundError("No Companies House snapshot files are available")

    limit = parameters.get("limit")
    limit = int(limit) if limit is not None else None
    batch_size = int(parameters.get("batch_size", 1000))
    if limit is not None and limit < 1:
        raise ValueError("snapshot limit must be positive")
    if not 1 <= batch_size <= 10000:
        raise ValueError("batch_size must be between 1 and 10000")

    file_index = int(checkpoint.get("file_index", 0))
    row_index = int(checkpoint.get("row_index", 0))
    seen = int(checkpoint.get("seen_count", 0))
    inserted = int(checkpoint.get("inserted_count", 0))
    updated = int(checkpoint.get("updated_count", 0))
    if limit is not None and seen >= limit:
        return {
            "seen_count": seen,
            "inserted_count": inserted,
            "updated_count": updated,
            "snapshot_date": snapshot_date,
            "files_processed": len(files),
        }

    checkpoint = {
        "snapshot_date": snapshot_date,
        "files": [str(path) for path in files],
        "download_manifest": download_manifest,
        "file_index": file_index,
        "row_index": row_index,
        "seen_count": seen,
        "inserted_count": inserted,
        "updated_count": updated,
    }
    job.checkpoint = checkpoint
    await session.commit()

    for current_file_index in range(file_index, len(files)):
        current_row_index = 0
        batch = []
        for row in _iter_bulk_file(files[current_file_index]):
            current_row_index += 1
            if current_file_index == file_index and current_row_index <= row_index:
                continue
            batch.append(row)
            seen += 1
            if len(batch) >= batch_size:
                _, new_count, update_count = await bulk_upsert_company_batch(
                    session,
                    batch,
                    source_name=COMPANIES_HOUSE_BULK_SOURCE_NAME,
                    source_type=COMPANIES_HOUSE_BULK_SOURCE_TYPE,
                    snapshot_date=snapshot_date,
                )
                inserted += new_count
                updated += update_count
                batch = []
                checkpoint = {
                    "snapshot_date": snapshot_date,
                    "files": [str(path) for path in files],
                    "download_manifest": download_manifest,
                    "file_index": current_file_index,
                    "row_index": current_row_index,
                    "seen_count": seen,
                    "inserted_count": inserted,
                    "updated_count": updated,
                }
                job.checkpoint = checkpoint
                job.metrics = {
                    "seen_count": seen,
                    "inserted_count": inserted,
                    "updated_count": updated,
                }
                await session.commit()
            if limit is not None and seen >= limit:
                break
        if batch:
            _, new_count, update_count = await bulk_upsert_company_batch(
                session,
                batch,
                source_name=COMPANIES_HOUSE_BULK_SOURCE_NAME,
                source_type=COMPANIES_HOUSE_BULK_SOURCE_TYPE,
                snapshot_date=snapshot_date,
            )
            inserted += new_count
            updated += update_count
        checkpoint = {
            "snapshot_date": snapshot_date,
            "files": [str(path) for path in files],
            "download_manifest": download_manifest,
            "file_index": current_file_index + 1,
            "row_index": 0,
            "seen_count": seen,
            "inserted_count": inserted,
            "updated_count": updated,
        }
        job.checkpoint = checkpoint
        job.metrics = {
            "seen_count": seen,
            "inserted_count": inserted,
            "updated_count": updated,
        }
        await session.commit()
        if limit is not None and seen >= limit:
            break

    return {
        "seen_count": seen,
        "inserted_count": inserted,
        "updated_count": updated,
        "snapshot_date": snapshot_date,
        "files_processed": len(files),
    }


async def dispatch_collection_job(
    session: AsyncSession,
    job: CollectionJob,
    source: DataSource,
    *,
    worker_id: str,
) -> dict:
    if not source.enabled or source.status != "operational":
        raise ValueError("collection source is not enabled and operational")
    if job.job_type != "scheduled_collection":
        raise ValueError(f"unsupported collection job type: {job.job_type}")
    parameters = dict(source.default_parameters or {})
    parameters.update(job.parameters or {})
    if source.code == "companies_house_search":
        return await _run_companies_house_search(session, job, parameters)
    if source.code == "gleif_lei_search":
        return await _run_gleif_search(session, job, parameters)
    if source.code == "abn_lookup_search":
        return await _run_abn_search(session, job, parameters)
    if source.code == "companies_house_bulk_snapshot":
        return await _run_companies_house_bulk(
            session, job, parameters, worker_id=worker_id
        )
    raise ValueError(f"no worker adapter registered for source: {source.code}")


async def _heartbeat_loop(
    job_id: int, worker_id: str, *, interval_seconds: int = 60
) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with SessionLocal() as session:
                job = await session.get(CollectionJob, job_id)
                if job is None or job.status != "running" or job.locked_by != worker_id:
                    return
                await heartbeat_job(session, job, worker_id=worker_id)
                await session.commit()
        except ValueError:
            return
        except Exception:
            logger.exception("collection worker heartbeat failed", extra={"job_id": job_id})


async def run_worker_once(
    worker_id: str, *, lease_heartbeat_seconds: int = 60
) -> bool:
    async with SessionLocal() as claim_session:
        job = await claim_next_job(claim_session, worker_id=worker_id)
        if job is None:
            return False
        job_id = job.id
        await claim_session.commit()

    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(
            job_id,
            worker_id,
            interval_seconds=lease_heartbeat_seconds,
        )
    )
    try:
        async with SessionLocal() as session:
            job = await session.get(CollectionJob, job_id)
            if job is None or job.locked_by != worker_id:
                return True
            source = await session.get(DataSource, job.source_id)
            if source is None:
                raise ValueError("collection source not found")
            metrics = await dispatch_collection_job(
                session, job, source, worker_id=worker_id
            )
            await session.refresh(job)
            if job.status != "running" or job.locked_by != worker_id:
                raise RuntimeError("worker lease was lost before job completion")
            await complete_job(session, job, metrics=metrics)
            await session.commit()
            logger.info(
                "collection job completed",
                extra={"job_id": job_id, "source_code": source.code, "metrics": metrics},
            )
    except Exception as exc:
        logger.exception("collection job failed", extra={"job_id": job_id})
        async with SessionLocal() as session:
            job = await session.get(CollectionJob, job_id)
            if job and job.status == "running" and job.locked_by == worker_id:
                await fail_job(session, job, exc, checkpoint=job.checkpoint)
                await session.commit()
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("collection worker heartbeat task stopped", extra={"job_id": job_id})
    return True


async def run_worker(
    worker_id: str | None = None,
    *,
    poll_seconds: float = 5.0,
    once: bool = False,
) -> None:
    if poll_seconds < 0.5:
        raise ValueError("poll_seconds must be at least 0.5")
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    if not worker_id.strip():
        raise ValueError("worker_id must not be empty")
    while True:
        async with SessionLocal() as session:
            await requeue_stale_jobs(session)
            await enqueue_due_jobs(session)
            await session.commit()
        processed = await run_worker_once(worker_id)
        if once:
            return
        if not processed:
            await asyncio.sleep(poll_seconds)
