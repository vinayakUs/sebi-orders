from datetime import date

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from models import SyncState

FEED = "sebi_orders"


class SyncStateRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_last_synced_date(self) -> date | None:
        query = select(SyncState.last_synced_date).where(SyncState.feed == FEED)
        return self.session.execute(query).scalar_one()

    def update_sync_state(self, sync_date: date) -> None:
        statement = (
            update(SyncState)
            .where(
                SyncState.feed == FEED,
                or_(SyncState.last_synced_date.is_(None), SyncState.last_synced_date <= sync_date),
            )
            .values(last_synced_date=sync_date, last_success_at=func.now())
            .returning(SyncState.feed)
        )
        if self.session.execute(statement).scalar_one_or_none() is None:
            raise RuntimeError("Missing sync state or stale ingestion date")
