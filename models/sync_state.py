from datetime import date, datetime

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class SyncState(Base):
    __tablename__ = "sync_state"
    __table_args__ = (CheckConstraint("feed = 'sebi_orders'"),)

    feed: Mapped[str] = mapped_column(Text, primary_key=True)
    last_synced_date: Mapped[date | None]
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
