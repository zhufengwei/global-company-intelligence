import hashlib
import re
import zipfile
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx


INDEX_URL = "https://download.companieshouse.gov.uk/en_output.html"
DOWNLOAD_HOST = "download.companieshouse.gov.uk"
SINGLE_RE = re.compile(r"BasicCompanyDataAsOneFile-(\d{4}-\d{2}-\d{2})\.zip$")
PART_RE = re.compile(r"BasicCompanyData-(\d{4}-\d{2}-\d{2})-part(\d+)_([0-9]+)\.zip$")


@dataclass(frozen=True)
class SnapshotFile:
    snapshot_date: date
    filename: str
    url: str
    part_number: int | None = None
    part_count: int | None = None


@dataclass(frozen=True)
class DownloadedSnapshot:
    snapshot: SnapshotFile
    path: Path
    size_bytes: int
    sha256: str


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.links.append(href)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_snapshot_index(html: str) -> list[SnapshotFile]:
    """Select the newest official snapshot; prefer the single ZIP over its split parts."""
    parser = _LinkParser()
    parser.feed(html)
    single_files: dict[date, SnapshotFile] = {}
    part_files: dict[date, list[SnapshotFile]] = {}
    for href in parser.links:
        url = urljoin(INDEX_URL, href)
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != DOWNLOAD_HOST:
            continue
        filename = Path(parsed.path).name
        single = SINGLE_RE.fullmatch(filename)
        if single:
            snapshot_date = date.fromisoformat(single.group(1))
            single_files[snapshot_date] = SnapshotFile(snapshot_date, filename, url)
            continue
        part = PART_RE.fullmatch(filename)
        if part:
            snapshot_date = date.fromisoformat(part.group(1))
            part_files.setdefault(snapshot_date, []).append(
                SnapshotFile(
                    snapshot_date,
                    filename,
                    url,
                    part_number=int(part.group(2)),
                    part_count=int(part.group(3)),
                )
            )
    dates = set(single_files) | set(part_files)
    if not dates:
        raise ValueError("No recognized Companies House basic-data ZIP links found")
    latest = max(dates)
    if latest in single_files:
        return [single_files[latest]]
    parts = sorted(part_files[latest], key=lambda item: item.part_number or 0)
    expected = parts[0].part_count
    numbers = [item.part_number for item in parts]
    if expected is None or numbers != list(range(1, expected + 1)):
        raise ValueError(f"Incomplete Companies House snapshot parts for {latest.isoformat()}")
    return parts


async def discover_latest_snapshot(
    *, timeout_seconds: float = 45, user_agent: str = "GlobalCompanyIntelligence/0.1"
) -> list[SnapshotFile]:
    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers={"User-Agent": user_agent},
    ) as client:
        response = await client.get(INDEX_URL)
        response.raise_for_status()
        return parse_snapshot_index(response.text)


async def download_snapshot_file(
    snapshot: SnapshotFile,
    directory: str | Path,
    *,
    timeout_seconds: float = 120,
    user_agent: str = "GlobalCompanyIntelligence/0.1",
) -> DownloadedSnapshot:
    parsed = urlparse(snapshot.url)
    if parsed.scheme != "https" or parsed.hostname != DOWNLOAD_HOST:
        raise ValueError("Snapshot URL must use the official Companies House download host")
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / snapshot.filename
    if destination.is_file() and zipfile.is_zipfile(destination):
        return DownloadedSnapshot(
            snapshot, destination, destination.stat().st_size, _file_sha256(destination)
        )

    partial = destination.with_suffix(destination.suffix + ".part")
    digest = hashlib.sha256()
    size = 0
    timeout = httpx.Timeout(timeout_seconds, read=None)
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        ) as client:
            async with client.stream("GET", snapshot.url) as response:
                response.raise_for_status()
                with partial.open("wb") as output:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        if not chunk:
                            continue
                        output.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    if not zipfile.is_zipfile(partial):
        partial.unlink(missing_ok=True)
        raise ValueError(f"Downloaded file is not a valid ZIP archive: {snapshot.filename}")
    partial.replace(destination)
    return DownloadedSnapshot(snapshot, destination, size, digest.hexdigest())
