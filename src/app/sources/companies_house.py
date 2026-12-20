from dataclasses import dataclass, field

import httpx

BASE_URL = "https://api.company-information.service.gov.uk"


@dataclass
class CompaniesHouseClient:
    api_key: str
    timeout: float = 30
    user_agent: str = "GlobalCompanyIntelligence/0.1"
    _client: httpx.AsyncClient = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.api_key.strip():
            raise ValueError("Companies House API key is required")
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            auth=(self.api_key, ""),
            timeout=self.timeout,
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def search_companies(
        self, query: str, *, items_per_page: int = 100, start_index: int = 0
    ) -> dict:
        if not query.strip():
            raise ValueError("query must not be empty")
        if not 1 <= items_per_page <= 100 or start_index < 0:
            raise ValueError("invalid pagination parameters")
        response = await self._client.get(
            "/search/companies",
            params={
                "q": query,
                "items_per_page": items_per_page,
                "start_index": start_index,
            },
        )
        if response.status_code == 429:
            raise RuntimeError("Companies House rate limit reached (HTTP 429)")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
            raise ValueError("Unexpected Companies House response schema")
        return payload
