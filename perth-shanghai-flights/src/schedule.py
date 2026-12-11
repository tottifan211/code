"""Perth timezone and first-Tuesday-of-month schedule gate."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

TUESDAY_WEEKDAY = 1  # Monday=0, Tuesday=1


def now_in_timezone(tz_name: str = "Australia/Perth", now_utc: datetime | None = None) -> datetime:
    tz = ZoneInfo(tz_name)
    if now_utc is None:
        return datetime.now(tz)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(tz)


def today_in_timezone(tz_name: str = "Australia/Perth", now_utc: datetime | None = None) -> date:
    return now_in_timezone(tz_name=tz_name, now_utc=now_utc).date()


def is_first_tuesday_of_month(
    target_date: date | None = None,
    tz_name: str = "Australia/Perth",
    now_utc: datetime | None = None,
) -> bool:
    """Return True iff the date (in Australia/Perth by default) is the 1st Tuesday of its month."""
    d = target_date if target_date is not None else today_in_timezone(tz_name=tz_name, now_utc=now_utc)
    return d.weekday() == TUESDAY_WEEKDAY and 1 <= d.day <= 7


def first_tuesday_of_month(year: int, month: int) -> date:
    """Compute the exact date of the first Tuesday in a given year and month."""
    first_day = date(year, month, 1)
    offset = (TUESDAY_WEEKDAY - first_day.weekday()) % 7
    return date(year, month, 1 + offset)
