"""Admin operations. Every state change writes an audit_logs row."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import get_settings
from app.core.errors import Forbidden, InvalidState, NotFound
from app.models.entities import Dispute, Payment, Profile, Task, Tip, Transfer, TutorProfile
from app.providers.payments.base import PaymentGateway
from app.services import notifications, payments
from app.services.audit import audit


async def set_tutor_status(
    session: AsyncSession, admin: CurrentUser, tutor_id: uuid.UUID, status: str
) -> TutorProfile:
    tp = await session.get(TutorProfile, tutor_id, with_for_update=True)
    if tp is None:
        raise NotFound("tutor application not found")
    before = tp.status
    tp.status = status
    audit(
        session,
        actor=admin.id,
        action=f"tutor.{status}",
        entity_type="tutor_profile",
        entity_id=tutor_id,
        metadata={"before": before, "after": status},
    )
    await session.commit()
    return tp


async def set_user_active(
    session: AsyncSession, admin: CurrentUser, user_id: uuid.UUID, active: bool
) -> Profile:
    if user_id == admin.id:
        raise Forbidden("admins cannot suspend themselves")
    profile = await session.get(Profile, user_id, with_for_update=True)
    if profile is None:
        raise NotFound("user not found")
    if not active and profile.role == "admin":
        raise Forbidden("admins cannot suspend other admins")
    if not active and get_settings().environment == "demo":
        raise Forbidden("suspending is turned off in the demo so it stays usable for everyone")
    profile.is_active = active
    audit(
        session,
        actor=admin.id,
        action="user.reactivated" if active else "user.suspended",
        entity_type="profile",
        entity_id=user_id,
    )
    await session.commit()
    return profile


async def resolve_dispute(
    session: AsyncSession,
    gateway: PaymentGateway,
    admin: CurrentUser,
    dispute_id: uuid.UUID,
    outcome: str,
    note: str,
) -> Dispute:
    dispute = await session.get(Dispute, dispute_id, with_for_update=True)
    if dispute is None:
        raise NotFound("dispute not found")
    if dispute.status != "open":
        raise InvalidState("dispute is already resolved")
    task = await session.get(Task, dispute.task_id, with_for_update=True)
    assert task is not None
    if task.status != "disputed":
        raise InvalidState(f"the task is '{task.status}', not disputed")
    if outcome == "release":
        await payments.admin_release(session, gateway, admin, task)
        dispute.status = "resolved_release"
    elif outcome == "refund":
        await payments.admin_refund(session, gateway, admin, task)
        dispute.status = "resolved_refund"
    else:
        raise InvalidState("outcome must be 'release' or 'refund'")
    dispute.resolution_note = note
    dispute.resolved_by = admin.id
    dispute.resolved_at = datetime.now(UTC)
    audit(
        session,
        actor=admin.id,
        action=f"dispute.{dispute.status}",
        entity_type="dispute",
        entity_id=dispute.id,
        metadata={"task_id": str(task.id)},
    )
    outcome = "release" if dispute.status == "resolved_release" else "refund"
    for party in (task.student_id, task.hired_tutor_id):
        if party is None:
            continue
        who = await session.get(Profile, party)
        await notifications.notify(
            session,
            user_id=party,
            kind="dispute_resolved",
            dedupe_key=f"dispute_resolved:{dispute.id}:{party}",
            params=notifications.params(
                name=notifications.outcome_text(outcome, who.preferred_language if who else None),
                title=task.title,
            ),
            link_path=f"/tasks/{task.id}",
        )
    await session.commit()
    return dispute


@dataclass(frozen=True)
class RevenueSummary:
    fee_bps: int
    gross_held_cents: int
    gross_released_cents: int
    platform_fees_earned_cents: int
    platform_fees_pending_cents: int
    tutor_payouts_cents: int
    refunded_cents: int
    tips_cents: int
    payments_count: int


async def revenue_summary(session: AsyncSession, fee_bps: int) -> RevenueSummary:
    def total(col: object, status: str):  # type: ignore[no-untyped-def]
        return func.coalesce(func.sum(col).filter(Payment.status == status), 0)

    row = (
        await session.execute(
            select(
                total(Payment.amount_cents, "held"),
                total(Payment.amount_cents, "released"),
                total(Payment.platform_fee_cents, "released"),
                total(Payment.platform_fee_cents, "held"),
                total(Payment.amount_cents, "refunded"),
                func.count(Payment.id),
            )
        )
    ).one()
    payouts = (
        await session.execute(
            select(func.coalesce(func.sum(Transfer.amount_cents), 0)).where(
                Transfer.status == "created", Transfer.payment_id.is_not(None)
            )
        )
    ).scalar_one()
    tips = (
        await session.execute(
            select(func.coalesce(func.sum(Tip.amount_cents), 0)).where(
                Tip.status.in_(("paid", "transferred"))
            )
        )
    ).scalar_one()
    return RevenueSummary(
        fee_bps=fee_bps,
        gross_held_cents=int(row[0]),
        gross_released_cents=int(row[1]),
        platform_fees_earned_cents=int(row[2]),
        platform_fees_pending_cents=int(row[3]),
        refunded_cents=int(row[4]),
        payments_count=int(row[5]),
        tutor_payouts_cents=int(payouts),
        tips_cents=int(tips),
    )


async def window_stats(session: AsyncSession, days: int) -> dict[str, object]:
    """Read-only platform numbers for the last `days` days.

    Completed sessions and released fees are dated by the row's last update (the release
    is the last change to a completed task / released payment).
    """
    since = datetime.now(UTC) - timedelta(days=days)
    signups = {"student": 0, "tutor": 0, "admin": 0}
    for role, n in (
        await session.execute(
            select(Profile.role, func.count())
            .where(Profile.created_at >= since)
            .group_by(Profile.role)
        )
    ).all():
        signups[role] = int(n)
    tasks_posted, sessions_completed = (
        await session.execute(
            select(
                func.count().filter(Task.created_at >= since),
                func.count().filter(Task.status == "completed", Task.updated_at >= since),
            )
        )
    ).one()
    gross, fees, refunded = (
        await session.execute(
            select(
                func.coalesce(
                    func.sum(Payment.amount_cents).filter(
                        Payment.created_at >= since,
                        Payment.status.in_(("held", "released", "refunded")),
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(Payment.platform_fee_cents).filter(
                        Payment.status == "released", Payment.updated_at >= since
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(Payment.amount_cents).filter(
                        Payment.status == "refunded", Payment.updated_at >= since
                    ),
                    0,
                ),
            )
        )
    ).one()
    opened, resolved = (
        await session.execute(
            select(
                func.count().filter(Dispute.created_at >= since),
                func.count().filter(Dispute.resolved_at >= since),
            )
        )
    ).one()
    return {
        "days": days,
        "signups": signups,
        "tasks_posted": int(tasks_posted),
        "sessions_completed": int(sessions_completed),
        "gross_paid_cents": int(gross),
        "platform_fees_cents": int(fees),
        "refunded_cents": int(refunded),
        "disputes_opened": int(opened),
        "disputes_resolved": int(resolved),
    }


async def open_disputes(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count()).where(Dispute.status == "open")) or 0)
