from fastapi import Depends, FastAPI, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db import get_session
from app.models import Company
app=FastAPI(title="Global Company Intelligence",version="0.1.0")
@app.get("/health")
async def health() -> dict[str,str]: return {"status":"ok"}
@app.get("/companies")
async def list_companies(country_code: str | None=Query(None,min_length=2,max_length=2),q: str | None=Query(None,min_length=1,max_length=200),limit: int=Query(50,ge=1,le=200),session: AsyncSession=Depends(get_session)) -> list[dict]:
    stmt=select(Company).order_by(Company.id.desc()).limit(limit)
    if country_code: stmt=stmt.where(Company.country_code==country_code.upper())
    if q: stmt=stmt.where(Company.normalized_name.contains(q.lower()))
    rows=(await session.execute(stmt)).scalars()
    return [{"country_code":x.country_code,"registry_id":x.registry_id,"legal_name":x.legal_name,"status":x.company_status,"sic_codes":x.sic_codes,"sector_tags":x.sector_tags} for x in rows]
