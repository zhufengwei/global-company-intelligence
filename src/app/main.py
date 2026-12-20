from fastapi import Depends, FastAPI, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Company

app = FastAPI(title="Global Company Intelligence", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/companies")
async def list_companies(
    country_code: str | None = Query(default=None, min_length=2, max_length=2),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    statement = select(Company).order_by(Company.id.desc()).limit(limit)
    if country_code:
        statement = statement.where(Company.country_code == country_code.upper())
    if q:
        statement = statement.where(Company.normalized_name.contains(q.casefold()))
    result = await session.execute(statement)
    return [
        {
            "country_code": company.country_code,
            "registry_id": company.registry_id,
            "legal_name": company.legal_name,
            "status": company.company_status,
            "sic_codes": company.sic_codes,
            "sector_tags": company.sector_tags,
        }
        for company in result.scalars()
    ]
