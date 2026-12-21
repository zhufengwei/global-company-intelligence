import asyncio
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from time import monotonic
from typing import Any
from xml.sax.saxutils import escape

import httpx

BASE_URL = "https://abr.business.gov.au/abrxmlsearch/AbrXmlSearch.asmx"
SOURCE_NAME = "Australian Business Register ABN Lookup"
SOURCE_TYPE = "official_registry"
STATE_CODES = ("ACT", "NSW", "NT", "QLD", "SA", "TAS", "VIC", "WA")
ABN_WEIGHTS = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
ABR_NAMESPACE = "http://abr.business.gov.au/ABRXMLSearch/"
SOAP_NAMESPACE = "http://schemas.xmlsoap.org/soap/envelope/"


def is_valid_abn(value: str) -> bool:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) != 11:
        return False
    numbers = [int(char) for char in digits]
    numbers[0] -= 1
    return sum(
        number * weight for number, weight in zip(numbers, ABN_WEIGHTS)
    ) % 89 == 0


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _first_text(node: ET.Element, names: set[str]) -> str | None:
    for element in node.iter():
        if _local_name(element.tag) in names and element.text:
            value = element.text.strip()
            if value:
                return value
    return None


def _section_text(
    node: ET.Element, section_names: set[str], value_names: set[str]
) -> str | None:
    for element in node.iter():
        if _local_name(element.tag) in section_names:
            value = _first_text(element, value_names)
            if value:
                return value
    return None


def _parse_entity(node: ET.Element) -> dict[str, Any] | None:
    abn = _first_text(node, {"identifierValue"})
    if not abn:
        return None
    abn = re.sub(r"\D", "", abn)
    if not is_valid_abn(abn):
        return None

    # Deliberately accept organisation names only; do not ingest sole-trader
    # personal names into the company universe.
    legal_name = _section_text(node, {"mainName"}, {"organisationName"})
    if not legal_name:
        return None

    status = _first_text(node, {"identifierStatus", "entityStatusCode"})
    entity_type = _first_text(node, {"entityDescription", "entityTypeDescription"})
    entity_type_code = _first_text(node, {"entityTypeCode"})
    state = _first_text(node, {"stateCode"})
    postcode = _first_text(node, {"postcode"})
    gst_status = _first_text(node, {"GSTStatus", "gstStatus"})
    gst_from = _first_text(node, {"GSTStatusFromDate", "gstStatusFromDate"})
    if not gst_status:
        gst_node = next(
            (element for element in node.iter() if _local_name(element.tag) == "goodsAndServicesTax"),
            None,
        )
        if gst_node is not None:
            gst_from = _first_text(gst_node, {"effectiveFrom"})
            gst_to = _first_text(gst_node, {"effectiveTo"})
            if gst_from and gst_from != "0001-01-01":
                gst_status = (
                    "Registered"
                    if not gst_to or gst_to == "0001-01-01"
                    else "Not currently registered"
                )

    address = {}
    if state:
        address["state"] = state.upper()
    if postcode:
        address["postcode"] = postcode
    gst_note = (
        f" GST status: {gst_status}"
        + (f" from {gst_from}." if gst_from else ".")
        if gst_status
        else ""
    )
    return {
        "country_code": "AU",
        "registry_id": f"ABN:{abn}",
        "legal_name": legal_name,
        "company_status": status,
        "company_type": entity_type or entity_type_code,
        "registered_address": address or None,
        "sic_codes": [],
        "source_url": f"https://abr.business.gov.au/ABN/View?abn={abn}",
        "evidence_note": (
            "Australian Business Register ABN Lookup public record."
            + gst_note
            + " Public fields are limited to those returned by ABR; "
            "no street address, phone number or ANZSIC activity code is inferred."
        ),
    }


def parse_abn_response(xml_text: str) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError("ABN Lookup returned invalid XML") from exc

    fault = _first_text(root, {"faultstring", "exceptionDescription"})
    if fault:
        raise ValueError(f"ABN Lookup service error: {fault[:500]}")

    record_nodes = [
        node
        for node in root.iter()
        if _local_name(node.tag) in {
            "searchResultsRecord",
            "businessEntity202001",
            "businessEntity",
        }
    ]
    if not record_nodes:
        record_nodes = [root]

    records = []
    seen_abns = set()
    for node in record_nodes:
        record = _parse_entity(node)
        if record is None or record["registry_id"] in seen_abns:
            continue
        seen_abns.add(record["registry_id"])
        records.append(record)
    return records


