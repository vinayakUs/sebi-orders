from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base

if TYPE_CHECKING:
    from models.order import Order


class OrderResource(Base):
    __tablename__ = "order_resources"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    order_id: Mapped[UUID] = mapped_column(ForeignKey("sebi.orders.id"), unique=True)
    role: Mapped[str] = mapped_column(Text)
    download_url: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    sha256: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    media_type: Mapped[str | None] = mapped_column(Text)
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    order: Mapped[Order] = relationship(back_populates="resource")

    __table_args__ = (
        CheckConstraint("role = 'main'"),
        CheckConstraint("download_url ~ '^https://[^[:space:]]+$'"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'"),
        CheckConstraint("size_bytes > 0"),
        CheckConstraint("btrim(media_type) <> '' AND media_type !~* '^[[:space:]]*text/html'"),
        CheckConstraint("object_key ~ '[^[:space:]]'", name="order_resources_object_key_nonblank"),
        CheckConstraint(
            "num_nonnulls(object_key, sha256, size_bytes, media_type, downloaded_at) IN (0, 5)",
            name="order_resources_receipt_complete",
        ),
    )


Index(
    "pending_main_pdfs",
    OrderResource.created_at,
    OrderResource.id,
    postgresql_where=OrderResource.downloaded_at.is_(None),
)
