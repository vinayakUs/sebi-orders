"""Typed settings shared by the database and ingestion modules."""

from datetime import date
from typing import Literal, Self

from pydantic import Field, HttpUrl, SecretStr, field_validator, model_validator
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
    model_config = SettingsConfigDict(env_ignore_empty=True)

    s3_bucket: str = Field(min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9.-]*[a-z0-9]$")
    s3_region: str = Field(default="us-east-1", pattern=r"^[a-z0-9-]+$")
    s3_endpoint_url: HttpUrl | None = None
    s3_addressing_style: Literal["auto", "path", "virtual"] = "auto"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_session_token: SecretStr | None = None

    @field_validator("s3_endpoint_url")
    @classmethod
    def validate_endpoint(cls, url: HttpUrl | None) -> HttpUrl | None:
        if url is None:
            return None
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Provide an S3 endpoint without credentials, query or fragment")
        if url.scheme != "https" and url.host not in {"localhost", "127.0.0.1", "[::1]"}:
            raise ValueError("Use HTTPS for remote S3 endpoints")
        return url

    @model_validator(mode="after")
    def validate_credentials(self) -> Self:
        if bool(self.s3_access_key_id) != bool(self.s3_secret_access_key) or (
            self.s3_session_token and not self.s3_access_key_id
        ):
            raise ValueError("Set both S3 access keys or use the SDK credential chain")
        return self


class IngestionConfig(BaseConfig):
    start_date: date


class LoggingConfig(BaseConfig):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
