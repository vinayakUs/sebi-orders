from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import select

from ingestion import download_service
from ingestion.download_service import DownloadService
from models import OrderResource
from storage.storage_service import StorageService


def test_storage_replays_and_conflicts(tmp_path, pdf):
    store = StorageService(tmp_path)
    key = store.generate_storage_key(uuid4())
    assert not store.exists(key)
    receipt = store.save(key, pdf)
    assert store.exists(key)
    assert store.get(key) == pdf
    assert receipt == store.save(key, pdf)
    assert receipt.sha256 == sha256(pdf).hexdigest()
    with pytest.raises(FileExistsError):
        store.save(key, b"different")
    assert store.get(key) == pdf
    with pytest.raises(ValueError):
        store.save("../outside", pdf)


@pytest.mark.parametrize("content", [b"<html>error</html>", b"", b"%PDF-broken"])
def test_invalid_content(content):
    from pypdf.errors import PdfReadError

    with pytest.raises((ValueError, PdfReadError)):
        DownloadService.validate_pdf(content)


@pytest.mark.postgres
def test_replay_skips_stored_file(tick, item, sessions, tmp_path, pdf):
    assert tick({"items": [item]}) == 0
    changed = dict(
        item, resources=[{"role": "main", "download_url": "https://www.sebi.gov.in/changed.pdf"}]
    )
    assert tick({"items": [changed, item]}) == 0
    assert len(tick.downloads) == 1
    assert "authorization" not in tick.downloads[0].headers
    with sessions() as session:
        saved = session.scalars(select(OrderResource)).one()
        assert saved.object_key == f"sebi/orders/{saved.order_id}/main.pdf"
        assert (tmp_path / saved.object_key).read_bytes() == pdf
        assert saved.download_url == item["resources"][0]["download_url"]
        assert saved.sha256 == sha256(pdf).hexdigest()
        assert saved.size_bytes == len(pdf)
        assert saved.media_type == "application/pdf"


@pytest.mark.postgres
def test_retry_and_continue_while_scraper_down(tick, item, sessions):
    second = dict(
        item,
        source_id="102",
        resources=[{"role": "main", "download_url": "https://www.sebi.gov.in/102.pdf"}],
    )
    first_url = item["resources"][0]["download_url"]
    assert tick({"items": [item, second]}, {first_url: 503}) == 1
    with sessions() as session:
        pending = session.scalars(
            select(OrderResource).where(OrderResource.downloaded_at.is_(None))
        ).one()
        assert pending.download_url == first_url
    assert tick(503) == 1
    assert len(tick.downloads) == 3
    assert str(tick.downloads[-1].url) == first_url
    with sessions() as session:
        assert all(r.downloaded_at for r in session.scalars(select(OrderResource)))
    assert tick({"items": []}) == 0
    assert len(tick.downloads) == 3


@pytest.mark.postgres
@pytest.mark.parametrize("failure", [302, 206, b"<html>forbidden</html>"])
def test_incomplete_downloads_stay_pending(failure, tick, item, sessions):
    assert tick({"items": [item]}, {item["resources"][0]["download_url"]: failure}) == 1
    with sessions() as session:
        saved = session.scalars(select(OrderResource)).one()
        assert saved.downloaded_at is None and saved.object_key is None
    assert tick({"items": []}) == 0


@pytest.mark.postgres
def test_recover_file_written_before_receipt(tick, item, sessions, monkeypatch):
    from repositories.order_resource_repository import OrderResourceRepository

    def crash(*args, **kwargs):
        raise RuntimeError("DB unavailable")

    with monkeypatch.context() as context:
        context.setattr(OrderResourceRepository, "mark_downloaded", crash)
        assert tick({"items": [item]}) == 1
    with sessions() as session:
        assert session.scalar(select(OrderResource.downloaded_at)) is None
    assert tick({"items": []}) == 0
    with sessions() as session:
        assert session.scalar(select(OrderResource.downloaded_at)) is not None


@pytest.mark.postgres
def test_untrusted_url_is_never_requested(tick, item):
    item["resources"][0]["download_url"] = "https://unknown.example.org/main.pdf"
    assert tick({"items": [item]}) == 1
    assert not tick.downloads


@pytest.mark.postgres
def test_size_limit(tick, item, monkeypatch):
    monkeypatch.setattr(download_service, "MAX_PDF_BYTES", 10)
    assert tick({"items": [item]}) == 1
