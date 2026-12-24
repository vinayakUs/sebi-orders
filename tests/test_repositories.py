import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from common.database import ingestion_lock
from models import Base, Order, OrderResource
from repositories.order_category_repository import OrderCategoryRepository
from repositories.order_repository import OrderRepository
from repositories.order_resource_repository import OrderResourceRepository

pytestmark = pytest.mark.postgres


def test_manual_ddl_matches_models(engine):
    inspector = inspect(engine)
    assert set(inspector.get_table_names(schema="sebi")) == {
        t.name for t in Base.metadata.tables.values()
    }
    for table in Base.metadata.sorted_tables:
        columns = inspector.get_columns(table.name, schema="sebi")
        assert [(x["name"], x["nullable"]) for x in columns] == [
            (x.name, x.nullable) for x in table.columns
        ]
        assert {
            x["name"]
            for x in inspector.get_indexes(table.name, schema="sebi")
            if not x.get("duplicates_constraint")
        } == {i.name for i in table.indexes}
    assert inspector.get_view_names(schema="sebi") == ["order_progress"]


def test_lookup_and_relationships(tick, item, sessions):
    assert tick({"items": [item]}) == 0
    with sessions() as session:
        categories = OrderCategoryRepository(session)
        assert len(categories.get_category_mapping()) == 11
        category = categories.find_by_code("AO")
        assert categories.find_by_id(category.id) is category
        orders = OrderRepository(session)
        order = orders.find_by_source_id(item["source_id"])
        assert orders.find_by_id(order.id) is order
        assert category.orders == [order]
        assert order.category is category
        assert order.resource.order is order
        assert OrderResourceRepository(session).find_by_order_id(order.id) is order.resource
        assert session.scalar(text("SELECT file_status FROM sebi.order_progress")) == "ready"


def test_only_one_resource_and_one_receipt(tick, item, sessions):
    assert tick({"items": [item]}) == 0
    with sessions() as session:
        order_id = session.scalar(select(Order.id))
        resource_id = session.scalar(select(OrderResource.id))
    with pytest.raises(IntegrityError), sessions.begin() as session:
        session.add(
            OrderResource(
                order_id=order_id, role="main", download_url="https://www.sebi.gov.in/file.pdf"
            )
        )
    with pytest.raises(IntegrityError), sessions.begin() as session:
        session.get(OrderResource, resource_id).sha256 = None


def test_lock_released_after_error(engine, tick):
    with pytest.raises(RuntimeError), ingestion_lock(engine) as acquired:
        assert acquired
        assert tick({"items": []}) == 0
        assert tick.requests == []
        raise RuntimeError("simulated failure")
    assert tick({"items": []}) == 0
    assert len(tick.requests) == 1


@pytest.mark.parametrize("key", [None, "", "   ", "\t\n"])
def test_completed_receipt_requires_nonblank_key(tick, item, sessions, key):
    assert tick({"items": [item]}) == 0
    with pytest.raises(IntegrityError) as failure, sessions.begin() as session:
        session.scalars(select(OrderResource)).one().object_key = key
    assert failure.value.orig.sqlstate == "23514"


def test_pending_receipt_cannot_have_storage_key(tick, item, sessions):
    url = item["resources"][0]["download_url"]
    assert tick({"items": [item]}, files={url: 503}) == 1
    with pytest.raises(IntegrityError) as failure, sessions.begin() as session:
        session.scalars(select(OrderResource)).one().object_key = "premature.pdf"
    assert failure.value.orig.sqlstate == "23514"
