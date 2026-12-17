"""Server settings, read from environment variables or .env (names are case-insensitive)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    blp_host: str = "localhost"
    blp_port: int = 8194
    blp_timeout_ms: int = 32_000  # longest wait for the next Bloomberg event; 0 waits forever
    record_dir: Path | None = None  # set to save every Bloomberg request and answer as JSON
    gie_key: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
