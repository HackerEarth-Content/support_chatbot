"""Operational limits that admins change from the ops console, without a deploy.

Each one defaults to its env value (core/config.py); an override in runtime_settings wins.
Every process re-reads overrides at most every _CACHE_SECONDS (the service mode's 10 s), so a
change reaches every replica within that time. Callers `await refresh(session)` where they have
a session, then read with `get(name)`.

Model choice, effort, secrets and retention stay env-only: those need an eval run or a legal
decision, not a click.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.orm import RuntimeSetting

_CACHE_SECONDS = 10.0


@dataclass(frozen=True)
class Spec:
    label: str
    help: str
    unit: str  # "usd", "count", "share" (0 to 1) or "times"
    minimum: float
    maximum: float
    integer: bool = False


EDITABLE: dict[str, Spec] = {
    "DAILY_SPEND_CAP_USD": Spec(
        "Daily spend cap",
        "Past this model spend in a UTC day, replies switch to help-centre links until midnight. "
        "0 means no cap.",
        "usd",
        0,
        100_000,
    ),
    "DAILY_SPEND_ALERT_USD": Spec(
        "Daily spend alert",
        "Sends one alert a day once model spend passes this. 0 turns the alert off.",
        "usd",
        0,
        100_000,
    ),
    "SPEND_SPIKE_MULTIPLIER": Spec(
        "Spend spike factor",
        "Alert when the last hour costs this many times the 7-day hourly average.",
        "times",
        1.1,
        50,
    ),
    "SPEND_SPIKE_MIN_USD": Spec(
        "Spend spike floor",
        "Ignore spikes below this hourly spend.",
        "usd",
        0,
        10_000,
    ),
    "ISSUE_MIN_USERS": Spec(
        "Issue size",
        "Open an issue and alert when this many users hit the same problem, or ask about the same "
        "topic, within 24 hours.",
        "count",
        2,
        10_000,
        integer=True,
    ),
    "ISSUE_SPIKE_MULTIPLIER": Spec(
        "Issue spike factor",
        "Only when that is also this many times the previous week's daily average.",
        "times",
        1,
        50,
    ),
    "GROUNDING_SAMPLE_RATE": Spec(
        "Grounding check sample",
        "Share of low-risk cited answers re-checked against their articles. Higher costs more.",
        "share",
        0,
        1,
    ),
    "MAX_USER_TURNS_PER_CONVERSATION": Spec(
        "Messages per conversation",
        "After this many messages a conversation ends and the user starts a new one.",
        "count",
        1,
        200,
        integer=True,
    ),
    "MAX_IMAGES_PER_CONVERSATION": Spec(
        "Images per chat",
        "After this many screenshots a candidate can only type in that chat.",
        "count",
        1,
        50,
        integer=True,
    ),
    "MAX_RUNNING_TURNS_PER_USER": Spec(
        "Replies at once per user",
        "Replies one user may have in progress at the same time.",
        "count",
        1,
        10,
        integer=True,
    ),
}

# On/off switches on the Controls page: name -> (label, what switching it off does). On by default.
SWITCHES: dict[str, tuple[str, str]] = {
    "SCREENSHOTS_ENABLED": (
        "Screenshots",
        "Candidates can't attach a screenshot; they are asked to describe the problem.",
    ),
    "HANDOFF_ENABLED": (
        "Handoff to support",
        "The chat stops offering to send a ticket and points to HackerEarth support instead.",
    ),
    "DAILY_EVENT_SYNC_ENABLED": (
        "Daily event sync",
        "Events listed on hackerearth.com are no longer added each day. "
        "Tracked ones still refresh.",
    ),
}

_overrides: dict[str, float | int] = {}
_loaded_at: float | None = None


class InvalidSettingError(ValueError):
    pass


def get(name: str) -> Any:
    """The value in force: the override this process last read, else the env default."""
    return _overrides.get(name, getattr(settings, name))


def enabled(name: str) -> bool:
    return bool(_overrides.get(name, 1))


async def list_switches(session: AsyncSession) -> list[dict[str, Any]]:
    rows = {row.key: row for row in (await session.scalars(select(RuntimeSetting))).all()}
    return [
        {
            "name": name,
            "label": label,
            "help": help_text,
            "enabled": bool(rows[name].value) if name in rows else True,
            "updated_by": rows[name].updated_by if name in rows else None,
        }
        for name, (label, help_text) in SWITCHES.items()
    ]


async def set_switch(session: AsyncSession, name: str, on: bool, actor: str) -> None:
    """KeyError: no such switch."""
    if name not in SWITCHES:
        raise KeyError(name)
    values = {"value": int(on), "updated_by": actor}
    await session.execute(
        insert(RuntimeSetting)
        .values(key=name, **values)
        .on_conflict_do_update(
            index_elements=[RuntimeSetting.key], set_={**values, "updated_at": func.now()}
        )
    )


def forget() -> None:
    """After an admin change, so this process reads it at once."""
    global _loaded_at
    _loaded_at = None


async def refresh(session: AsyncSession) -> None:
    global _overrides, _loaded_at
    now = time.monotonic()
    if _loaded_at is not None and now - _loaded_at <= _CACHE_SECONDS:
        return
    rows = (await session.scalars(select(RuntimeSetting))).all()
    _overrides = {r.key: r.value for r in rows if r.key in EDITABLE or r.key in SWITCHES}
    _loaded_at = now


def check(name: str, value: float) -> float | int:
    spec = EDITABLE.get(name)
    if spec is None:
        raise KeyError(name)
    if spec.integer and value != int(value):
        raise InvalidSettingError("must be a whole number")
    if not spec.minimum <= value <= spec.maximum:
        raise InvalidSettingError(f"must be between {spec.minimum:g} and {spec.maximum:g}")
    return int(value) if spec.integer else float(value)


async def list_settings(session: AsyncSession) -> list[dict[str, Any]]:
    rows = {row.key: row for row in (await session.scalars(select(RuntimeSetting))).all()}
    result = []
    for name, spec in EDITABLE.items():
        row = rows.get(name)
        result.append(
            {
                "name": name,
                "label": spec.label,
                "help": spec.help,
                "unit": spec.unit,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "integer": spec.integer,
                "default": getattr(settings, name),
                "value": row.value if row else getattr(settings, name),
                "overridden": row is not None,
                "updated_by": row.updated_by if row else None,
                "updated_at": row.updated_at.isoformat() if row else None,
            }
        )
    return result


async def set_value(session: AsyncSession, name: str, value: float, actor: str) -> Any:
    """Validates and stores an override; returns the value it replaced. KeyError: not editable."""
    value = check(name, value)
    previous = await session.scalar(select(RuntimeSetting.value).where(RuntimeSetting.key == name))
    statement = insert(RuntimeSetting).values(key=name, value=value, updated_by=actor)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[RuntimeSetting.key],
            set_={"value": value, "updated_by": actor, "updated_at": func.now()},
        )
    )
    return getattr(settings, name) if previous is None else previous


async def reset(session: AsyncSession, name: str) -> bool:
    """Back to the env default. False if there was no override."""
    if name not in EDITABLE:
        raise KeyError(name)
    result = await session.execute(delete(RuntimeSetting).where(RuntimeSetting.key == name))
    return result.rowcount > 0
