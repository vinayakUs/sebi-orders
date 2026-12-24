from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base

if TYPE_CHECKING:
    from models.order_category import OrderCategory
    from models.order_resource import OrderResource


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    source_id: Mapped[str] = mapped_column(Text, unique=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("sebi.order_categories.id"))
    title: Mapped[str] = mapped_column(Text)
    listing_date: Mapped[date]
    order_number: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )

    category: Mapped[OrderCategory] = relationship(back_populates="orders")
    resource: Mapped[OrderResource | None] = relationship(back_populates="order")

    __table_args__ = (
        CheckConstraint("source_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$'"),
        CheckConstraint("btrim(title) <> ''"),
        CheckConstraint("source_url ~ '^https://[^[:space:]]+$'"),
    )


Index("orders_latest", Order.listing_date.desc(), Order.id.desc())
Index("orders_category_latest", Order.category_id, Order.listing_date.desc(), Order.id.desc())
Index("orders_number", Order.order_number, postgresql_where=Order.order_number.is_not(None))
