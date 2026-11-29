"""Scheduling: availability, open slots, propose/accept, no double-booking, DST, permissions."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.services import scheduling
from tests.conftest import Flow, UserFactory

ALL_WEEK = [{"weekday": d, "start": "00:00", "end": "24:00"} for d in range(7)]


async def set_availability(flow: Flow, ranges=ALL_WEEK, zone="UTC", blocked=()) -> None:
    r = await flow.client.put(
        "/me/availability",
        headers=flow.tutor.h,
        json={"time_zone": zone, "ranges": ranges, "blocked_dates": list(blocked)},
    )
    assert r.status_code == 200, r.text


async def slots(flow: Flow, **params: object) -> list[str]:
    r = await flow.client.get(f"/tasks/{flow.task_id}/slots", headers=flow.student.h, params=params)
    assert r.status_code == 200, r.text
    return r.json()["slots"]


def session(flow: Flow) -> str:
    return f"/tasks/{flow.task_id}/session"


async def test_book_accept_and_see_it_on_both_sides(flow: Flow) -> None:
    await flow.to("paid")
    await set_availability(flow)
    r = await flow.client.get("/me/availability", headers=flow.tutor.h)
    assert r.json()["time_zone"] == "UTC" and len(r.json()["ranges"]) == 7

    open_ = await slots(flow)
    assert open_, "a tutor open all week has slots"
    first = datetime.fromisoformat(open_[0])
    assert first > datetime.now(UTC) + timedelta(minutes=59)

    r = await flow.client.put(session(flow), headers=flow.student.h, json={"starts_at": open_[0]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "pending" and body["proposed_by_me"] and not body["can_accept"]
    # The student cannot accept their own proposal; the tutor can.
    r = await flow.client.post(session(flow) + "/accept", headers=flow.student.h)
    assert r.status_code == 403
    r = await flow.client.get(session(flow), headers=flow.tutor.h)
    assert r.json()["can_accept"] is True
    r = await flow.client.post(session(flow) + "/accept", headers=flow.tutor.h)
    assert r.status_code == 200 and r.json()["status"] == "confirmed", r.text

    for who in (flow.student, flow.tutor):
        r = await flow.client.get("/me/sessions", headers=who.h)
        assert [s["task_id"] for s in r.json()] == [flow.task_id]
        assert datetime.fromisoformat(r.json()[0]["starts_at"]) == first


async def test_tutor_proposes_another_time_and_student_accepts(flow: Flow) -> None:
    await flow.to("hired")
    await set_availability(flow)
    open_ = await slots(flow)
    r = await flow.client.put(session(flow), headers=flow.student.h, json={"starts_at": open_[0]})
    assert r.status_code == 200
    # The tutor may offer any free future time, even outside their weekly ranges.
    other = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0).isoformat()
    r = await flow.client.put(session(flow), headers=flow.tutor.h, json={"starts_at": other})
    assert r.status_code == 200, r.text
    r = await flow.client.post(session(flow) + "/accept", headers=flow.tutor.h)
    assert r.status_code == 403
    r = await flow.client.post(session(flow) + "/accept", headers=flow.student.h)
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    assert datetime.fromisoformat(r.json()["starts_at"]) == datetime.fromisoformat(other)


async def test_student_must_pick_an_open_slot(flow: Flow) -> None:
    await flow.to("paid")
    await set_availability(flow, ranges=[{"weekday": 0, "start": "09:00", "end": "10:00"}])
    off = (datetime.now(UTC) + timedelta(days=2)).replace(minute=17, second=0, microsecond=0)
    r = await flow.client.put(
        session(flow), headers=flow.student.h, json={"starts_at": off.isoformat()}
    )
    assert r.status_code == 409 and r.json()["code"] == "slot_taken"
    # Naive times are refused: we never guess a zone.
    r = await flow.client.put(
        session(flow), headers=flow.student.h, json={"starts_at": "2030-01-07T09:00:00"}
    )
    assert r.status_code == 422


async def test_blocked_dates_close_the_day(flow: Flow) -> None:
    await flow.to("paid")
    day = (datetime.now(UTC) + timedelta(days=5)).date()
    await set_availability(flow, blocked=[day.isoformat()])
    got = await slots(flow, start=day.isoformat(), days=1)
    assert got == []
    assert await slots(flow, start=(day + timedelta(days=1)).isoformat(), days=1)


async def test_double_booking_race_has_one_winner(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("paid")
    await set_availability(flow)
    second = Flow(flow.client, await make_user("student"), flow.tutor)
    await second.to("paid")
    target = (await slots(flow))[0]
    results = await asyncio.gather(
        flow.client.put(session(flow), headers=flow.student.h, json={"starts_at": target}),
        second.client.put(session(second), headers=second.student.h, json={"starts_at": target}),
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409], [r.text for r in results]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()["code"] == "slot_taken"
    # An overlapping (not identical) time is refused too, even when the tutor proposes it.
    overlap = (datetime.fromisoformat(target) + timedelta(minutes=30)).isoformat()
    winner = flow if results[0].status_code == 200 else second
    other = second if winner is flow else flow
    r = await flow.client.put(session(other), headers=flow.tutor.h, json={"starts_at": overlap})
    assert r.status_code == 409, r.text
    # The other student no longer sees the taken slot.
    assert target not in await slots(other)


async def test_dst_spring_forward_slots(flow: Flow, monkeypatch: pytest.MonkeyPatch) -> None:
    """New York, Sunday 2027-03-14: 02:00-03:00 never happens; 09:00 moves from 14:00Z to 13:00Z."""
    monkeypatch.setattr(scheduling, "now", lambda: datetime(2027, 3, 1, tzinfo=UTC))
    await flow.to("paid")
    await set_availability(
        flow,
        zone="America/New_York",
        ranges=[
            {"weekday": 6, "start": "01:00", "end": "04:00"},
            {"weekday": 0, "start": "09:00", "end": "10:00"},
        ],
    )
    got = await slots(flow, start="2027-03-08", days=8)
    as_dt = [datetime.fromisoformat(s) for s in got]
    assert as_dt == [
        datetime(2027, 3, 8, 14, tzinfo=UTC),  # Mon 09:00 EST
        datetime(2027, 3, 14, 6, tzinfo=UTC),  # Sun 01:00 EST
        datetime(2027, 3, 14, 6, 30, tzinfo=UTC),  # Sun 01:30 EST
        datetime(2027, 3, 14, 7, tzinfo=UTC),  # Sun 03:00 EDT
        datetime(2027, 3, 15, 13, tzinfo=UTC),  # Mon 09:00 EDT
    ]
    # Booking the post-change slot works and round-trips in UTC.
    r = await flow.client.put(
        session(flow), headers=flow.student.h, json={"starts_at": "2027-03-14T03:00:00-04:00"}
    )
    assert r.status_code == 200, r.text
    assert datetime.fromisoformat(r.json()["starts_at"]) == datetime(2027, 3, 14, 7, tzinfo=UTC)
    # A local 02:30 on that day does not exist, so it is never an open slot.
    r = await flow.client.put(
        session(flow), headers=flow.student.h, json={"starts_at": "2027-03-14T07:30:00+00:00"}
    )
    assert r.status_code == 409


async def test_permissions(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("posted")
    student = flow.student
    # Students cannot set availability.
    r = await flow.client.put(
        "/me/availability",
        headers=student.h,
        json={"time_zone": "UTC", "ranges": [], "blocked_dates": []},
    )
    assert r.status_code == 403
    r = await flow.client.put(
        "/me/availability",
        headers=flow.tutor.h,
        json={"time_zone": "Mars/Olympus", "ranges": [], "blocked_dates": []},
    )
    assert r.status_code == 422
    # Before hiring there is nobody to book with.
    r = await flow.client.put(
        session(flow), headers=student.h, json={"starts_at": "2030-01-07T09:00:00Z"}
    )
    assert r.status_code == 403
    await flow.bid()
    await flow.hire()
    await set_availability(flow)
    target = (await slots(flow))[0]
    for who in (await make_user("student"), await make_user("tutor"), await make_user("admin")):
        for method, path, kw in (
            ("get", session(flow), {}),
            ("get", f"/tasks/{flow.task_id}/slots", {}),
            ("put", session(flow), {"json": {"starts_at": target}}),
            ("post", session(flow) + "/accept", {}),
        ):
            r = await getattr(flow.client, method)(path, headers=who.h, **kw)
            assert 400 <= r.status_code < 500, f"{who.role} {method} {path}: {r.status_code}"
    # Once delivered the time can no longer be moved.
    await flow.pay()
    await flow.deliver()
    r = await flow.client.put(session(flow), headers=student.h, json={"starts_at": target})
    assert r.status_code == 409 and r.json()["code"] == "invalid_state"


async def test_profile_time_zone(flow: Flow) -> None:
    r = await flow.client.patch("/me", headers=flow.student.h, json={"time_zone": "Asia/Kolkata"})
    assert r.status_code == 200 and r.json()["profile"]["time_zone"] == "Asia/Kolkata"
    r = await flow.client.patch("/me", headers=flow.student.h, json={"time_zone": "Nope/Nowhere"})
    assert r.status_code == 422
    r = await flow.client.patch("/me", headers=flow.student.h, json={"time_zone": ""})
    assert r.json()["profile"]["time_zone"] is None


async def test_confirmed_session_emails_a_reminder_15_minutes_before(flow: Flow) -> None:
    from app.providers.email import FakeEmailProvider, get_email_provider
    from app.services import notifications

    mail = get_email_provider()
    assert isinstance(mail, FakeEmailProvider)
    await flow.to("paid")
    await set_availability(flow)
    r = await flow.client.put(
        "/me/notifications", headers=flow.student.h, json={"enabled": {"session_reminder": False}}
    )
    assert r.status_code == 200
    first, second = (await slots(flow))[:2]

    async def book(at: str) -> datetime:
        r = await flow.client.put(session(flow), headers=flow.student.h, json={"starts_at": at})
        assert r.status_code == 200, r.text
        r = await flow.client.post(session(flow) + "/accept", headers=flow.tutor.h)
        assert r.status_code == 200, r.text
        return datetime.fromisoformat(at)

    def reminders() -> list:  # type: ignore[type-arg]
        return [m for m in mail.sent if "15 min" in m.subject]  # tutor reads Spanish

    start = await book(first)
    mail.sent.clear()
    await notifications.deliver_due(now=start - timedelta(minutes=20))
    assert reminders() == []  # not due yet
    # Moved to a later slot: the old reminder must not go out at the old time.
    start2 = await book(second)
    await notifications.deliver_due(now=start - timedelta(minutes=14))
    assert reminders() == []
    await notifications.deliver_due(now=start2 - timedelta(minutes=14))
    got = reminders()
    # The student switched reminders off; only the tutor gets one, linking to the call.
    assert [m.to for m in got] == [f"{flow.tutor.id}@t"], [m.to for m in got]
    assert f"/tasks/{flow.task_id}/call" in got[0].text
