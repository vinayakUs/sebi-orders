import json
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from openapi_spec_validator import validate
from pydantic import ValidationError
from sqlalchemy import func, select, text

from ingestion import ingestion_service
from ingestion.schemas import ScraperResponse
from models import Order, SyncState

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_openapi_and_examples():
    spec = yaml.safe_load((DOCS / "scraper.openapi.yaml").read_text())
    validate(spec)
    method = spec["paths"]["/v1/orders"]["get"]
    assert [p["name"] for p in method["parameters"]] == ["from_date", "to_date"]
    examples = method["responses"]["200"]["content"]["application/json"]["examples"]
    for value in examples.values():
        ScraperResponse.model_validate(value["value"])
    assert examples["mainOnly"]["value"] == json.loads((DOCS / "example_orders.json").read_text())


def test_ist_day_boundary():
    instant = datetime(2026, 11, 25, 18, 31, tzinfo=timezone.utc)
    with patch.object(ingestion_service, "datetime") as clock:
        clock.now.side_effect = lambda tz: instant.astimezone(tz)
        assert ingestion_service.today_ist() == date(2026, 11, 26)


@pytest.mark.parametrize(
    "field,value",
    [
        ("listing_date", "20261125"),
        ("title", " "),
        ("resources", None),
        ("source_url", "http://example.org"),
        ("observed_at", "2026-11-25T08:00:00"),
    ],
)
def test_invalid_fields(item, field, value):
    with pytest.raises(ValidationError):
        ScraperResponse.model_validate({"items": [{**item, field: value}]})


@pytest.mark.postgres
def test_dates_recovery_and_empty_result(tick, sessions):
    assert tick({"items": []}) == 0
    assert tick({"items": []}) == 0
    assert tick(503, today="2026-11-26") == 1
    assert tick({"items": []}, today="2026-11-30") == 0
    assert [dict(r.url.params) for r in tick.requests] == [
        {"from_date": "2026-11-01", "to_date": "2026-11-25"},
        {"from_date": "2026-11-25", "to_date": "2026-11-25"},
        {"from_date": "2026-11-25", "to_date": "2026-11-26"},
        {"from_date": "2026-11-25", "to_date": "2026-11-30"},
    ]
    assert all(
        r.url.path == "/v1/orders" and r.headers["authorization"] == "Bearer sample-token"
        for r in tick.requests
    )
    with sessions() as session:
        state = session.get(SyncState, "sebi_orders")
        assert state.last_synced_date == date(2026, 11, 30)
        assert state.last_success_at


@pytest.mark.postgres
def test_invalid_responses_do_not_move_date(tick, item, sessions):
    assert tick({"items": [item]}) == 0
    for result in [
        {},
        {"items": [], "partial": True},
        206,
        302,
        {"items": [dict(item, listing_date="2026-11-24")]},
        {"items": [dict(item, resources=item["resources"] * 2)]},
        {"items": [dict(item, category_code="UNKNOWN")]},
    ]:
        assert tick(result, today="2026-11-26") == 1
    with sessions() as session:
        assert session.scalar(select(SyncState.last_synced_date)) == date(2026, 11, 25)


@pytest.mark.postgres
def test_transaction_across_batches(tick, item, sessions, monkeypatch):
    monkeypatch.setattr(ingestion_service, "BATCH_SIZE", 2)
    batch = [dict(item, source_id=str(i), resources=[]) for i in range(5)]
    assert tick({"items": [*batch, dict(item, category_code="UNKNOWN")]}) == 1
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Order)) == 0
        assert session.scalar(select(SyncState.last_synced_date)) is None
    assert tick({"items": batch}) == 0
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Order)) == 5


@pytest.mark.postgres
def test_database_failure_rolls_back_range(tick, item, engine):
    with engine.begin() as conn:
        conn.execute(
            text("ALTER TABLE sebi.orders ADD CONSTRAINT test_failure CHECK (source_id <> 'bad')")
        )
    try:
        assert tick({"items": [item, dict(item, source_id="bad")]}) == 1
        assert not tick.downloads
        with engine.connect() as conn:
            assert conn.scalar(select(func.count()).select_from(Order)) == 0
            assert conn.scalar(select(SyncState.last_synced_date)) is None
    finally:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE sebi.orders DROP CONSTRAINT test_failure"))


@pytest.mark.postgres
def test_ignore_non_main_then_late_link(tick, item, sessions):
    correction = {"role": "corrigendum", "download_url": "https://www.sebi.gov.in/correction.pdf"}
    earlier = dict(item, resources=[correction])
    earlier.pop("order_number")
    assert tick({"items": [earlier]}) == 0
    assert len(tick.downloads) == 0
    with sessions() as session:
        assert session.scalar(text("SELECT file_status FROM sebi.order_progress")) == "no_resources"
    changed = dict(item, title="New title", resources=[correction, *item["resources"]])
    assert tick({"items": [changed, item]}, today="2026-11-26") == 0
    assert tick({"items": []}, today="2026-11-26") == 0
    assert [str(r.url) for r in tick.downloads] == [item["resources"][0]["download_url"]]
    with sessions() as session:
        saved = session.scalars(select(Order)).one()
        assert saved.title == item["title"] and saved.order_number is None
        assert saved.resource.downloaded_at
