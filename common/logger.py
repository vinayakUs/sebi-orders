import logging

import httpx
from botocore.exceptions import ClientError
from pydantic import ValidationError

from common.config import LoggingConfig


def configure_logging(config: LoggingConfig) -> None:
    logging.basicConfig(
        level=config.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # SDK debug traces may contain signed headers or request bodies.
    for name in ("boto3", "botocore", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


def error_summary(exc: Exception) -> str:
    """Keep secrets, raw scraper payloads and SQL parameters out of cron logs."""
    if isinstance(exc, ClientError):
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", "unknown")
        return f"S3 HTTP {status}"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, ValidationError):
        first = exc.errors(include_input=False, include_context=False)[0]
        return f"{first['type']} at {'.'.join(map(str, first['loc'])) or 'response'}"
    return type(exc).__name__
