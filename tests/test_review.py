from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import (
    BuyingSignal,
    CompanyFieldConflict,
    CompanyMatchCandidate,
    CompanyWebsiteCheck,
    ReviewQueueItem,
)
from app.review import (
    assess_company_match,
    compute_company_quality,
    create_match_candidate,
    get_company_audit_trail,
    record_field_conflict,
    record_website_check,
    resolve_review_item,
)


class FakeResult:
    def __init__(self, scalar=None, scalars=None):
        self.scalar = scalar
        self.scalar_values = scalars or []

    def scalar_one_or_none(self):
        return self.scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self.scalar_values)


class FakeSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.added = []
        self.next_id = 100

    async def execute(self, statement):
        if not self.responses:
            raise AssertionError("unexpected database query")
        return self.responses.pop(0)

    def add(self, item):
        self.added.append(item)

    def add_all(self, items):
        self.added.extend(items)

    async def flush(self):
        for item in self.added:
            if getattr(item, "id", None) is None:
                item.id = self.next_id
                self.next_id += 1


def test_match_assessment_only_creates_reviewable_candidates():
    left = SimpleNamespace(
        id=1,
        country_code="GB",
        legal_name="Acme Power Systems Ltd",
        website_url="https://www.acmepower.example",
    )
    same_domain = SimpleNamespace(
        id=2,
        country_code="US",
        legal_name="Acme Global Trading Inc",
        website_url="https://acmepower.example/contact",
    )
    assert assess_company_match(left, same_domain)["match_type"] == "domain"

    similar_name = SimpleNamespace(
        id=3,
        country_code="GB",
        legal_name="Acme Power Systems Ltd",
        website_url="https://different.example",
    )
    assert assess_company_match(left, similar_name)["match_type"] == "name"

    unrelated = SimpleNamespace(
        id=4,
        country_code="GB",
        legal_name="Northern Mining Supplies",
        website_url=None,
    )
    assert assess_company_match(left, unrelated) is None
    assert assess_company_match(left, left) is None


@pytest.mark.asyncio
async def test_match_candidate_is_canonical_and_creates_review_and_audit_records():
    session = FakeSession(
        responses=[
            FakeResult(scalar=None),
            FakeResult(scalars=[1, 2]),
        ]
    )
    candidate = await create_match_candidate(
        session,
        company_id=2,
        candidate_company_id=1,
        match_type="domain",
        similarity=1.0,
        reason="Both records use the same public website domain.",
    )
    assert isinstance(candidate, CompanyMatchCandidate)
    assert (candidate.company_id, candidate.candidate_company_id) == (1, 2)
    assert candidate.status == "pending"
    assert any(
        isinstance(item, ReviewQueueItem) and item.subject_id == candidate.id
        for item in session.added
    )
    assert sum(getattr(item, "event_type", None) == "match_candidate_created" for item in session.added) == 2


@pytest.mark.asyncio
async def test_field_conflicts_keep_both_values_and_enter_review_queue():
    session = FakeSession(
        responses=[
            FakeResult(scalar=55),
            FakeResult(scalar=None),
        ]
    )
    conflict = await record_field_conflict(
        session,
        company_id=7,
        source_record_id=55,
        field_name="legal_name",
        existing_value="Example Holdings Ltd",
        incoming_value="Example Holdings Limited",
        reason="Two independent sources report different legal names.",
    )
    assert isinstance(conflict, CompanyFieldConflict)
    assert conflict.existing_value == {"value": "Example Holdings Ltd"}
    assert conflict.incoming_value == {"value": "Example Holdings Limited"}
    assert conflict.status == "pending"
    assert any(isinstance(item, ReviewQueueItem) for item in session.added)
    assert any(
        getattr(item, "event_type", None) == "field_conflict_detected"
        for item in session.added
    )


@pytest.mark.asyncio
async def test_equal_field_values_do_not_create_false_conflicts():
    session = FakeSession()
    result = await record_field_conflict(
        session,
        company_id=7,
        source_record_id=55,
        field_name="legal_name",
        existing_value="Same Name Ltd",
        incoming_value="Same Name Ltd",
        reason="Values agree.",
    )
    assert result is None
    assert session.added == []


@pytest.mark.asyncio
async def test_website_failure_creates_review_item_and_audit_event():
    session = FakeSession()
    check = await record_website_check(
        session,
        company_id=7,
        website_url="https://example.invalid",
        status="error",
        error_message="DNS lookup failed",
    )
    assert isinstance(check, CompanyWebsiteCheck)
    assert check.status == "error"
    assert any(
        isinstance(item, ReviewQueueItem)
        and item.review_type == "website_validation"
        for item in session.added
    )


