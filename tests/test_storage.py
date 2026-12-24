from hashlib import sha256
from uuid import uuid4

import pytest
from botocore.stub import Stubber
from pydantic import ValidationError
from sqlalchemy import select

from common.config import StorageConfig
from ingestion import main
from models import OrderResource
from storage.storage_service import StorageService, build_s3_client


def test_storage_replays_and_conflicts(archive, pdf):
    store = StorageService(archive.meta.client, archive.name)
    key = store.generate_storage_key(uuid4())
    assert not store.exists(key)
    receipt = store.save(key, pdf)
    assert store.exists(key)
    assert store.get(key) == pdf
    assert receipt == store.save(key, pdf)
    assert receipt.sha256 == sha256(pdf).hexdigest()
    assert receipt.size_bytes == len(pdf)
    with pytest.raises(FileExistsError):
        store.save(key, b"different")
    assert store.get(key) == pdf
    with pytest.raises(ValueError):
        store.save("../outside", pdf)


def test_replay_checks_bytes_even_if_length_and_metadata_match(archive, pdf):
    store = StorageService(archive.meta.client, archive.name)
    key = store.generate_storage_key(uuid4())
    other = b"!" + pdf[1:]
    archive.put_object(Key=key, Body=other, Metadata={"sha256": sha256(pdf).hexdigest()})
    with pytest.raises(FileExistsError, match="checksum"):
        store.save(key, pdf)
    assert store.get(key) == other


def test_matching_existing_file_without_metadata_is_accepted(archive, pdf):
    store = StorageService(archive.meta.client, archive.name)
    key = store.generate_storage_key(uuid4())
    archive.put_object(Key=key, Body=pdf)
    assert store.save(key, pdf).sha256 == sha256(pdf).hexdigest()
    assert archive.Object(key).metadata == {}


@pytest.mark.postgres
def test_failed_s3_put_stays_pending_and_recovers(
    tick, sessions, item, archive, monkeypatch, caplog
):
    client = build_s3_client(StorageConfig())
    with Stubber(client) as stub, monkeypatch.context() as context:
        stub.add_client_error("put_object", "AccessDenied", "private diagnostic", 403)
        context.setattr(main, "build_s3_client", lambda config: client)
        assert tick({"items": [item]}) == 1
        stub.assert_no_pending_responses()
    assert "S3 HTTP 403" in caplog.text and "private diagnostic" not in caplog.text
    assert not list(archive.objects.all())
    with sessions() as db:
        row = db.scalars(select(OrderResource)).one()
        assert row.downloaded_at is None and row.object_key is None and row.sha256 is None
    assert tick({"items": []}) == 0
    with sessions() as db:
        row = db.scalars(select(OrderResource)).one()
        assert row.downloaded_at and row.object_key
        assert [obj.key for obj in archive.objects.all()] == [row.object_key]


@pytest.mark.postgres
def test_bucket_conflict_leaves_receipt_pending(tick, sessions, item, archive):
    url = item["resources"][0]["download_url"]
    assert tick({"items": [item]}, {url: 503}) == 1
    with sessions() as db:
        key = StorageService.generate_storage_key(db.scalar(select(OrderResource.order_id)))
    archive.put_object(Key=key, Body=b"other bytes")
    assert tick({"items": []}) == 1
    assert archive.Object(key).get()["Body"].read() == b"other bytes"
    with sessions() as db:
        row = db.scalars(select(OrderResource)).one()
        assert row.downloaded_at is None and row.object_key is None


@pytest.mark.parametrize(
    "env",
    [
        {"S3_BUCKET": "bucket/prefix"},
        {"S3_BUCKET": ""},
        {"S3_ACCESS_KEY_ID": "test"},
        {"S3_SECRET_ACCESS_KEY": "test"},
        {"S3_SESSION_TOKEN": "test"},
        {"S3_ENDPOINT_URL": "http://remote.example.com"},
        {"S3_ENDPOINT_URL": "https://user:password@example.org"},
    ],
)
def test_invalid_settings_rejected(archive, monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        StorageConfig()


def test_custom_endpoint_settings(archive, tmp_path, monkeypatch):
    monkeypatch.delenv("S3_REGION")
    monkeypatch.delenv("S3_ADDRESSING_STYLE")
    (tmp_path / ".env").write_text(
        "S3_ENDPOINT_URL=http://127.0.0.1:9000\nS3_REGION=auto\nS3_ADDRESSING_STYLE=path\n"
        "S3_ACCESS_KEY_ID=test-id\nS3_SECRET_ACCESS_KEY=private-example\nS3_SESSION_TOKEN=\n"
    )
    settings = StorageConfig()
    assert "private-example" not in repr(settings)
    client = build_s3_client(settings)
    try:
        assert client.meta.endpoint_url.rstrip("/") == "http://127.0.0.1:9000"
        assert client.meta.region_name == "auto"
        assert client.meta.config.s3["addressing_style"] == "path"
    finally:
        client.close()
