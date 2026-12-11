"""Blob storage for call recordings (BUILD_SPEC 5.3 `recording_s3_key`): S3 (localstack in dev)."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol


class BlobStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...


class S3BlobStore:
    def __init__(
        self, bucket: str, region: str, endpoint_url: str | None = None, kms_key_id: str | None = None
    ):
        self._bucket, self._region, self._endpoint, self._kms = bucket, region, endpoint_url, kms_key_id
        self._client: Any = None

    def _put(self, key: str, data: bytes, content_type: str) -> None:
        if self._client is None:
            import boto3

            self._client = boto3.client("s3", region_name=self._region, endpoint_url=self._endpoint)
        extra: dict[str, Any] = {}
        if self._kms:
            extra = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": self._kms}
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type, **extra)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(self._put, key, data, content_type)
