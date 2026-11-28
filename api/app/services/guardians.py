"""Guardian (parent) read-only access to a student's sessions.

A student invites a guardian by email (the under-18 consent flow does it automatically with the
consenting guardian's email). The guardian signs up or signs in with that same email, sees the
invite and accepts it. A linked guardian can read the child's sessions: schedule/status,
spending, and recaps the tutor has shared. Never chat messages, files or task descriptions,
and never any write action. The student can revoke the link at any time.
"""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import get_settings
from app.core.errors import InvalidState, NotFound, TooMany
from app.models.entities import GuardianLink, Payment, Profile, SessionRecap, Task, Tip
from app.observability.logging import event
from app.providers.email import Email, EmailSender
from app.schemas.api import GuardianChildOut, GuardianInviteOut, GuardianSessionOut
from app.services import recaps
from app.services.audit import audit

log = logging.getLogger("guardians")

MAX_LIVE_LINKS = 4
PAID = ("held", "released")  # a refunded session payment is not money spent
TIPS_PAID = ("paid", "transferred")


def _norm(email: str | None) -> str:
    return (email or "").strip().lower()


async def invite(
    session: AsyncSession, sender: EmailSender, student: CurrentUser, email: str
) -> GuardianLink:
    """Invite a guardian by email. Idempotent: inviting the same email again returns the live
    invite or link."""
    mail = _norm(email)
    if mail == _norm(student.email):
        raise InvalidState("invite your parent or guardian with their own email, not yours")
    live = list(
        (
            await session.execute(
                select(GuardianLink).where(
                    GuardianLink.student_id == student.id, GuardianLink.status != "revoked"
                )
            )
        ).scalars()
    )
    for link in live:
        if _norm(link.guardian_email) == mail:
            return link
    if len(live) >= MAX_LIVE_LINKS:
        raise TooMany(f"you can invite up to {MAX_LIVE_LINKS} parents or guardians")
    link = GuardianLink(student_id=student.id, guardian_email=mail, status="pending")
    session.add(link)
    try:
        await session.flush()
    except IntegrityError:  # a parallel invite for the same email won the race
        await session.rollback()
        existing = await session.scalar(
            select(GuardianLink).where(
                GuardianLink.student_id == student.id,
                func.lower(GuardianLink.guardian_email) == mail,
                GuardianLink.status != "revoked",
            )
        )
        if existing is None:
            raise
        return existing
    audit(
        session,
        actor=student.id,
        action="guardian.invited",
        entity_type="guardian_link",
        entity_id=link.id,
    )
    await session.commit()
    site = get_settings().web_base_url.rstrip("/")
    name = student.profile.display_name
    try:
        await sender.send(
            Email(
                to=mail,
                subject=f"{name} invited you to follow their tutoring sessions",
                body=(
                    f"{name} would like you to see their StudyHelp sessions: when they are, how "
                    "they went and what they cost. You won't see their private messages.\n\n"
                    f"Sign up or sign in with this email address ({mail}) at {site}/guardian "
                    "and accept the invite."
                ),
            )
        )
    except Exception as exc:  # the invite stands; the guardian can still sign in and accept
        event(log, "guardian.invite_email_failed", logging.WARNING, error=type(exc).__name__)
    return link


async def links(session: AsyncSession, student: CurrentUser) -> list[GuardianLink]:
    return list(
        (
            await session.execute(
                select(GuardianLink)
                .where(GuardianLink.student_id == student.id, GuardianLink.status != "revoked")
                .order_by(GuardianLink.created_at)
            )
        ).scalars()
    )


async def revoke(session: AsyncSession, student: CurrentUser, link_id: uuid.UUID) -> None:
    link = await session.get(GuardianLink, link_id, with_for_update=True)
    if link is None or link.student_id != student.id or link.status == "revoked":
        raise NotFound("not found")
    link.status = "revoked"
    audit(
        session,
        actor=student.id,
        action="guardian.revoked",
        entity_type="guardian_link",
        entity_id=link.id,
    )
    await session.commit()


async def pending_invites(session: AsyncSession, guardian: CurrentUser) -> list[GuardianInviteOut]:
    mail = _norm(guardian.email)
    if not mail:
        return []
    rows = (
        await session.execute(
            select(GuardianLink, Profile.display_name)
            .join(Profile, Profile.id == GuardianLink.student_id)
            .where(
                GuardianLink.status == "pending",
                func.lower(GuardianLink.guardian_email) == mail,
                Profile.is_active,
            )
            .order_by(GuardianLink.created_at)
        )
    ).all()
    return [
        GuardianInviteOut(id=link.id, student_name=name, created_at=link.created_at)
        for link, name in rows
    ]


