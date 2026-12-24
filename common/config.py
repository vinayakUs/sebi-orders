"""Typed settings shared by the database and ingestion modules."""

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BaseConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )


class DatabaseConfig(BaseConfig):
    database_url: SecretStr


class ScraperConfig(BaseConfig):
    scraper_url: HttpUrl
    scraper_token: SecretStr
    scraper_timeout: float = Field(default=60, gt=0)

    @field_validator("scraper_url")
    @classmethod
    def validate_base_url(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or url.username or url.password or url.query or url.fragment:
            raise ValueError(
                "Provide an HTTPS scraper base URL without credentials, query or fragment"
            )
        return url

    @field_validator("scraper_token")
    @classmethod
    def require_token(cls, token: SecretStr) -> SecretStr:
        if not token.get_secret_value().strip():
            raise ValueError("Set SCRAPER_TOKEN")
        return token


class StorageConfig(BaseConfig):
    storage_root: Path

    @field_validator("storage_root")
    @classmethod
    def absolute_path(cls, path: Path) -> Path:
        if not path.is_absolute():
            raise ValueError("STORAGE_ROOT must be absolute")
        return path


class IngestionConfig(BaseConfig):
    start_date: date


class LoggingConfig(BaseConfig):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
