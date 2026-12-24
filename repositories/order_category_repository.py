from sqlalchemy import select
from sqlalchemy.orm import Session

from models import OrderCategory


class OrderCategoryRepository:
    def __init__(self, session: Session):
        self.session = session

    def find_by_id(self, category_id: int) -> OrderCategory | None:
        return self.session.get(OrderCategory, category_id)

    def find_by_code(self, code: str) -> OrderCategory | None:
        return self.session.scalar(select(OrderCategory).where(OrderCategory.code == code))

    def find_all(self) -> list[OrderCategory]:
        return list(self.session.scalars(select(OrderCategory).order_by(OrderCategory.code)))

    def get_category_mapping(self) -> dict[str, int]:
        return {category.code: category.id for category in self.find_all()}
