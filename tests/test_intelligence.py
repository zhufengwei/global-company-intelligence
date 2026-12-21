from types import SimpleNamespace

import pytest

from app.intelligence import add_buying_signal, add_company_role, add_product_fit
from app.models import BuyingSignal, CompanyRole, ProductFit


class FakeSession:
    def __init__(self, source_type: str | None = "company_website"):
        self.source_type = source_type
        self.added = []
        self.flush_count = 0

    async def execute(self, statement):
        return SimpleNamespace(scalar_one_or_none=lambda: self.source_type)

    def add(self, record):
        self.added.append(record)

    async def flush(self):
        self.flush_count += 1


@pytest.mark.asyncio
async def test_add_role_product_fit_and_signal_require_same_company_evidence():
    session = FakeSession()
    role = await add_company_role(
        session,
        company_id=7,
        source_record_id=11,
        role_code="distributor",
        evidence_excerpt="The company describes itself as an electrical wholesaler.",
        confidence=0.9,
    )
    fit = await add_product_fit(
        session,
        company_id=7,
        source_record_id=11,
        sector_code="power_accessories",
        product_label="Power line hardware",
        evidence_excerpt="Its catalog lists line clamps and connectors.",
        evidence_status="observed",
    )
    signal = await add_buying_signal(
        session,
        company_id=7,
        source_record_id=11,
        signal_type="supplier_search",
        title="Seeking new suppliers",
        evidence_excerpt="The company publicly requests new component suppliers.",
        evidence_status="observed",
        confidence=0.95,
    )

    assert isinstance(role, CompanyRole)
    assert isinstance(fit, ProductFit)
    assert isinstance(signal, BuyingSignal)
    assert role.review_status == fit.review_status == signal.review_status == "pending"
    assert role.source_record_id == fit.source_record_id == signal.source_record_id == 11
    assert sum(isinstance(item, (CompanyRole, ProductFit, BuyingSignal)) for item in session.added) == 3
    assert sum(getattr(item, "event_type", None) in {
        "company_role_created", "product_fit_created", "buying_signal_created"
    } for item in session.added) == 3
    assert session.flush_count == 6


@pytest.mark.asyncio
async def test_qualification_records_reject_unlinked_or_cross_company_evidence():
    session = FakeSession(source_type=None)
    with pytest.raises(ValueError, match="same company"):
        await add_buying_signal(
            session,
            company_id=7,
            source_record_id=99,
            signal_type="expansion",
            evidence_excerpt="A public source reports a new facility.",
        )
    assert session.added == []


@pytest.mark.asyncio
async def test_qualification_records_reject_unknown_codes_and_empty_evidence():
    session = FakeSession()
    with pytest.raises(ValueError, match="role_code"):
        await add_company_role(
            session,
            company_id=7,
            source_record_id=11,
            role_code="buyer_maybe",
            evidence_excerpt="Evidence.",
        )
    with pytest.raises(ValueError, match="sector_code"):
        await add_product_fit(
            session,
            company_id=7,
            source_record_id=11,
            sector_code="general_industry",
            product_label="Unknown",
            evidence_excerpt="Evidence.",
        )
    with pytest.raises(ValueError, match="signal_type"):
        await add_buying_signal(
            session,
            company_id=7,
            source_record_id=11,
            signal_type="purchase_intent_guess",
            evidence_excerpt="Evidence.",
        )
    with pytest.raises(ValueError, match="evidence_excerpt"):
        await add_buying_signal(
            session,
            company_id=7,
            source_record_id=11,
            signal_type="supplier_search",
            evidence_excerpt=" ",
        )
    with pytest.raises(ValueError, match="confidence"):
        await add_buying_signal(
            session,
            company_id=7,
            source_record_id=11,
            signal_type="supplier_search",
            evidence_excerpt="Evidence.",
            confidence=1.5,
        )


@pytest.mark.asyncio
async def test_registry_sources_cannot_be_used_as_buying_intent_evidence():
    session = FakeSession(source_type="official_lei_registry")
    with pytest.raises(ValueError, match="registry-only"):
        await add_buying_signal(
            session,
            company_id=7,
            source_record_id=11,
            signal_type="supplier_search",
            evidence_excerpt="The company is registered and active.",
        )
    assert session.added == []
