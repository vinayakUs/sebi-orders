"""Validate the scraper contract before touching any listing."""

import re
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

_HTTP_URL = TypeAdapter(AnyHttpUrl)


def check_https(value: str) -> str:
    # Preserve the exact URL that the scraper supplied.
    if not value.startswith("https://") or re.search(r"\s", value):
        raise ValueError("Expected a direct HTTPS URL")
    _HTTP_URL.validate_python(value)
    return value


Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")]
HttpsUrl = Annotated[str, Field(max_length=8192), AfterValidator(check_https)]
NonBlank = Annotated[str, Field(pattern=r"\S")]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ScraperResource(Payload):
    role: Literal["main", "annexure", "corrigendum", "other"]
    download_url: HttpsUrl
    resource_key: Key | None = None


class ScraperOrder(Payload):
    source_id: Key
    category_code: NonBlank
    title: NonBlank
    listing_date: date
    order_number: NonBlank | None = None
    source_url: HttpsUrl
    observed_at: AwareDatetime
    resources: list[ScraperResource]

    @field_validator("listing_date", mode="before")
    @classmethod
    def require_calendar_date(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Expected YYYY-MM-DD")
        return value

    @field_validator("observed_at", mode="before")
    @classmethod
    def require_utc(cls, value):
        if not isinstance(value, str) or not value.endswith("Z"):
            raise ValueError("Expected a UTC timestamp ending with Z")
        return value

    @model_validator(mode="after")
    def one_main_link(self) -> Self:
        if sum(link.role == "main" for link in self.resources) > 1:
            raise ValueError("More than one main PDF")
        return self

    @property
    def main_url(self) -> str | None:
        return next((link.download_url for link in self.resources if link.role == "main"), None)


class ScraperResponse(Payload):
    items: list[ScraperOrder]
