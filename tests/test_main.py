from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import main


def test_health_and_admin_shell_are_public_but_data_api_is_not(monkeypatch):
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key=""),
    )
    client = TestClient(main.app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    dashboard = client.get("/admin")
    assert dashboard.status_code == 200
    assert "Internal API key" in dashboard.text

    protected = client.get("/api/companies")
    assert protected.status_code == 503


def test_admin_api_rejects_missing_and_invalid_keys(monkeypatch):
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key="expected-secret"),
    )
    client = TestClient(main.app)
    assert client.get("/api/companies").status_code == 401
    assert client.get(
        "/api/companies",
        headers={"X-Admin-API-Key": "wrong-secret"},
    ).status_code == 401
    assert client.get("/internal/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401


def test_admin_api_key_allows_docs_shell_without_exposing_public_docs(monkeypatch):
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key="expected-secret"),
    )
    client = TestClient(main.app)
    response = client.get(
        "/internal/docs",
        headers={"X-Admin-API-Key": "expected-secret"},
    )
    assert response.status_code == 200
    assert "/openapi.json" in response.text


def test_csv_export_escapes_formula_injection():
    assert main._csv_safe("=1+1") == "'=1+1"
    assert main._csv_safe("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert main._csv_safe("Normal Company Ltd") == "Normal Company Ltd"



class FakeCountResult:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value


class FakeCountSession:
    def __init__(self):
        self.values = iter([125, 3, 8, 2])

    async def execute(self, statement):
        return FakeCountResult(next(self.values))


def test_valid_admin_key_can_read_internal_summary(monkeypatch):
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key="expected-secret"),
    )

    async def override_session():
        yield FakeCountSession()

    main.app.dependency_overrides[main.get_session] = override_session
    try:
        client = TestClient(main.app)
        response = client.get(
            "/api/admin/summary",
            headers={"X-Admin-API-Key": "expected-secret"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "companies": 125,
            "sources": 3,
            "pending_reviews": 8,
            "failed_jobs": 2,
        }
    finally:
        main.app.dependency_overrides.clear()



def test_authenticated_admin_can_enqueue_a_manual_job(monkeypatch):
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key="expected-secret"),
    )

    async def fake_enqueue(session, *, source_code, parameters, priority):
        return SimpleNamespace(
            id=77,
            source_id=5,
            job_type="scheduled_collection",
            status="queued",
            priority=priority,
            run_after="2026-12-21T12:00:00Z",
        )

    class FakeSession:
        async def commit(self):
            self.committed = True

    async def override_session():
        yield FakeSession()

    monkeypatch.setattr(main, "enqueue_manual_job", fake_enqueue)
    main.app.dependency_overrides[main.get_session] = override_session
    try:
        client = TestClient(main.app)
        response = client.post(
            "/api/admin/jobs",
            headers={"X-Admin-API-Key": "expected-secret"},
            json={
                "source_code": "gleif_lei_search",
                "parameters": {"name": "Example Holdings", "limit": 100},
                "priority": 20,
            },
        )
        assert response.status_code == 200
        assert response.json()["id"] == 77
        assert response.json()["status"] == "queued"
    finally:
        main.app.dependency_overrides.clear()
