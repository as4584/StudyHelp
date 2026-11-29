"""Session slots from a tutor's weekly availability, in UTC, with DST handled.

Availability is wall-clock time in the tutor's zone. Each local day is expanded on its own,
so a 9:00 rule is 14:00 UTC in New York winter and 13:00 UTC in summer. Local times that do not
exist (the hour skipped when clocks spring forward) are dropped; a repeated hour (fall back)
yields its first occurrence, and duplicate UTC instants are removed.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SESSION_MINUTES = 60
STEP_MINUTES = 30
# Students pick slots at least this far ahead, so the tutor has time to see the request.
LEAD = timedelta(hours=1)
MAX_AHEAD = timedelta(days=90)
WINDOW_DAYS = 14


def now() -> datetime:
    """The current instant; one seam so tests can pin the clock near a DST change."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Range:
    weekday: int  # 0 = Monday
    start_minute: int
    end_minute: int


def _local_instant(day: date, minute: int, zone: ZoneInfo) -> datetime | None:
    """The UTC instant for `minute` past local midnight on `day`, or None if it doesn't exist."""
    naive = datetime.combine(day, time()) + timedelta(minutes=minute)
    aware = naive.replace(tzinfo=zone)  # fold=0: the first of a repeated hour
    utc = aware.astimezone(UTC)
    if utc.astimezone(zone).replace(tzinfo=None) != naive:
        return None  # skipped by a spring-forward change
    return utc


def open_slots(
    zone_name: str,
    ranges: Iterable[Range],
    blocked: set[date],
    start_day: date,
    days: int,
    busy: Iterable[tuple[datetime, datetime]],
    earliest: datetime,
) -> list[datetime]:
    zone = ZoneInfo(zone_name)
    length = timedelta(minutes=SESSION_MINUTES)
    ranges = list(ranges)
    busy = list(busy)
    out: set[datetime] = set()
    for i in range(days):
        day = start_day + timedelta(days=i)
        if day in blocked:
            continue
        for r in ranges:
            if r.weekday != day.weekday():
                continue
            range_end = datetime.combine(day, time()) + timedelta(minutes=r.end_minute)
            for minute in range(r.start_minute, r.end_minute, STEP_MINUTES):
                start = _local_instant(day, minute, zone)
                if start is None:
                    continue
                end = start + length
                # The session's real end must still fall inside the local range.
                if end.astimezone(zone).replace(tzinfo=None) > range_end:
                    continue
                if start < earliest:
                    continue
                if any(start < b_end and b_start < end for b_start, b_end in busy):
                    continue
                out.add(start)
    return sorted(out)


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"
