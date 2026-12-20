import csv
import re
import zipfile
from collections.abc import Iterator
from datetime import date
from io import TextIOWrapper
from pathlib import Path
from typing import TextIO


def _value(row: dict[str, str], key: str) -> str | None:
    value = row.get(key)
    return value.strip() if value and value.strip() else None


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _iter_csv_stream(stream: TextIO) -> Iterator[dict]:
    reader = csv.DictReader(stream)
    required = {"CompanyName", "CompanyNumber"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise ValueError("Unrecognized CSV schema: expected CompanyName and CompanyNumber")
    for row in reader:
        name = _value(row, "CompanyName")
        number = _value(row, "CompanyNumber")
        if not name or not number:
            continue
        address_keys = (
            "RegAddress.CareOf",
            "RegAddress.POBox",
            "RegAddress.AddressLine1",
            "RegAddress.AddressLine2",
            "RegAddress.PostTown",
            "RegAddress.County",
            "RegAddress.PostCode",
            "RegAddress.Country",
        )
        address = {
            key.split(".")[-1].lower(): value
            for key in address_keys
            if (value := _value(row, key))
        }
        sic_codes = []
        for key, value in row.items():
            if key.startswith("SICCode.SicText_") and value:
                match = re.match(r"^\s*(\d{5})", value)
                if match:
                    sic_codes.append(match.group(1))
        yield {
            "country_code": "GB",
            "registry_id": number,
            "legal_name": name,
            "company_status": _value(row, "CompanyStatus"),
            "company_type": _value(row, "CompanyCategory"),
            "registered_address": address or None,
            "incorporation_date": _parse_date(_value(row, "IncorporationDate")),
            "sic_codes": sic_codes,
        }


def iter_companies_house_csv(path: str | Path) -> Iterator[dict]:
    """Stream a plain official basic-company-data CSV."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        yield from _iter_csv_stream(stream)


def iter_companies_house_zip(path: str | Path) -> Iterator[dict]:
    """Stream CSV members directly from an official ZIP without extracting gigabytes to disk."""
    with zipfile.ZipFile(path) as archive:
        members = sorted(
            name
            for name in archive.namelist()
            if name.lower().endswith(".csv") and not name.startswith("__MACOSX/")
        )
        if not members:
            raise ValueError("No CSV member found in Companies House ZIP archive")
        for member in members:
            with archive.open(member) as raw:
                with TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                    yield from _iter_csv_stream(stream)
