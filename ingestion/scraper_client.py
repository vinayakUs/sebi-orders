from datetime import date

import httpx

from ingestion.schemas import ScraperOrder, ScraperResponse


class ScraperClient:
    def __init__(self, client: httpx.Client):
        self.client = client

    def get_orders(self, from_date: date, to_date: date) -> list[ScraperOrder]:
        if from_date > to_date:
            raise ValueError("Start date is after end date")
        response = self.client.get(
            "v1/orders",
            params={"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
            follow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Expected a complete date range")
        orders = ScraperResponse.model_validate_json(response.content).items
        if any(not from_date <= order.listing_date <= to_date for order in orders):
            raise ValueError("Listing date outside requested range")
        return orders