async def accept(session: AsyncSession, guardian: CurrentUser, link_id: uuid.UUID) -> None:
    link = await session.get(GuardianLink, link_id, with_for_update=True)
    # Only the guardian whose verified sign-in email was invited can accept.
    if (
        link is None
        or link.status != "pending"
        or not _norm(guardian.email)
        or _norm(link.guardian_email) != _norm(guardian.email)
    ):
        raise NotFound("invite not found")
    link.status, link.guardian_id, link.accepted_at = "active", guardian.id, datetime.now(UTC)
    audit(
        session,
        actor=guardian.id,
        action="guardian.linked",
        entity_type="guardian_link",
        entity_id=link.id,
    )
    await session.commit()


async def _linked(session: AsyncSession, guardian: CurrentUser) -> dict[uuid.UUID, GuardianLink]:
    rows = (
        await session.execute(
            select(GuardianLink).where(
                GuardianLink.guardian_id == guardian.id, GuardianLink.status == "active"
            )
        )
    ).scalars()
    return {link.student_id: link for link in rows}


async def _spent(session: AsyncSession, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[int]]:
    """{task_id: [session payments, tips]} in cents."""
    out: dict[uuid.UUID, list[int]] = {t: [0, 0] for t in task_ids}
    if not task_ids:
        return out
    for tid, total in (
        await session.execute(
            select(Payment.task_id, func.sum(Payment.amount_cents))
            .where(Payment.task_id.in_(task_ids), Payment.status.in_(PAID))
            .group_by(Payment.task_id)
        )
    ).all():
        out[tid][0] = int(total or 0)
    for tid, total in (
        await session.execute(
            select(Tip.task_id, func.sum(Tip.amount_cents))
            .where(Tip.task_id.in_(task_ids), Tip.status.in_(TIPS_PAID))
            .group_by(Tip.task_id)
        )
    ).all():
        out[tid][1] = int(total or 0)
    return out


async def children(session: AsyncSession, guardian: CurrentUser) -> list[GuardianChildOut]:
    linked = await _linked(session, guardian)
    if not linked:
        return []
    profiles = {
        p.id: p
        for p in (
            await session.execute(select(Profile).where(Profile.id.in_(linked.keys())))
        ).scalars()
    }
    tasks = list(
        (
            await session.execute(
                select(Task.id, Task.student_id).where(Task.student_id.in_(linked.keys()))
            )
        ).all()
    )
    spent = await _spent(session, [t for t, _ in tasks])
    out = []
    for sid, link in linked.items():
        mine = [t for t, s in tasks if s == sid]
        out.append(
            GuardianChildOut(
                student_id=sid,
                display_name=profiles[sid].display_name if sid in profiles else "",
                linked_at=link.accepted_at,
                sessions=len(mine),
                spent_cents=sum(sum(spent[t]) for t in mine),
            )
        )
    return sorted(out, key=lambda c: c.display_name.lower())


async def sessions(
    session: AsyncSession, guardian: CurrentUser, student_id: uuid.UUID
) -> list[GuardianSessionOut]:
    """One linked child's sessions. Anyone else's child: 404 (no existence oracle)."""
    if student_id not in await _linked(session, guardian):
        raise NotFound("not found")
    rows = (
        await session.execute(
            select(Task, Profile.display_name)
            .join(Profile, Profile.id == Task.hired_tutor_id, isouter=True)
            .where(Task.student_id == student_id)
            .order_by(Task.created_at.desc())
            .limit(100)
        )
    ).all()
    ids = [t.id for t, _ in rows]
    spent = await _spent(session, ids)
    shared = (
        {
            r.task_id: r
            for r in (
                await session.execute(
                    select(SessionRecap).where(
                        SessionRecap.task_id.in_(ids), SessionRecap.status == "shared"
                    )
                )
            ).scalars()
        }
        if ids
        else {}
    )
    return [
        GuardianSessionOut(
            task_id=t.id,
            subject=t.subject,
            title=t.title,
            status=t.status,
            level=t.level,
            tutor_name=tutor,
            created_at=t.created_at,
            updated_at=t.updated_at,
            paid_cents=spent[t.id][0],
            tip_cents=spent[t.id][1],
            recap=recaps.out(shared[t.id])
            if t.id in shared and t.status in recaps.READABLE
            else None,
        )
        for t, tutor in rows
    ]
