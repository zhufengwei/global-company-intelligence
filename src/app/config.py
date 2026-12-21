from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://gci:gci_dev_password@localhost:5433/gci"
    companies_house_api_key: str = ""
    admin_api_key: str = ""
    abn_lookup_guid: str = ""
    log_level: str = "INFO"
    http_timeout_seconds: float = 30
    http_user_agent: str = "GlobalCompanyIntelligence/0.1"
    browser_allowed_domains: str = ""
    browser_min_delay_seconds: float = 2

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_browser_domains(self) -> set[str]:
        return {
            domain.strip().lower()
            for domain in self.browser_allowed_domains.split(",")
            if domain.strip()
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
