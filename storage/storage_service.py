import hashlib
from contextlib import closing
from dataclasses import dataclass
from uuid import UUID

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError

from common.config import StorageConfig


def build_s3_client(settings: StorageConfig) -> BaseClient:
    endpoint = settings.s3_endpoint_url
    credentials = {}
    if settings.s3_access_key_id and settings.s3_secret_access_key:
        credentials = {
            "aws_access_key_id": settings.s3_access_key_id.get_secret_value(),
            "aws_secret_access_key": settings.s3_secret_access_key.get_secret_value(),
        }
        if settings.s3_session_token:
            credentials["aws_session_token"] = settings.s3_session_token.get_secret_value()
    return boto3.client(
        "s3",
        region_name=settings.s3_region,
        endpoint_url=str(endpoint) if endpoint else None,
        config=Config(
            signature_version="s3v4",
            connect_timeout=5,
            read_timeout=30,
            retries={"mode": "standard", "total_max_attempts": 3},
            # Use a signed payload without requiring optional AWS checksum trailers.
            request_checksum_calculation="when_required",
            s3={"addressing_style": settings.s3_addressing_style, "payload_signing_enabled": True},
        ),
        **credentials,
    )


@dataclass(frozen=True)
class StoredFile:
    object_key: str
    sha256: str
    size_bytes: int


class StorageService:
    """Archive the main PDF once per order in a pre-existing S3 bucket."""

    def __init__(self, client: BaseClient, bucket: str):
        self.client = client
        self.bucket = bucket

    @staticmethod
    def generate_storage_key(order_id: UUID) -> str:
        return f"sebi/orders/{order_id}/main.pdf"

    def _object(self, key: str) -> dict[str, str]:
        if not key.startswith("sebi/orders/") or any(p in {"", ".", ".."} for p in key.split("/")):
            raise ValueError("Invalid storage key")
        return {"Bucket": self.bucket, "Key": key}

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(**self._object(key))
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return False
            raise
        return True

    def get(self, key: str) -> bytes:
        response = self.client.get_object(**self._object(key))
        with closing(response["Body"]) as body:
            return body.read()

    def save(self, key: str, content: bytes) -> StoredFile:
        digest = hashlib.sha256(content).hexdigest()
        try:
            self.client.put_object(
                **self._object(key),
                Body=content,
                ContentType="application/pdf",
                Metadata={"sha256": digest},
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            # A previous run may have uploaded the PDF before its DB transaction failed.
            self._verify_existing(key, digest, len(content))
        return StoredFile(key, digest, len(content))

    def _verify_existing(self, key: str, digest: str, size: int) -> None:
        response = self.client.get_object(**self._object(key))
        with closing(response["Body"]) as body:
            if response["ContentLength"] != size:
                raise FileExistsError("Stored PDF size differs")
            actual = hashlib.sha256()
            for chunk in body.iter_chunks(chunk_size=65536):
                actual.update(chunk)
            if actual.hexdigest() != digest:
                raise FileExistsError("Stored PDF checksum differs")
