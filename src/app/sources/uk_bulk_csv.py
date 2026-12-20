import csv
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path


def _get(row: dict[str, str], key: str) -> str | None:
    value = row.get(key)
    return value.strip() if value and value.strip() else None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def iter_companies_house_csv(path: str | Path) -> Iterator[dict]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {"CompanyName", "CompanyNumber"}.issubset(reader.fieldnames):
            raise ValueError("Unrecognized CSV schema: expected CompanyName and CompanyNumber")
        for row in reader:
            name = _get(row, "CompanyName")
            number = _get(row, "CompanyNumber")
            if not name or not number:
                continue
            address_keys = (
                "RegAddress.AddressLine1",
                "RegAddress.AddressLine2",
                "RegAddress.PostTown",
                "RegAddress.County",
                "RegAddress.PostCode",
                "RegAddress.Country",
            )
            address = [_get(row, key) for key in address_keys]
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
                "company_status": _get(row, "CompanyStatus"),
                "company_type": _get(row, "CompanyCategory"),
                "registered_address": ", ".join(part for part in address if part),
                "incorporation_date": _date(_get(row, "IncorporationDate")),
                "sic_codes": sic_codes,
            }
