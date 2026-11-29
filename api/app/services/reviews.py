"""Reviews, ratings and tutor verification badges.

Rules (all enforced here, never in the UI):
- Only the task's own student reviews, once per task, after the task is completed.
- Tasks that were ever disputed (or refunded) cannot be reviewed.
- The student may edit their review for REVIEW_EDIT_WINDOW after posting; then it is final.
- Admins hide abusive reviews; hidden reviews leave the tutor's average and every list.
- Only admins grant or remove badges.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.errors import Conflict, Forbidden, InvalidState, NotFound
from app.models.entities import Dispute, Review, TutorBadge, TutorProfile
from app.services.audit import audit
from app.services.marketplace import get_visible_task

REVIEW_EDIT_WINDOW = timedelta(hours=24)
BADGES = ("id_checked", "subject_tested", "background_checked")


async def refresh_rating(session: AsyncSession, tutor_id: uuid.UUID) -> None:
    """Recompute the tutor's average and count from visible reviews.

    The row lock comes first, in its own statement: a concurrent review for the same tutor
    waits, and the recompute that follows then sees every committed review.
    """
    await session.execute(
        select(TutorProfile.user_id).where(TutorProfile.user_id == tutor_id).with_for_update()
    )
    visible = select(Review.rating).where(Review.tutor_id == tutor_id, Review.hidden_at.is_(None))
    stats = visible.subquery()
    await session.execute(
        update(TutorProfile)
        .where(TutorProfile.user_id == tutor_id)
        .values(
            rating_avg=select(func.coalesce(func.avg(stats.c.rating), 0)).scalar_subquery(),
            rating_count=select(func.count()).select_from(stats).scalar_subquery(),
        )
    )


async def _own_completed_task(session: AsyncSession, student: CurrentUser, task_id: uuid.UUID):  # type: ignore[no-untyped-def]
    task = await get_visible_task(session, student, task_id)
    if task.student_id != student.id:
        raise NotFound("task not found")
    if task.hired_tutor_id == student.id:
        raise Forbidden("you cannot review yourself")
    if task.status != "completed" or task.hired_tutor_id is None:
        raise InvalidState("reviews open after the payment is released")
    if await session.scalar(select(func.count()).where(Dispute.task_id == task.id)):
        raise InvalidState("tasks that went through a dispute cannot be reviewed")
    return task


async def create(
    session: AsyncSession, student: CurrentUser, task_id: uuid.UUID, rating: int, comment: str
) -> Review:
    task = await _own_completed_task(session, student, task_id)
    rev = Review(
        task_id=task.id,
        student_id=student.id,
        tutor_id=task.hired_tutor_id,
        rating=rating,
        comment=comment,
    )
    session.add(rev)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("this task has already been reviewed") from exc
    await refresh_rating(session, rev.tutor_id)
    await session.commit()
    await session.refresh(rev)
    return rev


async def edit(
    session: AsyncSession, student: CurrentUser, task_id: uuid.UUID, rating: int, comment: str
) -> Review:
    await _own_completed_task(session, student, task_id)
    rev = await session.scalar(select(Review).where(Review.task_id == task_id).with_for_update())
    if rev is None:
        raise NotFound("no review to edit")
    if datetime.now(UTC) - rev.created_at > REVIEW_EDIT_WINDOW:
        raise InvalidState("reviews can be edited for 24 hours after posting")
    if rev.hidden_at is not None:
        raise InvalidState("this review was hidden by our team")
    rev.rating = rating
    rev.comment = comment
    rev.updated_at = datetime.now(UTC)
    await session.flush()
    await refresh_rating(session, rev.tutor_id)
    await session.commit()
    await session.refresh(rev)
    return rev


async def for_task(session: AsyncSession, user: CurrentUser, task_id: uuid.UUID) -> Review:
    """The task's review, for its student, hired tutor or an admin."""
    await get_visible_task(session, user, task_id)
    rev = await session.scalar(select(Review).where(Review.task_id == task_id))
    if rev is None:
        raise NotFound("no review yet")
    return rev


async def recent(session: AsyncSession, tutor_id: uuid.UUID, limit: int = 10) -> list[Review]:
    rows = await session.scalars(
        select(Review)
        .where(Review.tutor_id == tutor_id, Review.hidden_at.is_(None))
        .order_by(Review.created_at.desc())
        .limit(limit)
    )
    return list(rows)


async def set_hidden(
    session: AsyncSession, admin: CurrentUser, review_id: uuid.UUID, hidden: bool
) -> Review:
    rev = await session.get(Review, review_id, with_for_update=True)
    if rev is None:
        raise NotFound("review not found")
    rev.hidden_at = datetime.now(UTC) if hidden else None
    rev.hidden_by = admin.id if hidden else None
    await session.flush()
    await refresh_rating(session, rev.tutor_id)
    audit(
        session,
        actor=admin.id,
        action="review.hidden" if hidden else "review.unhidden",
        entity_type="review",
        entity_id=rev.id,
    )
    await session.commit()
    await session.refresh(rev)
    return rev


async def badges_for(
    session: AsyncSession, tutor_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    out: dict[uuid.UUID, list[str]] = {t: [] for t in tutor_ids}
    if not tutor_ids:
        return out
    rows = await session.execute(
        select(TutorBadge.tutor_id, TutorBadge.badge).where(TutorBadge.tutor_id.in_(tutor_ids))
    )
    for tid, badge in rows:
        out[tid].append(badge)
    for v in out.values():
        v.sort(key=BADGES.index)
    return out


async def set_badges(
    session: AsyncSession, admin: CurrentUser, tutor_id: uuid.UUID, badges: list[str]
) -> list[str]:
    tp = await session.get(TutorProfile, tutor_id, with_for_update=True)
    if tp is None:
        raise NotFound("tutor not found")
    before = (await badges_for(session, {tutor_id}))[tutor_id]
    wanted = sorted(set(badges), key=BADGES.index)
    await session.execute(
        delete(TutorBadge).where(TutorBadge.tutor_id == tutor_id, TutorBadge.badge.notin_(wanted))
    )
    for b in wanted:
        if b not in before:
            session.add(TutorBadge(tutor_id=tutor_id, badge=b, granted_by=admin.id))
    audit(
        session,
        actor=admin.id,
        action="tutor.badges_set",
        entity_type="tutor_profile",
        entity_id=tutor_id,
        metadata={"before": before, "after": wanted},
    )
    await session.commit()
    return wanted
