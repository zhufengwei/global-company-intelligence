import asyncio
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

import httpx

BASE_URL = "https://api.gleif.org/api/v1"
SOURCE_NAME = "GLEIF Global LEI Index"
SOURCE_TYPE = "official_lei_registry"


@dataclass
class GleifClient:
    """Small async client for GLEIF's public LEI records API."""

    timeout: float = 30
    user_agent: str = "GlobalCompanyIntelligence/0.1"
    min_request_interval_seconds: float = 1.05
    _client: httpx.AsyncClient = field(init=False, repr=False)
    _last_request_at: float | None = field(default=None, init=False, repr=False)
    _request_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=self.timeout,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/vnd.api+json",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def search_lei_records(
        self, name: str, *, page_number: int = 1, page_size: int = 100
    ) -> dict[str, Any]:
        if not name.strip():
            raise ValueError("name must not be empty")
        if page_number < 1 or not 1 <= page_size <= 200:
            raise ValueError("invalid GLEIF pagination parameters")
        async with self._request_lock:
            if self._last_request_at is not None:
                elapsed = monotonic() - self._last_request_at
                delay = self.min_request_interval_seconds - elapsed
                if delay > 0:
                    await asyncio.sleep(delay)
            self._last_request_at = monotonic()
            response = await self._client.get(
                "/lei-records",
                params={
                    "filter[entity.legalName]": name.strip(),
                    "page[number]": page_number,
                    "page[size]": page_size,
                },
            )
        if response.status_code == 429:
            raise RuntimeError("GLEIF API rate limit reached (HTTP 429)")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Unexpected GLEIF API response schema")
        return payload


def lei_record_to_company(record: dict[str, Any]) -> dict[str, Any] | None:
    """Map one JSON:API LEI record into the shared company schema.

    A LEI is namespaced in registry_id so it cannot collide with a national
    company-register identifier. The jurisdiction country is preferred for
    stable identity partitioning; the legal-address country remains in address.
    """
    lei = record.get("id")
    attributes = record.get("attributes") or {}
    entity = attributes.get("entity") or {}
    legal_name = (entity.get("legalName") or {}).get("name")
    if not isinstance(lei, str) or not lei.strip() or not isinstance(legal_name, str):
        return None
    legal_name = legal_name.strip()
    if not legal_name:
        return None

    legal_address = entity.get("legalAddress") or {}
    registration = attributes.get("registration") or {}
    jurisdiction = registration.get("jurisdiction")
    jurisdiction_country = (
        jurisdiction[:2]
        if isinstance(jurisdiction, str) and len(jurisdiction) >= 2
        else None
    )
    address_country = legal_address.get("country")
    country_code = jurisdiction_country or address_country
    if (
        not isinstance(country_code, str)
        or len(country_code) != 2
        or not country_code.isalpha()
    ):
        return None
    country_code = country_code.upper()

    address_lines = legal_address.get("addressLines") or []
    if isinstance(address_lines, str):
        address_lines = [address_lines]
    address = {
        key: value
        for key, value in {
            "address_lines": address_lines,
            "city": legal_address.get("city"),
            "region": legal_address.get("region"),
            "postal_code": legal_address.get("postalCode"),
            "country": address_country or country_code,
        }.items()
        if value
    }
    legal_form = entity.get("legalForm") or {}
    return {
        "country_code": country_code,
        "registry_id": f"LEI:{lei.strip().upper()}",
        "legal_name": legal_name,
        "company_status": entity.get("status") or registration.get("status"),
        "company_type": legal_form.get("id"),
        "registered_address": address or None,
        "sic_codes": [],
        "source_url": f"{BASE_URL}/lei-records/{lei.strip().upper()}",
        "evidence_note": (
            "GLEIF LEI reference data (Level 1). Confirms an LEI record and "
            "reported legal-entity reference details; it is not evidence of "
            "products, customer role, or current purchasing intent."
        ),
    }
