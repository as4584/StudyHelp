"""Scheduling: tutor availability, open slots, and booking a live session for a task.

The student picks one of the hired tutor's open slots; the tutor accepts it or proposes another
time, which the student then accepts. Either way the other person confirms. A tutor can never
hold two overlapping live sessions: the database refuses it (exclusion constraint), so two
students racing for the same slot get one booking and one clear 409.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import CurrentUser, SessionDep, TutorDep, UserDep
from app.core.errors import Conflict, Forbidden, InvalidState
from app.models.entities import (
    Profile,
    Task,
    TaskSession,
    TutorAvailability,
    TutorBlockedDate,
)
from app.schemas.api import (
    AvailabilityIn,
    AvailabilityOut,
    AvailabilityRange,
    SessionOut,
    SessionProposeIn,
    SlotsOut,
)
from app.services import marketplace, notifications, scheduling
from app.services.scheduling import Range

router = APIRouter(tags=["scheduling"])

# A session can be booked once the tutor is hired, and moved until the work is delivered.
BOOKABLE = {"hired", "paid"}


# ---------------------------------------------------------------- availability
async def _availability(session: SessionDep, tutor_id: uuid.UUID) -> tuple[list[Range], set[date]]:
    rows = (
        await session.execute(
            select(TutorAvailability).where(TutorAvailability.tutor_id == tutor_id)
        )
    ).scalars()
    ranges = [Range(r.weekday, r.start_minute, r.end_minute) for r in rows]
    days = (
        await session.execute(
            select(TutorBlockedDate.day).where(TutorBlockedDate.tutor_id == tutor_id)
        )
    ).scalars()
    return ranges, set(days)


def _availability_out(zone: str | None, ranges: list[Range], blocked: set[date]) -> AvailabilityOut:
    return AvailabilityOut(
        time_zone=zone,
        ranges=[
            AvailabilityRange(
                weekday=r.weekday,
                start=scheduling.hhmm(r.start_minute),
                end=scheduling.hhmm(r.end_minute),
            )
            for r in sorted(ranges, key=lambda r: (r.weekday, r.start_minute))
        ],
        blocked_dates=sorted(blocked),
    )


@router.get("/me/availability", response_model=AvailabilityOut)
async def get_availability(user: TutorDep, session: SessionDep) -> AvailabilityOut:
    ranges, blocked = await _availability(session, user.id)
    return _availability_out(user.profile.time_zone, ranges, blocked)


@router.put("/me/availability", response_model=AvailabilityOut)
async def put_availability(
    body: AvailabilityIn, user: TutorDep, session: SessionDep
) -> AvailabilityOut:
    """Replace the tutor's weekly ranges and blocked dates. Booked sessions are kept."""
    await session.execute(delete(TutorAvailability).where(TutorAvailability.tutor_id == user.id))
    await session.execute(delete(TutorBlockedDate).where(TutorBlockedDate.tutor_id == user.id))
    ranges = {
        Range(r.weekday, scheduling.minutes(r.start), scheduling.minutes(r.end))
        for r in body.ranges
    }
    for r in ranges:
        session.add(
            TutorAvailability(
                tutor_id=user.id,
                weekday=r.weekday,
                start_minute=r.start_minute,
                end_minute=r.end_minute,
            )
        )
    blocked = set(body.blocked_dates)
    for d in blocked:
        session.add(TutorBlockedDate(tutor_id=user.id, day=d))
    user.profile.time_zone = body.time_zone
    await session.commit()
    return _availability_out(body.time_zone, list(ranges), blocked)


# ---------------------------------------------------------------- slots
async def _party_task(
    session: SessionDep, user: CurrentUser, task_id: uuid.UUID, lock: bool = False
) -> Task:
    task = await marketplace.get_visible_task(session, user, task_id, for_update=lock)
    if task.hired_tutor_id is None or user.id not in (task.student_id, task.hired_tutor_id):
        raise Forbidden("only the student and the hired tutor can schedule this session")
    return task


async def _slots(
    session: SessionDep, task: Task, start_day: date, days: int, now: datetime
) -> tuple[str | None, list[datetime]]:
    assert task.hired_tutor_id is not None
    tutor = await session.get(Profile, task.hired_tutor_id)
    zone = tutor.time_zone if tutor else None
    if zone is None:
        return None, []
    ranges, blocked = await _availability(session, task.hired_tutor_id)
    # Any live session of this tutor that touches the window, other than this task's own.
    lo = datetime.combine(start_day, datetime.min.time(), UTC) - timedelta(days=2)
    hi = lo + timedelta(days=days + 4)
    busy = (
        await session.execute(
            select(TaskSession.starts_at, TaskSession.ends_at).where(
                TaskSession.tutor_id == task.hired_tutor_id,
                TaskSession.status != "cancelled",
                TaskSession.task_id != task.id,
                TaskSession.starts_at < hi,
                TaskSession.ends_at > lo,
            )
        )
    ).all()
    slots = scheduling.open_slots(
        zone,
        ranges,
        blocked,
        start_day,
        days,
        [(b.starts_at, b.ends_at) for b in busy],
        now + scheduling.LEAD,
    )
    return zone, [s for s in slots if s <= now + scheduling.MAX_AHEAD]


