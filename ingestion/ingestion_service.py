import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session, sessionmaker

from ingestion.schemas import ScraperOrder
from ingestion.scraper_client import ScraperClient
from repositories.order_category_repository import OrderCategoryRepository
from repositories.order_repository import OrderRepository
from repositories.order_resource_repository import OrderResourceRepository
from repositories.sync_state_repository import SyncStateRepository

LOG = logging.getLogger(__name__)
BATCH_SIZE = 500


def today_ist() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


class IngestionService:
    def __init__(self, sessions: sessionmaker[Session], scraper: ScraperClient, start_date: date):
        self.sessions = sessions
        self.scraper = scraper
        self.start_date = start_date

    def get_sync_date_range(self) -> tuple[date, date]:
        with self.sessions() as session:
            last = SyncStateRepository(session).get_last_synced_date()
        # Re-read the last day to catch orders published after the previous run.
        return last or self.start_date, today_ist()

    def sync_orders(self) -> None:
        start, end = self.get_sync_date_range()
        LOG.info("Fetching orders from %s through %s", start, end)
        items = self.scraper.get_orders(start, end)
        with self.sessions.begin() as session:
            self.process_orders(session, items)
            SyncStateRepository(session).update_sync_state(end)
        LOG.info("Processed %d listings through %s", len(items), end)

    @staticmethod
    def process_orders(session: Session, items: list[ScraperOrder]) -> None:
        categories = OrderCategoryRepository(session).get_category_mapping()
        orders = OrderRepository(session)
        resources = OrderResourceRepository(session)
        # Batching keeps SQL parameters bounded. The full range commits together.
        for offset in range(0, len(items), BATCH_SIZE):
            batch = items[offset : offset + BATCH_SIZE]
            rows = []
            links = {}
            for item in batch:
                if item.category_code not in categories:
                    LOG.error("Unknown category for order %s", item.source_id)
                    raise ValueError("Unknown category")
                fields = item.model_dump(exclude={"category_code", "resources"})
                rows.append(dict(fields, category_id=categories[item.category_code]))
                if url := item.main_url:
                    links.setdefault(item.source_id, url)

            orders.insert_if_absent(rows)
            # Include existing listings. A later scrape may supply a missing main link.
            if links:
                ids = orders.find_by_source_ids(list(links))
                resources.insert_if_absent(
                    [
                        {"order_id": ids[key], "role": "main", "download_url": url}
                        for key, url in links.items()
                    ]
                )
