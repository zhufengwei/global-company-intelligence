from app.config import get_settings
from app.industry import normalize_company_name, tags_for_sic_codes
from app.sources.browser import BrowserSource


def test_power_sic_mapping():
    assert "power_distribution_supply_chain" in tags_for_sic_codes(["35130"])


def test_unknown_sic_is_not_guessed():
    assert tags_for_sic_codes(["99999"]) == []


def test_company_name_normalization():
    assert normalize_company_name("A&B Engineering Ltd.") == "a and b engineering ltd."


def test_browser_requires_allowlisted_https_domain(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_DOMAINS", "example.com")
    get_settings.cache_clear()
    try:
        source = BrowserSource()
        assert source._allowed("https://www.example.com/products")
        assert not source._allowed("http://example.com/products")
        assert not source._allowed("https://notexample.com/products")
    finally:
        get_settings.cache_clear()
