"""Screenshots attached to a message.

Every image is decoded and re-encoded as PNG (at most 1568 px a side, the size Claude reads
without downscaling). That drops EXIF and other metadata (GPS, device), rejects anything that
is not really an image, and caps what the models are sent. The input guard and the agent see
it with the message.

Candidates: used for that one reply, never stored. Customers: kept for 30 days in S3 with KMS
encryption (SCREENSHOT_BUCKET), or under SCREENSHOT_LOCAL_DIR in development. The bucket also
needs a 30-day expiry lifecycle rule as a backstop; the daily purge and erasure delete objects
themselves.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import io
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import structlog
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.orm import Attachment

logger = structlog.get_logger(__name__)

MAX_SIDE = 1568
_MAX_PIXELS = 40_000_000  # decoded size; a larger "screenshot" is a decompression bomb
_FORMATS = {"PNG", "JPEG", "WEBP"}


class InvalidScreenshotError(ValueError):
    pass


@dataclass(frozen=True)
class Screenshot:
    png: bytes
    width: int
    height: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png).hexdigest()

    def content_block(self) -> dict:
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": base64.b64encode(self.png).decode(),
            },
        }


def decode(encoded: str) -> Screenshot:
    """Base64 from the request -> re-encoded PNG. Raises InvalidScreenshotError."""
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise InvalidScreenshotError("screenshot is not valid base64") from error
    if len(data) > settings.SCREENSHOT_MAX_BYTES:
        raise InvalidScreenshotError("screenshot is too large")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in _FORMATS:
                raise InvalidScreenshotError("screenshot must be PNG, JPEG or WebP")
            if image.width * image.height > _MAX_PIXELS:
                raise InvalidScreenshotError("screenshot is too large")
            image.load()  # decodes fully: a truncated or corrupt file fails here
            clean = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise InvalidScreenshotError("screenshot could not be read") from error
    clean.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    clean.save(out, "PNG")
    return Screenshot(out.getvalue(), clean.width, clean.height)


async def keep(session: AsyncSession, message_id: int, conversation_id, shot: Screenshot) -> None:
    """Stores a customer's screenshot with its message. A storage failure is logged, not
    raised: the reply still goes ahead, without the screenshot kept."""
    key = f"screenshots/{conversation_id}/{message_id}-{shot.sha256[:16]}.png"
    try:
        await asyncio.to_thread(_put, key, shot.png)
    except Exception:
        logger.warning("screenshot_not_stored", exc_info=True)
        return
    session.add(
        Attachment(
            message_id=message_id,
            sha256=shot.sha256,
            mime_type="image/png",
            size_bytes=len(shot.png),
            width=shot.width,
            height=shot.height,
            storage_key=key,
            delete_after=datetime.now(UTC) + timedelta(days=settings.SCREENSHOT_RETENTION_DAYS),
        )
    )


async def delete_objects(keys: list[str]) -> None:
    if keys:
        await asyncio.to_thread(_delete, keys)


@functools.cache
def _s3():
    import boto3  # only when a bucket is configured

    return boto3.client("s3")


def _put(key: str, data: bytes) -> None:
    if settings.SCREENSHOT_BUCKET:
        extra = (
            {"SSEKMSKeyId": settings.SCREENSHOT_KMS_KEY_ID}
            if settings.SCREENSHOT_KMS_KEY_ID
            else {}
        )
        _s3().put_object(
            Bucket=settings.SCREENSHOT_BUCKET,
            Key=key,
            Body=data,
            ContentType="image/png",
            ServerSideEncryption="aws:kms",
            **extra,
        )
        return
    path = Path(settings.SCREENSHOT_LOCAL_DIR) / key
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(data)


def _delete(keys: list[str]) -> None:
    if settings.SCREENSHOT_BUCKET:
        for start in range(0, len(keys), 1000):  # the API's batch limit
            _s3().delete_objects(
                Bucket=settings.SCREENSHOT_BUCKET,
                Delete={"Objects": [{"Key": k} for k in keys[start : start + 1000]]},
            )
        return
    for key in keys:
        (Path(settings.SCREENSHOT_LOCAL_DIR) / key).unlink(missing_ok=True)
