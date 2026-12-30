"""Private master storage and public R2 derivative uploads."""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from yogi_worker.config import get_settings


@cache
def _client() -> Any:
    settings = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=f"https://{settings.cloudflare_account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=settings.r2_access_key_id,
        aws_secret_access_key=settings.r2_secret_access_key,
        region_name="auto",
        config=BotoConfig(retries={"max_attempts": 4, "mode": "standard"}),
    )


class R2Storage:
    """Small wrapper around the two R2 buckets used by the archive."""

    def __init__(self, client: Any, *, private_bucket: str, public_bucket: str) -> None:
        self._client = client
        self._private_bucket = private_bucket
        self._public_bucket = public_bucket

    def download_private(self, key: str, destination: Path) -> None:
        self._client.download_file(self._private_bucket, key, str(destination))

    def put_public(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._public_bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl="public, max-age=31536000, immutable",
        )


@cache
def get_storage() -> R2Storage:
    settings = get_settings()
    return R2Storage(
        _client(),
        private_bucket=settings.r2_private_bucket,
        public_bucket=settings.r2_public_bucket,
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
