"""Exercise connection loss during real ingestion with a disposable PostgreSQL database."""

from datetime import date

import pytest
from sqlalchemy import create_engine, event, select

from common.database import ingestion_lock
from ingestion import main
from ingestion.download_service import DownloadService
from ingestion.scraper_client import ScraperClient
from models import Order, OrderResource, SyncState
from repositories.sync_state_repository import SyncStateRepository

pytestmark = pytest.mark.postgres


@pytest.fixture
def run_connections(engine, monkeypatch):
    # Track only this run's driver connections. The fixture engine represents other runs.
    pool = create_engine(engine.url, pool_pre_ping=True)
    connections = []

    @event.listens_for(pool, "checkout")
    def remember(connection, record, proxy):
        connections.append(connection)

    monkeypatch.setattr(main, "build_engine", lambda config: pool)
    return connections


def test_lock_connection_is_idle_during_http(tick, item, run_connections, monkeypatch):
    observed = []

    def check_before(method):
        def checked(self, *args):
            observed.append((len(run_connections), run_connections[0].info.transaction_status.name))
            return method(self, *args)

        return checked

    monkeypatch.setattr(ScraperClient, "get_orders", check_before(ScraperClient.get_orders))
    monkeypatch.setattr(DownloadService, "fetch_pdf", check_before(DownloadService.fetch_pdf))
    assert tick({"items": [item]}) == 0
    assert observed == [(1, "IDLE"), (1, "IDLE")]
    assert len(run_connections) == 1


def test_disconnect_during_scrape_stops_stale_run(
    tick, item, engine, sessions, monkeypatch, run_connections
):
    # Leave a known PDF pending so a reconnect during the retry phase would be visible.
    url = item["resources"][0]["download_url"]
    assert tick({"items": [item]}, files={url: 503}) == 1
    run_connections.clear()
    newer_date = date(2026, 11, 26)
    fetch = ScraperClient.get_orders

    def disconnect(self, start, end):
        items = fetch(self, start, end)
        run_connections[0].close()
        with ingestion_lock(engine) as acquired:
            assert acquired
            with sessions.begin() as db:
                SyncStateRepository(db).update_sync_state(newer_date)
        return items

    monkeypatch.setattr(ScraperClient, "get_orders", disconnect)
    assert tick({"items": [dict(item, source_id="second", resources=[])]}) == 1
    with sessions() as db:
        assert db.scalar(select(SyncState.last_synced_date)) == newer_date
        assert db.scalars(select(Order.source_id)).all() == [item["source_id"]]
        assert db.scalar(select(OrderResource.downloaded_at)) is None
    assert len(tick.downloads) == 1
    assert len(run_connections) == 1


def test_disconnect_during_download_aborts_remaining_work(
    tick, item, sessions, monkeypatch, run_connections, tmp_path
):
    fetch = DownloadService.fetch_pdf

    def disconnect(self, url):
        data = fetch(self, url)
        run_connections[0].close()
        return data

    monkeypatch.setattr(DownloadService, "fetch_pdf", disconnect)
    assert tick({"items": [item, dict(item, source_id="second")]}) == 1
    assert len(tick.downloads) == 1
    assert len(run_connections) == 1
    assert not list(tmp_path.rglob("*.pdf"))
    with sessions() as db:
        assert db.scalars(select(OrderResource.downloaded_at)).all() == [None, None]


def test_checkpoint_rejects_older_dates_but_allows_same_day_replays(sessions):
    today = date(2026, 11, 26)
    with sessions.begin() as db:
        state = SyncStateRepository(db)
        state.update_sync_state(today)
        state.update_sync_state(today)
    with pytest.raises(RuntimeError, match="stale ingestion date"), sessions.begin() as db:
        SyncStateRepository(db).update_sync_state(date(2026, 11, 25))
    with sessions() as db:
        assert db.scalar(select(SyncState.last_synced_date)) == today
