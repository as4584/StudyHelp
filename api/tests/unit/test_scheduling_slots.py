"""Slot expansion: wall-clock availability becomes the right UTC instants across DST."""

from datetime import UTC, date, datetime

from app.services.scheduling import Range, open_slots

PAST = datetime(2000, 1, 1, tzinfo=UTC)
NY = "America/New_York"


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def test_same_wall_clock_shifts_in_utc_across_dst() -> None:
    # Mondays 09:00-10:00 New York: 14:00Z in winter, 13:00Z in summer.
    rules = [Range(0, 9 * 60, 10 * 60)]
    winter = open_slots(NY, rules, set(), date(2027, 3, 8), 1, [], PAST)
    summer = open_slots(NY, rules, set(), date(2027, 3, 15), 1, [], PAST)
    assert winter == [utc(2027, 3, 8, 14)]
    assert summer == [utc(2027, 3, 15, 13)]


def test_spring_forward_skips_the_missing_hour() -> None:
    # Sunday 2027-03-14: 02:00-03:00 local does not exist in New York.
    rules = [Range(6, 60, 4 * 60)]
    slots = open_slots(NY, rules, set(), date(2027, 3, 14), 1, [], PAST)
    # 01:00 EST, 01:30 EST, 03:00 EDT (07:00Z) are real starts; each lasts 60 real minutes and
    # must end by 04:00 EDT (08:00Z). No slot starts at a non-existent 02:xx.
    assert slots == [utc(2027, 3, 14, 6), utc(2027, 3, 14, 6, 30), utc(2027, 3, 14, 7)]


def test_fall_back_has_no_duplicate_instants() -> None:
    # Sunday 2027-11-07: 01:00-02:00 local happens twice in New York.
    rules = [Range(6, 0, 3 * 60)]
    slots = open_slots(NY, rules, set(), date(2027, 11, 7), 1, [], PAST)
    assert len(slots) == len(set(slots))
    assert slots[0] == utc(2027, 11, 7, 4)  # 00:00 EDT
    assert slots == sorted(slots)


def test_blocked_days_busy_times_and_the_past_are_excluded() -> None:
    rules = [Range(0, 9 * 60, 11 * 60)]  # 09:00, 09:30, 10:00 starts
    day = date(2027, 1, 4)  # a Monday
    assert open_slots("UTC", rules, {day}, day, 1, [], PAST) == []
    busy = [(utc(2027, 1, 4, 9, 30), utc(2027, 1, 4, 10, 30))]
    assert open_slots("UTC", rules, set(), day, 1, busy, PAST) == []
    assert open_slots("UTC", rules, set(), day, 1, [], utc(2027, 1, 4, 9, 15)) == [
        utc(2027, 1, 4, 9, 30),
        utc(2027, 1, 4, 10),
    ]
