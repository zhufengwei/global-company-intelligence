import httpx
import pytest
import respx

from app.sources.companies_house import BASE_URL, CompaniesHouseClient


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
