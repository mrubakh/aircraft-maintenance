"""What day and time it is for the airline.

Repair dates, "overdue" and "can't schedule in the past" are all calendar
days in the airline's own time zone, not UTC. Otherwise, after 7pm in New York
UTC is already tomorrow, and a crew couldn't schedule a repair for tonight.

Set AIRLINE_TZ to an IANA zone name (default America/New_York).
Timestamps are stored in UTC and shown in this zone (display_time).
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "America/New_York"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def airline_tz() -> ZoneInfo:
    name = os.environ.get("AIRLINE_TZ") or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            f"AIRLINE_TZ={name!r} is not a known time zone. Use an IANA name such as America/New_York."
        ) from None


def airline_today() -> date:
    return utc_now().astimezone(airline_tz()).date()


def display_time(value: str | datetime | None) -> str:
    """A stored UTC time as the airline sees it, e.g. "Dec 3 9:26 PM EST".

    Timestamps are stored in UTC; this is only for display. The zone
    abbreviation follows daylight saving (EST in winter, EDT in summer).
    """
    if not value:
        return ""
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        raise ValueError(f"time without a time zone: {value!r}")  # never guess
    local = dt.astimezone(airline_tz())
    hour = local.hour % 12 or 12
    return f"{local:%b} {local.day} {hour}:{local:%M} {local:%p} {local.tzname()}"
