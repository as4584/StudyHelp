"""Tasks, bids, hiring, delivery, reviews and disputes.

Authorization lives here (not in the UI): every function receives the CurrentUser and
checks ownership/participation against current database state.
"""

import uuid

from sqlalchemy import exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.errors import Conflict, Forbidden, InvalidState, NotFound
from app.models.entities import Bid, Conversation, Dispute, Profile, Task, TutorProfile
from app.services import contact_filter, notifications, policies, rate_limits
from app.services.audit import audit
from app.services.state import ensure_transition


async def tutor_is_approved(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Approved AND not suspended, read from current DB state."""
    tp = await session.get(TutorProfile, user_id)
    if tp is None or tp.status != "approved":
        return False
    profile = await session.get(Profile, user_id)
    return profile is not None and profile.is_active


def _is_party(user: CurrentUser, task: Task) -> bool:
    return user.id in (task.student_id, task.hired_tutor_id)


async def get_visible_task(
    session: AsyncSession, user: CurrentUser, task_id: uuid.UUID, *, for_update: bool = False
) -> Task:
    """Return the task if this user may see it; otherwise 404 (no existence oracle)."""
    stmt = select(Task).where(Task.id == task_id)
    if for_update:
        stmt = stmt.with_for_update()
    task = (await session.execute(stmt)).scalar_one_or_none()
    if task is None:
        raise NotFound("task not found")
    if user.role == "admin" or _is_party(user, task):
        return task
    if (
        user.role == "tutor"
        and task.status == "open"
        and task.invited_tutor_id in (None, user.id)
        and await tutor_is_approved(session, user.id)
        and await _tutor_may_see_open(session, user.id, task)
    ):
        return task
    raise NotFound("task not found")


async def _tutor_may_see_open(session: AsyncSession, tutor_id: uuid.UUID, task: Task) -> bool:
    """Same rules as the open feed: a level the tutor teaches, and never a request from a
    student under 18 whose guardian has not approved (or a suspended student)."""
    tp = await session.get(TutorProfile, tutor_id)
    if tp is None or task.level not in tp.levels:
        return False
    student = await session.get(Profile, task.student_id)
    return student is not None and student.is_active and not policies.awaits_consent(student)


async def create_task(
    session: AsyncSession,
    student: CurrentUser,
    *,
    subject: str,
    title: str,
    description: str,
    budget_cents: int,
    honor_code_ack: bool,
    language: str = "en",
    level: str = "college",
    invited_tutor_id: uuid.UUID | None = None,
) -> Task:
    if not honor_code_ack:
        raise InvalidState("the honor-code acknowledgement is required")
    await rate_limits.check_task(session, student.id)
    if invited_tutor_id is not None:
        await _check_book_again(session, student.id, invited_tutor_id)
    task = Task(
        student_id=student.id,
        subject=subject,
        title=title,
        description=description,
        budget_cents=budget_cents,
        language=language,
        level=level,
        honor_code_ack=True,
        status="open",
        invited_tutor_id=invited_tutor_id,
    )
    session.add(task)
    await session.commit()
    return task


async def _check_book_again(
    session: AsyncSession, student_id: uuid.UUID, tutor_id: uuid.UUID
) -> None:
    """A student may send a request straight to a tutor only after a completed session
    with them, and only while that tutor is still approved and active."""
    worked_together = await session.scalar(
        select(
            exists().where(
                Task.student_id == student_id,
                Task.hired_tutor_id == tutor_id,
                Task.status == "completed",
            )
        )
    )
    if not worked_together:
        raise NotFound("you can book again only with a tutor you've finished a session with")
    if not await tutor_is_approved(session, tutor_id):
        raise InvalidState("this tutor isn't taking new requests right now")


async def list_tasks(session: AsyncSession, user: CurrentUser, scope: str) -> list[Task]:
    stmt = select(Task).order_by(Task.created_at.desc()).limit(100)
    if user.role == "student":
        stmt = stmt.where(Task.student_id == user.id)
    elif user.role == "tutor":
        if scope == "open":
            tp = await session.get(TutorProfile, user.id)
            if tp is None or tp.status != "approved":
                return []
            # Tutors only see requests at the levels they teach.
            stmt = stmt.where(
                Task.status == "open", Task.student_id != user.id, Task.level.in_(tp.levels)
            )
            # A "book again" request is only for the tutor it was sent to.
            stmt = stmt.where(
                or_(Task.invited_tutor_id.is_(None), Task.invited_tutor_id == user.id)
            )
            # Requests from suspended students drop out of the feed.
            # ...and so do requests from minors whose guardian has not approved yet.
            active = select(Profile.id).where(
                Profile.is_active.is_(True), policies.may_be_tutored()
            )
            stmt = stmt.where(Task.student_id.in_(active))
        else:
            stmt = stmt.where(Task.hired_tutor_id == user.id)
    elif user.role != "admin":
        # Guardians (and any future role) list nothing here: they read through /guardian.
        return []
    elif scope == "open":
        stmt = stmt.where(Task.status == "open")
    return list((await session.execute(stmt)).scalars())


async def place_bid(
    session: AsyncSession, tutor: CurrentUser, task_id: uuid.UUID, amount_cents: int, message: str
) -> Bid:
    if not await tutor_is_approved(session, tutor.id):
        raise Forbidden("tutor application is not approved")
    await policies.require_tutor_signed(session, tutor.id)
    # Serialize with hire/cancel so the status check stays valid until the bid commits.
    task = await get_visible_task(session, tutor, task_id, for_update=True)
    if task.status != "open":
        raise InvalidState("task is not open for bids")
    tp = await session.get(TutorProfile, tutor.id)
    if tp is None or task.level not in tp.levels:
        raise NotFound("task not found")  # same as the feed: only levels the tutor teaches
    student = await session.get(Profile, task.student_id)
    if student is not None and (policies.is_minor(student) or policies.is_minor(tutor.profile)):
        message = contact_filter.redact(message)
    bid = Bid(task_id=task.id, tutor_id=tutor.id, amount_cents=amount_cents, message=message)
    session.add(bid)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("you have already bid on this task") from exc
    await notifications.notify(
        session,
        user_id=task.student_id,
        kind="offer_received",
        dedupe_key=f"offer:{task.id}:{tutor.id}",
        params=notifications.params(
            name=tutor.profile.display_name,
            title=task.title,
            amount=notifications.money(amount_cents),
        ),
        link_path=f"/tasks/{task.id}",
    )
    await session.commit()
    return bid


async def list_bids(session: AsyncSession, user: CurrentUser, task_id: uuid.UUID) -> list[Bid]:
    task = await get_visible_task(session, user, task_id)
    stmt = select(Bid).where(Bid.task_id == task.id).order_by(Bid.created_at)
    if user.role == "tutor":
        stmt = stmt.where(Bid.tutor_id == user.id)
    elif user.role == "student" and task.student_id != user.id:
        raise NotFound("task not found")
    elif user.role == "student":
        # Offers from suspended tutors can't be accepted, so they aren't shown.
        stmt = stmt.where(Bid.tutor_id.in_(select(Profile.id).where(Profile.is_active.is_(True))))
    return list((await session.execute(stmt)).scalars())


async def hire(
    session: AsyncSession, student: CurrentUser, task_id: uuid.UUID, bid_id: uuid.UUID
) -> Task:
    task = await get_visible_task(session, student, task_id, for_update=True)
    if task.student_id != student.id:
        raise NotFound("task not found")
    await policies.require_can_book(session, student.profile)
    ensure_transition(task.status, "hired")
    bid = await session.get(Bid, bid_id, with_for_update=True)
    if bid is None or bid.task_id != task.id or bid.status != "pending":
        raise NotFound("bid not found")
    # Application edits lock this row too. Revalidate the offer against what the tutor
    # currently teaches, keeping that state stable until the hire is committed.
    tp = await session.get(TutorProfile, bid.tutor_id, with_for_update=True)
    if not await tutor_is_approved(session, bid.tutor_id):
        raise InvalidState("this tutor is no longer approved")
    if tp is None or task.level not in tp.levels:
        raise InvalidState("this tutor no longer teaches the requested level")
    if not await policies.tutor_signed(session, bid.tutor_id):
        raise InvalidState("this tutor hasn't signed the current Tutor Agreement yet")
    bid.status = "accepted"
    await session.execute(
        update(Bid)
        .where(Bid.task_id == task.id, Bid.id != bid.id, Bid.status == "pending")
        .values(status="rejected")
    )
    task.status = "hired"
    task.hired_tutor_id = bid.tutor_id
    task.accepted_bid_id = bid.id
    session.add(Conversation(task_id=task.id, student_id=task.student_id, tutor_id=bid.tutor_id))
    await notifications.notify(
        session,
        user_id=bid.tutor_id,
        kind="hired",
        dedupe_key=f"hired:{task.id}",
        params=notifications.params(name=student.profile.display_name, title=task.title),
        link_path=f"/tasks/{task.id}#chat",
    )
    await session.commit()
    return task


async def accepted_amount(session: AsyncSession, task: Task) -> int:
    if task.accepted_bid_id is None:
        raise InvalidState("no accepted bid")
    bid = await session.get(Bid, task.accepted_bid_id)
    assert bid is not None
    return bid.amount_cents


async def deliver(session: AsyncSession, tutor: CurrentUser, task_id: uuid.UUID, note: str) -> Task:
    task = await get_visible_task(session, tutor, task_id, for_update=True)
    if task.hired_tutor_id != tutor.id:
        raise Forbidden("only the hired tutor can deliver")
    if task.status != "paid":
        raise InvalidState("work can be delivered once the session is paid and not disputed")
    ensure_transition(task.status, "delivered")
    task.status = "delivered"
    task.delivery_note = note
    await notifications.notify(
        session,
        user_id=task.student_id,
        kind="task_delivered",
        dedupe_key=f"delivered:{task.id}",
        params=notifications.params(name=tutor.profile.display_name, title=task.title),
        link_path=f"/tasks/{task.id}",
    )
    await session.commit()
    return task


async def cancel(session: AsyncSession, student: CurrentUser, task_id: uuid.UUID) -> Task:
    task = await get_visible_task(session, student, task_id, for_update=True)
    if task.student_id != student.id:
        raise NotFound("task not found")
    ensure_transition(task.status, "cancelled")
    if task.status == "hired":
        # Hired but never paid: the student may walk away once no checkout can still complete.
        from app.services.payments import close_unpaid_checkouts

        await close_unpaid_checkouts(session, task)
        audit(
            session,
            actor=student.id,
            action="task.cancelled_unpaid",
            entity_type="task",
            entity_id=task.id,
        )
    task.status = "cancelled"
    await session.commit()
    return task


async def open_dispute(
    session: AsyncSession, user: CurrentUser, task_id: uuid.UUID, reason: str
) -> Dispute:
    task = await get_visible_task(session, user, task_id, for_update=True)
    if not _is_party(user, task):
        raise Forbidden("only the student or hired tutor can open a dispute")
    ensure_transition(task.status, "disputed")
    dispute = Dispute(
        id=uuid.uuid4(),  # set now: it keys the dispute's email
        task_id=task.id,
        opened_by=user.id,
        reason=reason,
        prior_task_status=task.status,
    )
    task.status = "disputed"
    session.add(dispute)
    audit(session, actor=user.id, action="dispute.opened", entity_type="task", entity_id=task.id)
    other = task.hired_tutor_id if user.id == task.student_id else task.student_id
    try:
        if other is not None:  # inside the try: its queries flush the dispute row
            await notifications.notify(
                session,
                user_id=other,
                kind="dispute_opened",
                dedupe_key=f"dispute_opened:{dispute.id}",
                params=notifications.params(name=user.profile.display_name, title=task.title),
                link_path=f"/tasks/{task.id}",
            )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("this task already has an open dispute") from exc
    return dispute


async def list_tutors(session: AsyncSession, subject: str | None) -> list[TutorProfile]:
    stmt = select(TutorProfile).where(TutorProfile.status == "approved")
    if subject:
        stmt = stmt.where(or_(TutorProfile.subjects.any(subject)))  # type: ignore[arg-type]
    stmt = stmt.order_by(TutorProfile.rating_avg.desc(), TutorProfile.rating_count.desc())
    return list((await session.execute(stmt)).scalars())
