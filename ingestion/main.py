"""One ingestion run. crond is responsible for scheduling it."""

import logging

import httpx
from sqlalchemy import Engine

from common.config import (
    DatabaseConfig,
    IngestionConfig,
    LoggingConfig,
    ScraperConfig,
    StorageConfig,
)
from common.database import build_engine, ingestion_lock, session_factory
from common.logger import configure_logging, error_summary
from ingestion.download_service import DownloadService
from ingestion.ingestion_service import IngestionService
from ingestion.scraper_client import ScraperClient
from storage.storage_service import StorageService

LOG = logging.getLogger(__name__)


def run(engine: Engine, ingestion: IngestionService, downloads: DownloadService) -> int:
    with ingestion_lock(engine) as acquired:
        if not acquired:
            LOG.info("Skipped because another ingestion is running")
            return 0
        sync_failed = False
        try:
            ingestion.sync_orders()
        except Exception as exc:
            LOG.error("Could not sync order listings (%s)", error_summary(exc))
            sync_failed = True
        # A failed scrape should never suppress retries of known PDF links.
        failed_files = downloads.download_pending_resources()
        return int(sync_failed or failed_files > 0)


def main() -> int:
    try:
        configure_logging(LoggingConfig())
        scraper = ScraperConfig()
        storage = StorageService(StorageConfig().storage_root)
        settings = IngestionConfig()
        engine = build_engine(DatabaseConfig())
        sessions = session_factory(engine)
        try:
            token = scraper.scraper_token.get_secret_value().strip()
            with (
                httpx.Client(
                    base_url=str(scraper.scraper_url),
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=scraper.scraper_timeout,
                    follow_redirects=False,
                    trust_env=False,
                ) as api,
                httpx.Client(timeout=60, follow_redirects=False, trust_env=False) as files,
            ):
                ingestion = IngestionService(sessions, ScraperClient(api), settings.start_date)
                downloads = DownloadService(sessions, files, storage)
                return run(engine, ingestion, downloads)
        finally:
            engine.dispose()
    except Exception as exc:
        LOG.error("Ingestion stopped (%s)", error_summary(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
