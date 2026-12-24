import json
import os
from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import boto3
import httpx
import pytest
from moto import mock_aws
from pypdf import PdfWriter
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from common.database import session_factory
from ingestion import ingestion_service
from ingestion.main import main

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database():
    uri = os.getenv("TEST_DATABASE_URL")
    if not uri:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    url = make_url(uri)
    if url.get_backend_name() != "postgresql":
        pytest.fail("TEST_DATABASE_URL must be a PostgreSQL URL")
    url = url.set(drivername="postgresql+psycopg")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    name = f"orders_test_{uuid4().hex}"
    with admin.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        test_db = create_engine(url.set(database=name))
        try:
            script = (ROOT / "sql/sebi_orders.sql").read_text()
            with test_db.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
                db.exec_driver_sql(script)
            yield test_db
        finally:
            test_db.dispose()
            connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
    admin.dispose()


@pytest.fixture
def engine(database):
    with database.begin() as db:
        db.execute(text("TRUNCATE sebi.order_resources, sebi.orders"))
        db.execute(text("UPDATE sebi.sync_state SET last_synced_date=NULL, last_success_at=NULL"))
    return database


@pytest.fixture
def sessions(engine):
    return session_factory(engine)


@pytest.fixture
def item():
    return json.loads((ROOT / "docs/example_orders.json").read_text())["items"][0]


@pytest.fixture
def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=120, height=120)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def archive(monkeypatch, tmp_path):
    """Run against a fresh in-memory S3 service with no live credentials or endpoints."""
    monkeypatch.chdir(tmp_path)
    for key in (
        "S3_ENDPOINT_URL",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "S3_SESSION_TOKEN",
        "AWS_ENDPOINT_URL",
        "AWS_ENDPOINT_URL_S3",
        "AWS_PROFILE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("S3_BUCKET", "test-sebi-orders")
    monkeypatch.setenv("S3_REGION", "us-east-1")
    monkeypatch.setenv("S3_ADDRESSING_STYLE", "auto")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    with mock_aws():
        s3 = boto3.resource("s3", region_name="us-east-1")
        bucket = s3.Bucket("test-sebi-orders")
        bucket.create()
        yield bucket
        s3.meta.client.close()


@pytest.fixture
def tick(engine, monkeypatch, archive, pdf):
    """Run the real entry point with mock scraper, PDF and S3 requests."""
    client = httpx.Client
    for key, value in {
        "DATABASE_URL": engine.url.render_as_string(hide_password=False),
        "SCRAPER_URL": "https://scraper.example.com",
        "SCRAPER_TOKEN": "sample-token",
        "START_DATE": "2026-11-01",
    }.items():
        monkeypatch.setenv(key, value)

    def invoke(result, files=None, today="2026-11-25"):
        def handler(request):
            if request.url.host == "scraper.example.com":
                invoke.requests.append(request)
                if isinstance(result, int):
                    return httpx.Response(result)
                return httpx.Response(200, json=result)
            invoke.downloads.append(request)
            content = (files or {}).get(str(request.url), pdf)
            if isinstance(content, int):
                return httpx.Response(content)
            return httpx.Response(200, content=content)

        def mock_client(**kwargs):
            return client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx, "Client", mock_client)
        monkeypatch.setattr(ingestion_service, "today_ist", lambda: date.fromisoformat(today))
        return main()

    invoke.requests = []
    invoke.downloads = []
    return invoke
