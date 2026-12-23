"""Screenshots are re-encoded clean."""

import base64
import io

import pytest
from PIL import Image

from services import screenshots


def _image(fmt="JPEG", size=(3000, 1000), exif=True) -> str:
    image = Image.new("RGB", size, "white")
    out = io.BytesIO()
    if exif:
        metadata = Image.Exif()
        metadata[0x010F] = "PhoneMaker"  # camera make
        image.save(out, fmt, exif=metadata)
    else:
        image.save(out, fmt)
    return base64.b64encode(out.getvalue()).decode()


def test_screenshots_are_resized_and_stripped_of_metadata():
    shot = screenshots.decode(_image())

    assert (shot.width, shot.height) == (1568, 523)
    with Image.open(io.BytesIO(shot.png)) as clean:
        assert clean.format == "PNG" and not clean.getexif()
    assert shot.content_block()["source"]["media_type"] == "image/png"


@pytest.mark.parametrize(
    "encoded",
    [
        "not base64!",
        base64.b64encode(b"%PDF-1.7 not an image").decode(),
        _image(fmt="GIF", size=(10, 10), exif=False),
        _image(fmt="PNG", size=(10, 10), exif=False)[:-40],  # truncated
    ],
)
def test_anything_but_a_readable_image_is_rejected(encoded):
    with pytest.raises(screenshots.InvalidScreenshotError):
        screenshots.decode(encoded)
