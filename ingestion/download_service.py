import logging
from io import BytesIO

import httpx
from pypdf import PdfReader
from sqlalchemy.orm import Session, sessionmaker

from common.logger import error_summary
from repositories.order_resource_repository import OrderResourceRepository, PendingDownload
from storage.storage_service import StorageService

LOG = logging.getLogger(__name__)
MAX_PDF_BYTES = 50 * 1024 * 1024
SEBI_HOSTS = {"www.sebi.gov.in", "sebi.gov.in"}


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
        stored = self.storage.save(key, data)
        with self.sessions.begin() as session:
            OrderResourceRepository(session).mark_downloaded(
                resource.id,
                object_key=stored.object_key,
                sha256=stored.sha256,
                size_bytes=stored.size_bytes,
            )

    def fetch_pdf(self, url: str) -> bytes:
        link = httpx.URL(url)
        if (
            link.scheme != "https"
            or link.host not in SEBI_HOSTS
            or link.port not in (None, 443)
            or link.userinfo
        ):
            raise ValueError("Expected a direct SEBI HTTPS URL")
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
