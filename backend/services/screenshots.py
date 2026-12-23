"""Screenshots attached to a message: used for that one reply, never stored.

Every image is decoded and re-encoded as PNG (at most 1568 px a side, the size Claude reads
without downscaling). That drops EXIF and other metadata (GPS, device), rejects anything that
is not really an image, and caps what the models are sent. The input guard and the agent see
it with the message.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from core.config import settings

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
    clean.save(out, "PNG", compress_level=1)  # level 6 costs ~200 ms more on a large image
    return Screenshot(out.getvalue(), clean.width, clean.height)
