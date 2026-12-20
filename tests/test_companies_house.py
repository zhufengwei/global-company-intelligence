import io
import zipfile
from datetime import date

import httpx
import pytest
import respx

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