def test_quality_score_uses_identity_freshness_website_and_evidence_coverage():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    company = SimpleNamespace(
        country_code="GB",
        registry_id="12345678",
        legal_name="Example Ltd",
        normalized_name="example ltd",
        registered_address={"city": "London"},
        company_status="active",
        company_type="ltd",
        website_url="https://example.com",
    )
    source = SimpleNamespace(retrieved_at=now - timedelta(days=10))
    website = SimpleNamespace(
        checked_at=now - timedelta(days=2),
        status="valid",
    )
    result = compute_company_quality(
        company,
        source_records=[source],
        website_checks=[website],
        roles=[object()],
        product_fits=[object()],
        now=now,
    )
    assert result["identity_completeness"] == 1.0
    assert result["source_freshness"] > 0.9
    assert result["website_validation"] > 0.9
    assert result["evidence_coverage"] == pytest.approx(0.8333, abs=0.0001)
    assert result["overall_score"] > 0.9
    assert result["issues"] == []


@pytest.mark.asyncio
async def test_review_decision_updates_subject_and_writes_audit_trail():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    item = SimpleNamespace(
        id=10,
        company_id=7,
        subject_type="buying_signal",
        subject_id=99,
        status="pending",
        resolved_at=None,
    )
    signal = BuyingSignal(
        company_id=7,
        source_record_id=55,
        signal_type="supplier_search",
        evidence_excerpt="Public supplier request.",
        evidence_status="observed",
        review_status="pending",
        confidence=0.9,
    )
    signal.id = 99
    session = FakeSession(
        responses=[
            FakeResult(scalar=item),
            FakeResult(scalar=signal),
        ]
    )
    result = await resolve_review_item(
        session,
        review_item_id=10,
        reviewer="reviewer@example.test",
        decision="accepted",
        rationale="The source explicitly requests new suppliers.",
        before_value={"review_status": "pending"},
        after_value={"review_status": "accepted"},
        now=now,
    )
    assert result.status == "accepted"
    assert result.resolved_at == now
    assert signal.review_status == "accepted"
    assert any(
        getattr(record, "event_type", None) == "review_accepted"
        for record in session.added
    )



@pytest.mark.asyncio
async def test_accepting_field_conflict_records_selected_incoming_value():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    item = SimpleNamespace(
        id=11,
        company_id=7,
        subject_type="field_conflict",
        subject_id=12,
        status="pending",
        resolved_at=None,
    )
    conflict = SimpleNamespace(
        id=12,
        company_id=7,
        source_record_id=55,
        field_name="legal_name",
        status="pending",
        existing_value={"value": "Old Legal Name Ltd"},
        incoming_value={"value": "New Legal Name Ltd"},
        resolved_at=None,
        reviewed_by=None,
        resolved_value=None,
        notes=None,
    )
    company = SimpleNamespace(
        id=7,
        legal_name="Old Legal Name Ltd",
        normalized_name="old legal name ltd",
    )
    session = FakeSession(
        responses=[
            FakeResult(scalar=item),
            FakeResult(scalar=conflict),
            FakeResult(scalar=company),
        ]
    )
    await resolve_review_item(
        session,
        review_item_id=11,
        reviewer="reviewer@example.test",
        decision="accepted",
        rationale="The newer official source confirms the incoming name.",
        now=now,
    )
    assert item.status == "accepted"
    assert conflict.status == "accepted"
    assert conflict.resolved_value == {"value": "New Legal Name Ltd"}
    assert conflict.resolved_at == now
    assert company.legal_name == "New Legal Name Ltd"
    assert company.normalized_name != "old legal name ltd"
    assert any(
        getattr(record, "event_type", None) == "company_field_conflict_resolved"
        for record in session.added
    )



@pytest.mark.asyncio
async def test_audit_trail_retrieval_is_company_scoped_and_bounded():
    events = [
        SimpleNamespace(id=3, event_type="review_accepted"),
        SimpleNamespace(id=2, event_type="buying_signal_created"),
    ]
    session = FakeSession(responses=[FakeResult(scalars=events)])
    result = await get_company_audit_trail(session, company_id=7, limit=20)
    assert result == events
    with pytest.raises(ValueError, match="limit"):
        await get_company_audit_trail(session, company_id=7, limit=0)