@router.get("/tasks/{task_id}/slots", response_model=SlotsOut)
async def get_slots(
    task_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
    start: date | None = Query(default=None, description="first day, in the tutor's zone"),
    days: int = Query(default=scheduling.WINDOW_DAYS, ge=1, le=scheduling.WINDOW_DAYS),
) -> SlotsOut:
    task = await _party_task(session, user, task_id)
    now = scheduling.now()
    zone, slots = await _slots(session, task, start or now.date(), days, now)
    return SlotsOut(tutor_time_zone=zone, duration_minutes=scheduling.SESSION_MINUTES, slots=slots)


# ---------------------------------------------------------------- the session
async def _out(session: SessionDep, user: CurrentUser, s: TaskSession, title: str) -> SessionOut:
    other_id = s.tutor_id if user.id == s.student_id else s.student_id
    other = await session.get(Profile, other_id)
    mine = s.proposed_by == user.id
    return SessionOut(
        task_id=s.task_id,
        task_title=title,
        starts_at=s.starts_at,
        ends_at=s.ends_at,
        status=s.status,
        proposed_by_me=mine,
        can_accept=s.status == "pending" and not mine,
        other_name=other.display_name if other else "",
    )


async def _current(session: SessionDep, task_id: uuid.UUID) -> TaskSession | None:
    stmt = select(TaskSession).where(
        TaskSession.task_id == task_id, TaskSession.status != "cancelled"
    )
    return (await session.execute(stmt)).scalar_one_or_none()


@router.get("/tasks/{task_id}/session", response_model=SessionOut | None)
async def get_session(task_id: uuid.UUID, user: UserDep, session: SessionDep) -> SessionOut | None:
    task = await _party_task(session, user, task_id)
    s = await _current(session, task.id)
    return await _out(session, user, s, task.title) if s else None


@router.put("/tasks/{task_id}/session", response_model=SessionOut)
async def propose_session(
    task_id: uuid.UUID, body: SessionProposeIn, user: UserDep, session: SessionDep
) -> SessionOut:
    """Propose a time (or move the current one). The other person then accepts it."""
    task = await _party_task(session, user, task_id, lock=True)
    if task.status not in BOOKABLE:
        raise InvalidState("a session can be scheduled once the tutor is hired")
    assert task.hired_tutor_id is not None
    # Serialize all bookings for this tutor (task lock first, then tutor: one order, no
    # deadlock). Concurrent exclusion-constraint inserts can otherwise deadlock each other;
    # the constraint stays as the backstop.
    await session.execute(
        select(Profile.id).where(Profile.id == task.hired_tutor_id).with_for_update()
    )
    starts = body.starts_at.astimezone(UTC)
    now = scheduling.now()
    if starts <= now or starts > now + scheduling.MAX_AHEAD:
        raise InvalidState("pick a time in the next 90 days")
    if user.id == task.student_id:
        # Students pick from the tutor's open slots; the tutor may offer any free time.
        tutor = await session.get(Profile, task.hired_tutor_id)
        zone = tutor.time_zone if tutor else None
        local_day = starts.astimezone(ZoneInfo(zone)).date() if zone else now.date()
        _, slots = await _slots(session, task, local_day, 1, now)
        if starts not in slots:
            raise Conflict("that time isn't open any more, please pick another", code="slot_taken")
    ends = starts + timedelta(minutes=scheduling.SESSION_MINUTES)
    s = (
        await session.execute(select(TaskSession).where(TaskSession.task_id == task.id))
    ).scalar_one_or_none()
    if s is None:
        s = TaskSession(task_id=task.id, tutor_id=task.hired_tutor_id, student_id=task.student_id)
        session.add(s)
    s.starts_at, s.ends_at, s.status, s.proposed_by, s.updated_at = (
        starts,
        ends,
        "pending",
        user.id,
        now,
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("that time was just booked, please pick another", code="slot_taken") from exc
    await session.commit()
    return await _out(session, user, s, task.title)


@router.post("/tasks/{task_id}/session/accept", response_model=SessionOut)
async def accept_session(task_id: uuid.UUID, user: UserDep, session: SessionDep) -> SessionOut:
    task = await _party_task(session, user, task_id, lock=True)
    s = await _current(session, task.id)
    if s is None or s.status != "pending":
        raise InvalidState("there is no proposed time to accept")
    if s.proposed_by == user.id:
        raise Forbidden("the other person accepts the time you proposed")
    if s.starts_at <= scheduling.now():
        raise InvalidState("that time has passed, please propose a new one")
    s.status, s.updated_at = "confirmed", scheduling.now()
    names = {
        p.id: p.display_name
        for p in (
            await session.execute(select(Profile).where(Profile.id.in_([s.student_id, s.tutor_id])))
        ).scalars()
    }
    await notifications.queue_session_reminders(
        session,
        task_id=task.id,
        title=task.title,
        starts_at=s.starts_at,
        names={
            s.student_id: names.get(s.tutor_id, ""),
            s.tutor_id: names.get(s.student_id, ""),
        },
    )
    await session.commit()
    return await _out(session, user, s, task.title)


@router.get("/me/sessions", response_model=list[SessionOut])
async def my_sessions(user: UserDep, session: SessionDep) -> list[SessionOut]:
    """Upcoming (or in-progress) scheduled sessions, soonest first."""
    stmt = (
        select(TaskSession, Task.title)
        .join(Task, Task.id == TaskSession.task_id)
        .where(
            or_(TaskSession.student_id == user.id, TaskSession.tutor_id == user.id),
            TaskSession.status != "cancelled",
            TaskSession.ends_at > scheduling.now(),
        )
        .order_by(TaskSession.starts_at)
        .limit(20)
    )
    rows = (await session.execute(stmt)).all()
    return [await _out(session, user, s, title) for s, title in rows]
