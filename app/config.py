from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PILLAR_", extra="ignore")

    app_name: str = "Pillar Distribution"
    database_url: str = "postgresql+psycopg://pillar:pillar@localhost:5000/pillar"
    secret_key: str = "change-me"
    session_max_age: int = 60*60*10
    https_only_cookies: bool = False
    timezone: str = "Asia/Jakarta"

    # Only list modules whose __init__.py defines MODULE. Add the rest as you build them:
    # "dashboard", "distribution", "issues", "releases", "lookups", "admin"
    enabled_modules: list[str] = []

    page_size: int = 50

@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.secret_key in ("", "change-me", "CHANGE_ME"):
        raise RuntimeError("PILLAR_SECRET_KEY is not set. Put a long random value in .env")
    return settings