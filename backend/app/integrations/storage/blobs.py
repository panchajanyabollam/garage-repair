"""Blob storage for call recordings (BUILD_SPEC 5.3 `recording_s3_key`): S3 (localstack in dev)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.settings import Settings


class BlobNotFound(Exception):
    pass


class BlobStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> tuple[bytes, str]: ...

    async def presign(self, key: str, ttl_s: int) -> str: ...


class S3BlobStore:
    def __init__(
        self, bucket: str, region: str, endpoint_url: str | None = None, kms_key_id: str | None = None
    ):
        self._bucket, self._region, self._endpoint, self._kms = bucket, region, endpoint_url, kms_key_id
        self._client: Any = None

    def _s3(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("s3", region_name=self._region, endpoint_url=self._endpoint)
        return self._client

    def _put(self, key: str, data: bytes, content_type: str) -> None:
        self._s3()
        extra: dict[str, Any] = {}
        if self._kms:
            extra = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": self._kms}
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type, **extra)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(self._put, key, data, content_type)

    def _get(self, key: str) -> tuple[bytes, str]:
        try:
            obj = self._s3().get_object(Bucket=self._bucket, Key=key)
        except Exception as exc:  # botocore ClientError NoSuchKey
            raise BlobNotFound(key) from exc
        return obj["Body"].read(), obj.get("ContentType") or "application/octet-stream"

    async def get(self, key: str) -> tuple[bytes, str]:
        return await asyncio.to_thread(self._get, key)

    async def presign(self, key: str, ttl_s: int) -> str:
        return str(
            await asyncio.to_thread(
                self._s3().generate_presigned_url,
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=ttl_s,
            )
        )


def build_blob_store(settings: Settings) -> BlobStore:
    if settings.BLOB_BACKEND == "memory":
        from app.integrations.fakes.messaging import FakeBlobStore

        return FakeBlobStore()
    return S3BlobStore(
        settings.S3_BUCKET, settings.AWS_REGION, settings.AWS_ENDPOINT_URL, settings.KMS_KEY_ID
    )
