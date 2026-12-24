from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, update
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

    def insert_if_absent(self, rows: list[dict]) -> None:
        if rows:
            stmt = insert(OrderResource).on_conflict_do_nothing(
                index_elements=[OrderResource.order_id]
            )
            self.session.execute(stmt, rows)

    def find_pending_downloads(self) -> list[PendingDownload]:
        stmt = (
            select(OrderResource.id, OrderResource.order_id, OrderResource.download_url)
            .where(OrderResource.downloaded_at.is_(None))
            .order_by(OrderResource.created_at, OrderResource.id)
        )
        return [PendingDownload(*row) for row in self.session.execute(stmt)]

    def mark_downloaded(
        self, resource_id: UUID, *, object_key: str, sha256: str, size_bytes: int
    ) -> None:
        stmt = (
            update(OrderResource)
            .where(OrderResource.id == resource_id, OrderResource.downloaded_at.is_(None))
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
