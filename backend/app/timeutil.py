"""Clock injection and local-time expiry math.

Override expiries are computed here, server-side, in the household timezone.
A Clock is any zero-arg callable returning an aware UTC datetime; tests inject
a fake one to drive expiry without sleeping.
"""
from datetime import datetime, time, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_hhmm(value: str) -> time:
    hour, minute = value.strip().split(":")
    return time(int(hour), int(minute))


def next_local_occurrence(now_utc: datetime, tz: ZoneInfo, at: time) -> datetime:
    """Next moment (strictly after now) the local wall clock reads `at`, as UTC."""
    local_now = now_utc.astimezone(tz)
    candidate = local_now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def next_local_midnight(now_utc: datetime, tz: ZoneInfo) -> datetime:
    """The upcoming local midnight, as UTC."""
    local_now = now_utc.astimezone(tz)
    candidate = (local_now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return candidate.astimezone(timezone.utc)
