"""MinIO / S3 storage helper.

Provides:
- ensure_buckets()  — creates 'datasets' and 'submissions' buckets if missing
- upload_file()     — uploads an in-memory file to a bucket
- get_presigned_url() — returns a time-limited download URL
"""

import io
import logging
from typing import Protocol, runtime_checkable

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from config import settings

logger = logging.getLogger(__name__)

BUCKETS = ("datasets", "submissions")


def _build_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=f"http://{settings.MINIO_ENDPOINT}",
        aws_access_key_id=settings.MINIO_ROOT_USER,
        aws_secret_access_key=settings.MINIO_ROOT_PASSWORD,
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )


# Module-level client — created once when the module is first imported.
# In tests this is replaced by a fake via `storage.s3 = FakeS3Client()`.
s3 = _build_s3_client()


async def ensure_buckets() -> None:
    """Create required buckets if they don't already exist."""
    for bucket in BUCKETS:
        try:
            s3.head_bucket(Bucket=bucket)
            logger.info("Bucket '%s' already exists", bucket)
        except ClientError:
            s3.create_bucket(Bucket=bucket)
            logger.info("Created bucket '%s'", bucket)


async def upload_file(bucket: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    """Upload bytes to *bucket/key*. Returns the full S3 key."""
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=io.BytesIO(data),
        ContentLength=len(data),
        ContentType=content_type,
    )
    logger.info("Uploaded %d bytes → s3://%s/%s", len(data), bucket, key)
    return key


def download_file(bucket: str, key: str) -> bytes:
    """Download a file from *bucket/key* and return its contents as bytes."""
    response = s3.get_object(Bucket=bucket, Key=key)
    data = response["Body"].read()
    logger.info("Downloaded %d bytes ← s3://%s/%s", len(data), bucket, key)
    return data


def get_presigned_url(bucket: str, key: str, expires_in: int = 3600) -> str:
    """Return a presigned GET URL valid for *expires_in* seconds (default 1 h)."""
    return s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=expires_in,
    )
