from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models import OrderResource


@dataclass(frozen=True)
class PendingDownload:
    id: UUID
    order_id: UUID
    download_url: str


class OrderResourceRepository:
    def __init__(self, session: Session):
        self.session = session

    def find_by_order_id(self, order_id: UUID) -> OrderResource | None:
        return self.session.scalar(select(OrderResource).where(OrderResource.order_id == order_id))

    def upsert_pending_links(self, rows: list[dict]) -> None:
        if not rows:
            return
        stmt = insert(OrderResource)
        stmt = stmt.on_conflict_do_update(
            index_elements=[OrderResource.order_id],
            set_={"download_url": stmt.excluded.download_url},
            where=and_(
                OrderResource.downloaded_at.is_(None),
                OrderResource.download_url != stmt.excluded.download_url,
            ),
        )
        self.session.execute(stmt, rows)

    def find_pending_downloads(self) -> list[PendingDownload]:
        stmt = (
            select(OrderResource.id, OrderResource.order_id, OrderResource.download_url)
            .where(OrderResource.downloaded_at.is_(None))
            .order_by(OrderResource.created_at, OrderResource.id)
        )
        return [PendingDownload(*row) for row in self.session.execute(stmt)]

    @staticmethod
    def _matches_pending(resource: PendingDownload) -> ColumnElement[bool]:
        return and_(
            OrderResource.id == resource.id,
            OrderResource.download_url == resource.download_url,
            OrderResource.downloaded_at.is_(None),
        )

    def lock_pending_download(self, resource: PendingDownload) -> None:
        """Lock the exact URL fetched before publishing the PDF."""
        stmt = select(OrderResource.id).where(self._matches_pending(resource)).with_for_update()
        if self.session.scalar(stmt) is None:
            raise RuntimeError("Pending download changed during transfer")

    def mark_downloaded(
        self, resource: PendingDownload, *, object_key: str, sha256: str, size_bytes: int
    ) -> None:
        stmt = (
            update(OrderResource)
            .where(self._matches_pending(resource))
            .values(
                object_key=object_key,
                sha256=sha256,
                size_bytes=size_bytes,
                media_type="application/pdf",
                downloaded_at=func.now(),
            )
            .returning(OrderResource.id)
        )
        self.session.execute(stmt).scalar_one()