def _soap_envelope(operation_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap="{SOAP_NAMESPACE}"><soap:Body>{operation_xml}</soap:Body></soap:Envelope>'
    )


@dataclass
class AbnLookupClient:
    """Async ABR XML client using the registered Web Services GUID."""

    guid: str
    timeout: float = 30
    user_agent: str = "GlobalCompanyIntelligence/0.2"
    min_request_interval_seconds: float = 2.0
    _client: httpx.AsyncClient = field(init=False, repr=False)
    _last_request_at: float | None = field(default=None, init=False, repr=False)
    _request_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.guid or not self.guid.strip():
            raise ValueError("ABN_LOOKUP_GUID is required")
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=self.timeout,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/xml, text/xml",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _post(self, operation: str, operation_xml: str) -> str:
        body = _soap_envelope(operation_xml)
        async with self._request_lock:
            if self._last_request_at is not None:
                elapsed = monotonic() - self._last_request_at
                delay = self.min_request_interval_seconds - elapsed
                if delay > 0:
                    await asyncio.sleep(delay)
            self._last_request_at = monotonic()
            response = await self._client.post(
                BASE_URL,
                content=body.encode("utf-8"),
                headers={
                    "Content-Type": "text/xml; charset=utf-8",
                    "SOAPAction": f'"{ABR_NAMESPACE}{operation}"',
                },
            )
        if response.status_code == 429:
            raise RuntimeError("ABN Lookup returned HTTP 429; reduce request frequency")
        response.raise_for_status()
        return response.text

    async def search_by_name(
        self,
        name: str,
        *,
        max_results: int = 100,
        state_code: str | None = None,
        postcode: str | None = None,
        active_only: bool = True,
    ) -> list[dict[str, Any]]:
        if not name.strip():
            raise ValueError("name must not be empty")
        if not 1 <= max_results <= 500:
            raise ValueError("max_results must be between 1 and 500")
        if state_code and state_code.upper() not in STATE_CODES:
            raise ValueError(f"state_code must be one of {STATE_CODES}")
        if postcode and not re.fullmatch(r"\d{4}", postcode):
            raise ValueError("postcode must contain four digits")

        states = "".join(
            f"<{code}>{'Y' if state_code is None or code == state_code.upper() else 'N'}</{code}>"
            for code in STATE_CODES
        )
        operation_xml = (
            f'<ABRSearchByNameAdvanced2012 xmlns="{ABR_NAMESPACE}">'
            "<externalNameSearch>"
            f"<maxSearchResults>{max_results}</maxSearchResults>"
            "<searchWidth>Typical</searchWidth>"
            "<minimumScore>90</minimumScore>"
            f"<authenticationGuid>{escape(self.guid.strip())}</authenticationGuid>"
            f"<name>{escape(name.strip())}</name>"
            "<filters><nameType><tradingName>Y</tradingName>"
            "<legalName>Y</legalName><businessName>Y</businessName></nameType>"
            f"<postcode>{escape(postcode or 'ALL')}</postcode>"
            f"<stateCode>{states}</stateCode></filters>"
            "</externalNameSearch>"
            f"<authenticationGuid>{escape(self.guid.strip())}</authenticationGuid>"
            "</ABRSearchByNameAdvanced2012>"
        )
        xml_text = await self._post("ABRSearchByNameAdvanced2012", operation_xml)
        records = parse_abn_response(xml_text)
        if active_only:
            records = [
                item for item in records
                if not item.get("company_status")
                or item["company_status"].casefold() == "active"
            ]
        return records[:max_results]

    async def search_by_abn(
        self, abn: str, *, include_historical_details: bool = False
    ) -> dict[str, Any] | None:
        digits = re.sub(r"\D", "", abn or "")
        if not is_valid_abn(digits):
            raise ValueError("ABN must be a valid 11-digit Australian Business Number")
        operation_xml = (
            f'<SearchByABNv202001 xmlns="{ABR_NAMESPACE}">'
            f"<searchString>{digits}</searchString>"
            f"<includeHistoricalDetails>{'Y' if include_historical_details else 'N'}</includeHistoricalDetails>"
            f"<authenticationGuid>{escape(self.guid.strip())}</authenticationGuid>"
            "</SearchByABNv202001>"
        )
        xml_text = await self._post("SearchByABNv202001", operation_xml)
        records = parse_abn_response(xml_text)
        return records[0] if records else None
