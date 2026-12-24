import logging
from io import BytesIO

import httpx
from pypdf import PdfReader
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from common.logger import error_summary
from ingestion.schemas import parse_pdf_url
from repositories.order_resource_repository import OrderResourceRepository, PendingDownload
from storage.storage_service import StorageService

LOG = logging.getLogger(__name__)
MAX_PDF_BYTES = 50 * 1024 * 1024


class DownloadService:
    def __init__(
        self, sessions: sessionmaker[Session], files: httpx.Client, storage: StorageService
    ):
        self.sessions = sessions
        self.files = files
        self.storage = storage

    def download_pending_resources(self) -> int:
        with self.sessions() as session:
            pending = OrderResourceRepository(session).find_pending_downloads()
        failures = 0
        for resource in pending:
            try:
                self.download_resource(resource)
            except Exception as exc:
                if isinstance(exc, DBAPIError) and exc.connection_invalidated:
                    raise
                LOG.error(
                    "PDF still pending for order %s (%s)", resource.order_id, error_summary(exc)
                )
                failures += 1
        LOG.info("PDFs stored=%d failed=%d", len(pending) - failures, failures)
        return failures

    def download_resource(self, resource: PendingDownload) -> None:
        data = self.fetch_pdf(resource.download_url)
        self.validate_pdf(data)
        key = self.storage.generate_storage_key(resource.order_id)
        with self.sessions.begin() as session:
            resources = OrderResourceRepository(session)
            resources.lock_pending_download(resource)
            stored = self.storage.save(key, data)
            resources.mark_downloaded(
                resource,
                object_key=stored.object_key,
                sha256=stored.sha256,
                size_bytes=stored.size_bytes,
            )

    def fetch_pdf(self, url: str) -> bytes:
        link = parse_pdf_url(url)
        data = bytearray()
        with self.files.stream(
            "GET", link, follow_redirects=False, headers={"Accept-Encoding": "identity"}
        ) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("Expected a complete PDF")
            for block in response.iter_bytes(chunk_size=65536):
                if len(data) + len(block) > MAX_PDF_BYTES:
                    raise ValueError("PDF is too large")
                data.extend(block)
        return bytes(data)

    @staticmethod
    def validate_pdf(data: bytes) -> None:
        if not data.startswith(b"%PDF-") or not PdfReader(BytesIO(data)).pages:
            raise ValueError("Invalid or empty PDF")
