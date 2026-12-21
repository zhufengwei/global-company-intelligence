import httpx
import pytest
import respx

from app.sources.abn_lookup import (
    BASE_URL,
    AbnLookupClient,
    is_valid_abn,
    parse_abn_response,
)


SAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<ABRPayloadSearchResults>
  <response>
    <searchResultsList>
      <searchResultsRecord>
        <ABN>
          <identifierValue>53004085616</identifierValue>
          <identifierStatus>Active</identifierStatus>
        </ABN>
        <mainName><organisationName>Example Holdings Pty Ltd</organisationName></mainName>
        <mainBusinessPhysicalAddress>
          <stateCode>NSW</stateCode><postcode>2000</postcode>
        </mainBusinessPhysicalAddress>
        <entityType>
          <entityTypeCode>PRV</entityTypeCode>
          <entityDescription>Australian Private Company</entityDescription>
        </entityType>
        <goodsAndServicesTax>
          <GST><GSTStatus>Registered</GSTStatus><GSTStatusFromDate>2020-01-01</GSTStatusFromDate></GST>
        </goodsAndServicesTax>
      </searchResultsRecord>
    </searchResultsList>
  </response>
</ABRPayloadSearchResults>
"""


def test_abn_checksum_validation():
    assert is_valid_abn("53 004 085 616")
    assert not is_valid_abn("53004085617")
    assert not is_valid_abn("12345")


def test_parse_abn_search_result_maps_only_public_company_fields():
    records = parse_abn_response(SAMPLE_XML)
    assert len(records) == 1
    company = records[0]
    assert company["country_code"] == "AU"
    assert company["registry_id"] == "ABN:53004085616"
    assert company["legal_name"] == "Example Holdings Pty Ltd"
    assert company["company_status"] == "Active"
    assert company["company_type"] == "Australian Private Company"
    assert company["registered_address"] == {"state": "NSW", "postcode": "2000"}
    assert company["sic_codes"] == []
    assert "GST status: Registered" in company["evidence_note"]
    assert "no street address, phone number or ANZSIC" in company["evidence_note"]


def test_parser_does_not_ingest_personal_only_names():
    xml = """<ABRPayloadSearchResults><response><searchResultsList>
      <searchResultsRecord>
        <ABN><identifierValue>53004085616</identifierValue></ABN>
        <mainName><individualName><givenName>Alex</givenName><familyName>Smith</familyName></individualName></mainName>
      </searchResultsRecord>
    </searchResultsList></response></ABRPayloadSearchResults>"""
    assert parse_abn_response(xml) == []


@pytest.mark.asyncio
@respx.mock
async def test_search_by_name_uses_guid_state_and_postcode_filters():
    route = respx.post(BASE_URL).mock(
        return_value=httpx.Response(200, text=SAMPLE_XML)
    )
    client = AbnLookupClient("test-guid", min_request_interval_seconds=0)
    try:
        records = await client.search_by_name(
            "Example Holdings",
            max_results=20,
            state_code="NSW",
            postcode="2000",
        )
        assert route.called
        body = route.calls.last.request.content.decode()
        assert "<ABRSearchByNameAdvanced2012" in body
        assert "<name>Example Holdings</name>" in body
        assert "<maxSearchResults>20</maxSearchResults>" in body
        assert "<businessName>Y</businessName>" in body
        assert "<authenticationGuid>test-guid</authenticationGuid>" in body
        assert "<postcode>2000</postcode>" in body
        assert "<NSW>Y</NSW>" in body
        assert "<VIC>N</VIC>" in body
        assert len(records) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
@respx.mock
async def test_search_by_abn_validates_checksum_and_uses_authentication_guid():
    route = respx.post(BASE_URL).mock(
        return_value=httpx.Response(200, text=SAMPLE_XML)
    )
    client = AbnLookupClient("test-guid", min_request_interval_seconds=0)
    try:
        record = await client.search_by_abn("53 004 085 616")
        assert route.called
        body = route.calls.last.request.content.decode()
        assert "<SearchByABNv202001" in body
        assert "<searchString>53004085616</searchString>" in body
        assert "<authenticationGuid>test-guid</authenticationGuid>" in body
        assert record["registry_id"] == "ABN:53004085616"
        with pytest.raises(ValueError, match="valid 11-digit"):
            await client.search_by_abn("12345678901")
    finally:
        await client.close()


@pytest.mark.asyncio
@respx.mock
async def test_rate_limit_is_reported_and_missing_guid_fails_closed():
    with pytest.raises(ValueError, match="GUID is required"):
        AbnLookupClient("")
    respx.post(BASE_URL).mock(return_value=httpx.Response(429))
    client = AbnLookupClient("test-guid", min_request_interval_seconds=0)
    try:
        with pytest.raises(RuntimeError, match="HTTP 429"):
            await client.search_by_name("Example")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_search_validates_state_postcode_and_result_limit():
    client = AbnLookupClient("test-guid", min_request_interval_seconds=0)
    try:
        with pytest.raises(ValueError, match="state_code"):
            await client.search_by_name("Example", state_code="XX")
        with pytest.raises(ValueError, match="postcode"):
            await client.search_by_name("Example", postcode="123")
        with pytest.raises(ValueError, match="max_results"):
            await client.search_by_name("Example", max_results=201)
    finally:
        await client.close()



def test_parse_abr_business_entity_and_gst_effective_dates():
    xml = """<ABRPayloadSearchResults xmlns="http://abr.business.gov.au/ABRXMLSearch/">
      <response><businessEntity>
        <ABN><identifierValue>53004085616</identifierValue></ABN>
        <entityStatus><entityStatusCode>Active</entityStatusCode></entityStatus>
        <entityType><entityTypeCode>PRV</entityTypeCode><entityDescription>Australian Private Company</entityDescription></entityType>
        <mainName><organisationName>Example Public Company Pty Ltd</organisationName></mainName>
        <mainBusinessPhysicalAddress><stateCode>ACT</stateCode><postcode>2600</postcode></mainBusinessPhysicalAddress>
        <goodsAndServicesTax><effectiveFrom>2020-01-01</effectiveFrom><effectiveTo>0001-01-01</effectiveTo></goodsAndServicesTax>
      </businessEntity></response>
    </ABRPayloadSearchResults>"""
    company = parse_abn_response(xml)[0]
    assert company["company_status"] == "Active"
    assert company["company_type"] == "Australian Private Company"
    assert company["registered_address"] == {"state": "ACT", "postcode": "2600"}
    assert "GST status: Registered from 2020-01-01" in company["evidence_note"]
