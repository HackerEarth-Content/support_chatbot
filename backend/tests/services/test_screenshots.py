"""Screenshots are re-encoded clean, kept only for customers, and deleted with the data."""

import base64
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from core.config import settings
from core.orm import Attachment, Channel, Conversation, Message, Persona
from services import screenshots
from services.erasure import erase_user
from services.retention import purge_expired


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


async def _kept(session_factory, user_hash, delete_after=None):
    shot = screenshots.decode(_image(size=(20, 20)))
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            persona=Persona.RECRUITER,
            channel=Channel.PLATFORM,
            tenant_id="acme",
            user_hash=user_hash,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
        message = Message(conversation_id=conversation.id, role="user", text_redacted="see this")
        session.add(message)
        await session.flush()
        await screenshots.keep(session, message.id, conversation.id, shot)
        await session.flush()
        row = (
            await session.scalars(select(Attachment).where(Attachment.message_id == message.id))
        ).one()
        if delete_after:
            row.delete_after = delete_after
    return Path(settings.SCREENSHOT_LOCAL_DIR) / row.storage_key


@pytest.fixture(autouse=True)
def _local_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SCREENSHOT_BUCKET", "")
    monkeypatch.setattr(settings, "SCREENSHOT_LOCAL_DIR", str(tmp_path))


async def test_erasure_deletes_the_users_screenshots_only(session_factory):
    erased = await _kept(session_factory, "3" * 64)
    kept = await _kept(session_factory, "4" * 64)
    assert erased.exists() and oct(erased.stat().st_mode & 0o777) == "0o600"

    deleted = await erase_user(session_factory, "3" * 64)

    assert deleted["screenshots"] == 1
    assert not erased.exists() and kept.exists()


async def test_purge_deletes_screenshots_past_their_date(session_factory):
    expired = await _kept(session_factory, "5" * 64, datetime.now(UTC) - timedelta(minutes=1))
    current = await _kept(session_factory, "6" * 64)

    purged = await purge_expired(session_factory)

    assert purged["screenshots"] >= 1
    assert not expired.exists() and current.exists()
