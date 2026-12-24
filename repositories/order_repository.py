from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models import Order


class OrderRepository:
    def __init__(self, session: Session):
        self.session = session

    def find_by_id(self, order_id: UUID) -> Order | None:
        return self.session.get(Order, order_id)

    def find_by_source_id(self, source_id: str) -> Order | None:
        return self.session.scalar(select(Order).where(Order.source_id == source_id))

    def find_by_source_ids(self, source_ids: list[str]) -> dict[str, UUID]:
        query = select(Order.source_id, Order.id).where(Order.source_id.in_(source_ids))
        return {key: oid for key, oid in self.session.execute(query)}

    def insert_if_absent(self, rows: list[dict]) -> None:
        if rows:
            statement = insert(Order).on_conflict_do_nothing(index_elements=[Order.source_id])
            self.session.execute(statement, rows)
