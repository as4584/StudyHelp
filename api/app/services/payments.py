"""Held marketplace funds via Stripe Connect separate charges and transfers.

Flow: student pays the PLATFORM (Checkout) -> signed webhook marks the payment `held` ->
after delivery the student (or an admin resolving a dispute) releases -> FastAPI creates a
Connect Transfer of the tutor's net amount -> platform keeps the configured fee.

This is delayed payout of platform-held funds, not a legal escrow arrangement.

Safety properties (each backed by a DB constraint AND a test):
- webhook events are processed at most once (provider_events primary key)
- a payment/tip is transferred at most once (unique partial indexes on transfers)
- every gateway call carries an idempotency key derived from our own row id
- every financial change appends to payment_events (append-only, trigger-enforced)

Chargeback protection: a released payment (and a tip) is transferred by the cron no earlier
than PAYOUT_HOLD after release, so a card dispute in that window is paid from money we still
hold. A dispute (`charge.dispute.created`) reverses a transfer already made, freezes every
further payout for that task and alerts the admins; `charge.dispute.closed` lifts the freeze
if the dispute was won.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, union, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, InvalidState, NotFound, ProviderError
from app.models.entities import (
    Dispute,
    Payment,
    PaymentEvent,
    Profile,
    ProviderEvent,
    Subscription,
    Task,
    Tip,
    Transfer,
    TutorProfile,
)
from app.observability.logging import event
from app.providers.payments.base import PaymentGateway
from app.services import notifications
from app.services.audit import audit
from app.services.fees import split_payment, validate_tip
from app.services.marketplace import accepted_amount, get_visible_task
from app.services.state import ensure_transition

log = logging.getLogger("payments")

PREMIUM_STATUSES = ("active", "trialing")
# Card disputes mostly arrive within days of the charge; we hold the tutor's share this long.
PAYOUT_HOLD = timedelta(days=7)


def _ledger(
    session: AsyncSession,
    kind: str,
    *,
    payment: Payment | None = None,
    tip: Tip | None = None,
    amount_cents: int | None = None,
    provider_event_id: str | None = None,
    **data: Any,
) -> None:
    session.add(
        PaymentEvent(
            payment_id=payment.id if payment else None,
            tip_id=tip.id if tip else None,
            kind=kind,
            amount_cents=amount_cents,
            provider_event_id=provider_event_id,
            data=data,
        )
    )


# --------------------------------------------------------------------------- premium


async def is_premium(session: AsyncSession, user_id: uuid.UUID) -> bool:
    sub = (
        await session.execute(select(Subscription).where(Subscription.user_id == user_id))
    ).scalar_one_or_none()
    if sub is None or sub.status not in PREMIUM_STATUSES:
        return False
    return sub.current_period_end is None or sub.current_period_end > datetime.now(UTC)


async def start_premium_checkout(
    session: AsyncSession, gateway: PaymentGateway, student: CurrentUser
) -> str:
    if await is_premium(session, student.id):
        raise Conflict("premium is already active")
    checkout = await gateway.create_subscription_checkout(
        metadata={"kind": "subscription", "user_id": str(student.id)},
        customer_email=student.email,
        idempotency_key=f"premium:{student.id}:{datetime.now(UTC):%Y%m%d%H}",
    )
    return checkout.url


# --------------------------------------------------------------------------- task payment


async def quote_task(
    session: AsyncSession, student: CurrentUser, task_id: uuid.UUID
) -> tuple[Task, int, int, int, int]:
    """Server-computed price split shown before checkout (amount, bps, fee, tutor net)."""
    task = await get_visible_task(session, student, task_id)
    if task.student_id != student.id:
        raise NotFound("task not found")
    if task.hired_tutor_id is None:
        raise InvalidState("hire a tutor first")
    split = split_payment(await accepted_amount(session, task), get_settings().platform_fee_bps)
    return task, split.amount_cents, split.fee_bps, split.platform_fee_cents, split.tutor_net_cents


async def start_task_checkout(
    session: AsyncSession, gateway: PaymentGateway, student: CurrentUser, task_id: uuid.UUID
) -> str:
    task = await get_visible_task(session, student, task_id, for_update=True)
    if task.student_id != student.id:
        raise NotFound("task not found")
    if task.status != "hired" or task.hired_tutor_id is None:
        raise InvalidState("payment is only possible after hiring and before payment")
    payment = (
        await session.execute(
            select(Payment).where(Payment.task_id == task.id, Payment.status == "pending")
        )
    ).scalar_one_or_none()
    if payment is None:
        split = split_payment(await accepted_amount(session, task), get_settings().platform_fee_bps)
        payment = Payment(
            task_id=task.id,
            student_id=student.id,
            tutor_id=task.hired_tutor_id,
            amount_cents=split.amount_cents,
            platform_fee_bps=split.fee_bps,
            platform_fee_cents=split.platform_fee_cents,
            tutor_net_cents=split.tutor_net_cents,
            status="pending",
        )
        session.add(payment)
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise Conflict("a payment for this task is already in progress") from exc
        _ledger(session, "payment.created", payment=payment, amount_cents=payment.amount_cents)
    checkout = await gateway.create_payment_checkout(
        amount_cents=payment.amount_cents,
        description=f"Tutoring: {task.title}",
        metadata={"kind": "task_payment", "payment_id": str(payment.id), "task_id": str(task.id)},
        transfer_group=f"task_{task.id}",
        customer_email=student.email,
        idempotency_key=f"task-pay:{payment.id}",
    )
    payment.checkout_session_id = checkout.id
    await session.commit()
    return checkout.url


async def _tutor_payout_account(session: AsyncSession, tutor_id: uuid.UUID) -> str | None:
    """The tutor's connected account, or None while payout onboarding is unfinished."""
    tp = await session.get(TutorProfile, tutor_id)
    if tp is None or not tp.stripe_account_id or not tp.payouts_enabled:
        return None
    return tp.stripe_account_id


async def _held_payment(session: AsyncSession, task: Task) -> Payment:
    payment = (
        await session.execute(
            select(Payment)
            .where(Payment.task_id == task.id, Payment.status == "held")
            .with_for_update()
        )
    ).scalar_one_or_none()
    if payment is None:
        raise InvalidState("no held payment for this task")
    return payment


async def _release_payment(session: AsyncSession, task: Task, actor: uuid.UUID | None) -> Payment:
    """Mark the held payment released. The money moves later: the cron transfers it once the
    chargeback hold has passed (and the tutor's payout account is ready)."""
    payment = await _held_payment(session, task)
    payment.status = "released"
    payment.payout_after = datetime.now(UTC) + PAYOUT_HOLD
    _ledger(
        session,
        "payment.released",
        payment=payment,
        amount_cents=payment.tutor_net_cents,
        payout_after=payment.payout_after.isoformat(),
        platform_fee_cents=payment.platform_fee_cents,
    )
    audit(
        session,
        actor=actor,
        action="payment.released",
        entity_type="payment",
        entity_id=payment.id,
        metadata={"tutor_net_cents": payment.tutor_net_cents},
    )
    return payment


async def _transfer_payment(
    session: AsyncSession, gateway: PaymentGateway, payment: Payment, destination: str
) -> Transfer:
    """Pay the tutor their net share of a released payment (cron only)."""
    transfer = Transfer(
        payment_id=payment.id,
        tutor_id=payment.tutor_id,
        amount_cents=payment.tutor_net_cents,
        idempotency_key=f"release:{payment.id}",
    )
    session.add(transfer)
    await session.flush()
    transfer.provider_transfer_id = await gateway.create_transfer(
        amount_cents=transfer.amount_cents,
        destination_account=destination,
        source_charge=payment.charge_id,
        transfer_group=f"task_{payment.task_id}",
        idempotency_key=transfer.idempotency_key,
    )
    transfer.status = "created"
    _ledger(
        session,
        "payment.transferred",
        payment=payment,
        amount_cents=payment.tutor_net_cents,
        transfer_id=transfer.provider_transfer_id,
    )
    return transfer


async def release_payment(
    session: AsyncSession, gateway: PaymentGateway, student: CurrentUser, task_id: uuid.UUID
) -> Payment:
    task = await get_visible_task(session, student, task_id, for_update=True)
    if task.student_id != student.id:
        raise NotFound("task not found")
    if task.status != "delivered":
        # Disputed/paid/completed tasks cannot be released by the student.
        raise InvalidState("payment can be released once work is delivered and not disputed")
    tutor = await session.get(Profile, task.hired_tutor_id) if task.hired_tutor_id else None
    if tutor is None or not tutor.is_active:
        raise InvalidState(
            "this tutor's account is on hold, so the payment stays held until an admin reviews it"
        )
    payment = await _release_payment(session, task, student.id)
    ensure_transition(task.status, "completed")
    task.status = "completed"
    await session.commit()
    return payment


async def admin_release(
    session: AsyncSession, gateway: PaymentGateway, admin: CurrentUser, task: Task
) -> Payment:
    """Called by dispute resolution (task row already locked by caller)."""
    payment = await _release_payment(session, task, admin.id)
    ensure_transition(task.status, "completed")
    task.status = "completed"
    return payment


async def admin_refund(
    session: AsyncSession, gateway: PaymentGateway, admin: CurrentUser, task: Task
) -> Payment:
    payment = await _held_payment(session, task)
    if not payment.charge_id:
        raise InvalidState("payment has no settled charge to refund")
    refund_id = await gateway.refund(
        charge_id=payment.charge_id, idempotency_key=f"refund:{payment.id}"
    )
    payment.status = "refunded"
    ensure_transition(task.status, "refunded")
    task.status = "refunded"
    _ledger(
        session,
        "payment.refunded",
        payment=payment,
        amount_cents=payment.amount_cents,
        refund_id=refund_id,
    )
    audit(
        session,
        actor=admin.id,
        action="payment.refunded",
        entity_type="payment",
        entity_id=payment.id,
    )
    return payment


# Stripe Checkout sessions live at most 24 hours; after that one can no longer complete.
CHECKOUT_MAX_AGE = timedelta(hours=24)


async def close_unpaid_checkouts(session: AsyncSession, task: Task) -> None:
    """Before a hired-but-unpaid task is cancelled: refuse if money is held or a real checkout
    could still complete, otherwise expire the task's pending payments."""
    rows = (
        await session.execute(select(Payment).where(Payment.task_id == task.id).with_for_update())
    ).scalars()
    fake = get_settings().payments_provider == "fake"
    now = datetime.now(UTC)
    for payment in rows:
        if payment.status in ("held", "released"):
            raise InvalidState("this session is already paid")
        if payment.status != "pending":
            continue
        if not fake and now - payment.created_at < CHECKOUT_MAX_AGE:
            raise InvalidState(
                "a checkout for this session is still open; you can cancel once it expires"
            )
        payment.status = "expired"
        _ledger(session, "payment.expired", payment=payment, reason="task cancelled")


# --------------------------------------------------------------------------- tips

# Inside Stripe's 24-hour idempotency window, so a reused key returns the same checkout.
TIP_CHECKOUT_REUSE = timedelta(hours=23)


async def start_tip_checkout(
    session: AsyncSession,
    gateway: PaymentGateway,
    student: CurrentUser,
    task_id: uuid.UUID,
    amount_cents: int,
) -> str:
    validate_tip(amount_cents)
    # Locked so simultaneous taps queue up and all reuse one pending tip.
    task = await get_visible_task(session, student, task_id, for_update=True)
    if task.student_id != student.id:
        raise NotFound("task not found")
    if task.status != "completed" or task.hired_tutor_id is None:
        raise InvalidState("tips are available after the session is completed")
    # Tapping the same tip again reopens its checkout (same idempotency key -> same session)
    # instead of creating a new row and a new provider checkout on every tap.
    tip = (
        await session.execute(
            select(Tip)
            .where(
                Tip.task_id == task.id,
                Tip.student_id == student.id,
                Tip.amount_cents == amount_cents,
                Tip.status == "pending",
                Tip.created_at > datetime.now(UTC) - TIP_CHECKOUT_REUSE,
            )
            .order_by(Tip.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if tip is None:
        tip = Tip(
            task_id=task.id,
            student_id=student.id,
            tutor_id=task.hired_tutor_id,
            amount_cents=amount_cents,
        )
        session.add(tip)
        await session.flush()
        _ledger(session, "tip.created", tip=tip, amount_cents=amount_cents)
    checkout = await gateway.create_payment_checkout(
        amount_cents=amount_cents,
        description=f"Tip for your tutor: {task.title}",
        metadata={"kind": "tip", "tip_id": str(tip.id), "task_id": str(task.id)},
        transfer_group=f"tip_{tip.id}",
        customer_email=student.email,
        idempotency_key=f"tip:{tip.id}",
    )
    tip.checkout_session_id = checkout.id
    await session.commit()
    return checkout.url


async def _transfer_tip(
    session: AsyncSession, gateway: PaymentGateway, tip: Tip, destination: str
) -> None:
    """Tips go 100% to the tutor; Stripe processing fees are absorbed by the platform."""
    transfer = Transfer(
        tip_id=tip.id,
        tutor_id=tip.tutor_id,
        amount_cents=tip.amount_cents,
        idempotency_key=f"tip-transfer:{tip.id}",
    )
    session.add(transfer)
    await session.flush()
    transfer.provider_transfer_id = await gateway.create_transfer(
        amount_cents=tip.amount_cents,
        destination_account=destination,
        source_charge=tip.charge_id,
        transfer_group=f"tip_{tip.id}",
        idempotency_key=transfer.idempotency_key,
    )
    transfer.status = "created"
    tip.status = "transferred"
    _ledger(
        session,
        "tip.transferred",
        tip=tip,
        amount_cents=tip.amount_cents,
        transfer_id=transfer.provider_transfer_id,
    )


# --------------------------------------------------------------------------- connect


async def start_connect_onboarding(
    session: AsyncSession, gateway: PaymentGateway, tutor: CurrentUser
) -> str:
    tp = await session.get(TutorProfile, tutor.id, with_for_update=True)
    if tp is None:
        raise Forbidden("submit a tutor application first")
    onboarding = await gateway.create_connect_onboarding(
        existing_account_id=tp.stripe_account_id, email=tutor.email, user_id=str(tutor.id)
    )
    tp.stripe_account_id = onboarding.account_id
    await session.commit()
    return onboarding.url


# --------------------------------------------------------------------------- webhooks


async def process_event(session: AsyncSession, gateway: PaymentGateway, evt: dict[str, Any]) -> str:
    """Apply one verified provider event exactly once. Returns 'processed' or 'duplicate'.

    The idempotency row is inserted in the SAME transaction as the effects: if handling
    fails, both roll back and the provider's retry is processed normally.
    """
    event_id = str(evt["id"])
    etype = str(evt["type"])
    inserted = await session.execute(
        insert(ProviderEvent)
        .values(event_id=event_id, type=etype)
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(ProviderEvent.event_id)
    )
    if inserted.scalar_one_or_none() is None:
        await session.rollback()
        event(log, "webhook.duplicate", event_id=event_id, type=etype)
        return "duplicate"

    obj: dict[str, Any] = evt.get("data", {}).get("object", {})
    handler = _HANDLERS.get(etype)
    if handler is not None:
        await handler(session, gateway, obj, event_id)
    await session.commit()
    event(log, "webhook.processed", event_id=event_id, type=etype, handled=handler is not None)
    return "processed"


async def _on_checkout_completed(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    if obj.get("payment_status") != "paid":
        return  # async methods complete later via checkout.session.async_payment_succeeded
    meta: dict[str, str] = obj.get("metadata") or {}
    kind = meta.get("kind")
    if kind == "task_payment":
        payment = (
            await session.execute(
                select(Payment).where(Payment.checkout_session_id == obj["id"]).with_for_update()
            )
        ).scalar_one_or_none()
        if payment is None or payment.status != "pending":
            event(log, "webhook.payment_unmatched", logging.WARNING, session_id=obj.get("id"))
            return
        payment.payment_intent_id = obj.get("payment_intent")
        if payment.payment_intent_id:
            payment.charge_id = await gateway.resolve_charge(payment.payment_intent_id)
        payment.status = "held"
        task = await session.get(Task, payment.task_id, with_for_update=True)
        assert task is not None
        ensure_transition(task.status, "paid")
        task.status = "paid"
        student = await session.get(Profile, payment.student_id)
        await notifications.notify(
            session,
            user_id=payment.tutor_id,
            kind="payment_received",
            dedupe_key=f"payment:{payment.id}",
            params=notifications.params(
                name=student.display_name if student else "Your student",
                title=task.title,
                amount=notifications.money(payment.tutor_net_cents),
            ),
            link_path=f"/tasks/{task.id}",
        )
        _ledger(
            session,
            "payment.held",
            payment=payment,
            amount_cents=payment.amount_cents,
            provider_event_id=event_id,
        )
    elif kind == "tip":
        tip = (
            await session.execute(
                select(Tip).where(Tip.checkout_session_id == obj["id"]).with_for_update()
            )
        ).scalar_one_or_none()
        if tip is None or tip.status != "pending":
            return
        pi = obj.get("payment_intent")
        tip.charge_id = await gateway.resolve_charge(pi) if pi else None
        tip.status = "paid"
        # Tips are only possible after completion, so this is >= completion + PAYOUT_HOLD.
        tip.payout_after = datetime.now(UTC) + PAYOUT_HOLD
        _ledger(
            session,
            "tip.paid",
            tip=tip,
            amount_cents=tip.amount_cents,
            provider_event_id=event_id,
            payout_after=tip.payout_after.isoformat(),
        )
    elif kind == "subscription":
        user_id = uuid.UUID(meta["user_id"])
        await session.execute(
            insert(Subscription)
            .values(
                user_id=user_id, provider_subscription_id=obj.get("subscription"), status="active"
            )
            .on_conflict_do_update(
                index_elements=["user_id"],
                set_={
                    "provider_subscription_id": obj.get("subscription"),
                    "status": "active",
                    "updated_at": func.now(),
                },
            )
        )
        audit(
            session,
            actor=None,
            action="subscription.activated",
            entity_type="profile",
            entity_id=user_id,
        )


async def _on_checkout_expired(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    payment = (
        await session.execute(select(Payment).where(Payment.checkout_session_id == obj["id"]))
    ).scalar_one_or_none()
    if payment is not None and payment.status == "pending":
        payment.status = "expired"
        _ledger(session, "payment.expired", payment=payment, provider_event_id=event_id)


async def _on_subscription_changed(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    sub = (
        await session.execute(
            select(Subscription).where(Subscription.provider_subscription_id == obj["id"])
        )
    ).scalar_one_or_none()
    if sub is None:
        return
    sub.status = str(obj.get("status", "canceled"))
    period_end = obj.get("current_period_end") or (
        (obj.get("items", {}).get("data") or [{}])[0].get("current_period_end")
    )
    if period_end:
        sub.current_period_end = datetime.fromtimestamp(int(period_end), UTC)


async def _on_charge_refunded(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    payment = (
        await session.execute(select(Payment).where(Payment.charge_id == obj["id"]))
    ).scalar_one_or_none()
    if payment is None:
        return
    # Stripe sends charge.refunded for partial refunds too; only `refunded: true` means the
    # whole charge went back. A partial refund, or one after the tutor was paid, is recorded
    # for an admin to review instead of silently closing (or ignoring) the session.
    full = obj.get("refunded", True) is not False
    if not full or payment.status != "held":
        if payment.status in ("held", "released"):
            _ledger(
                session,
                "payment.refunded_externally_needs_review",
                payment=payment,
                amount_cents=obj.get("amount_refunded"),
                provider_event_id=event_id,
                full=full,
                payment_status=payment.status,
            )
            audit(
                session,
                actor=None,
                action="payment.refund_needs_review",
                entity_type="payment",
                entity_id=payment.id,
                metadata={"full": full, "amount_refunded": obj.get("amount_refunded")},
            )
        return
    if payment.status == "held":
        payment.status = "refunded"
        _ledger(session, "payment.refunded", payment=payment, provider_event_id=event_id)
        task = await session.get(Task, payment.task_id, with_for_update=True)
        if task is not None and task.status in ("paid", "delivered", "disputed", "completed"):
            if task.status != "completed":
                task.status = "refunded"
            await session.execute(
                update(Dispute)
                .where(Dispute.task_id == task.id, Dispute.status == "open")
                .values(
                    status="resolved_refund",
                    resolution_note="Refunded outside the app",
                    resolved_at=func.now(),
                )
            )
            audit(
                session,
                actor=None,
                action="payment.refunded_externally",
                entity_type="task",
                entity_id=task.id,
            )


async def _on_account_updated(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    tp = (
        await session.execute(
            select(TutorProfile).where(TutorProfile.stripe_account_id == obj["id"])
        )
    ).scalar_one_or_none()
    if tp is None:
        return
    caps = obj.get("capabilities") or {}
    was_enabled = tp.payouts_enabled
    tp.payouts_enabled = caps.get("transfers") == "active"
    if tp.payouts_enabled and not was_enabled:
        await _pay_out_queued(session, gateway, tp.user_id)


async def _pay_out_queued(
    session: AsyncSession, gateway: PaymentGateway, tutor_id: uuid.UUID
) -> None:
    """Payouts whose hold has passed but that waited for the tutor's payout account."""
    await _pay_out_due(session, gateway, tutor_id=tutor_id)


def _frozen_tasks() -> Any:
    """Tasks with a chargeback on the session payment or on a tip: nothing more is paid out."""
    return union(
        select(Payment.task_id).where(Payment.disputed_at.is_not(None)),
        select(Tip.task_id).where(Tip.disputed_at.is_not(None)),
    )


async def _pay_out_due(
    session: AsyncSession,
    gateway: PaymentGateway,
    *,
    tutor_id: uuid.UUID | None = None,
    limit: int = 100,
) -> int:
    """Transfer released payments and paid tips whose hold has passed, to tutors whose account
    is active and payout-ready, for tasks with no chargeback. Returns how many were sent."""
    now = datetime.now(UTC)
    ready = (
        select(TutorProfile.user_id, TutorProfile.stripe_account_id)
        .join(Profile, Profile.id == TutorProfile.user_id)
        .where(
            TutorProfile.payouts_enabled.is_(True),
            TutorProfile.stripe_account_id.is_not(None),
            Profile.is_active.is_(True),
        )
    )
    if tutor_id is not None:
        ready = ready.where(TutorProfile.user_id == tutor_id)
    accounts: dict[uuid.UUID, str] = {
        uid: str(acct) for uid, acct in (await session.execute(ready)).all()
    }
    if not accounts:
        return 0
    sent = 0
    due_payments = (
        await session.execute(
            select(Payment)
            .where(
                Payment.status == "released",
                Payment.payout_after <= now,
                Payment.disputed_at.is_(None),
                Payment.tutor_id.in_(accounts.keys()),
                Payment.task_id.not_in(_frozen_tasks()),
                ~select(Transfer.id).where(Transfer.payment_id == Payment.id).exists(),
            )
            .order_by(Payment.payout_after)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).scalars()
    for payment in list(due_payments):
        await _transfer_payment(session, gateway, payment, accounts[payment.tutor_id])
        sent += 1
    due_tips = (
        await session.execute(
            select(Tip)
            .where(
                Tip.status == "paid",
                Tip.payout_after <= now,
                Tip.disputed_at.is_(None),
                Tip.tutor_id.in_(accounts.keys()),
                Tip.task_id.not_in(_frozen_tasks()),
            )
            .order_by(Tip.payout_after)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).scalars()
    for tip in list(due_tips):
        await _transfer_tip(session, gateway, tip, accounts[tip.tutor_id])
        sent += 1
    return sent


async def pay_out_due(session: AsyncSession, gateway: PaymentGateway) -> dict[str, int]:
    """Cron step: send every payout whose chargeback hold has passed."""
    sent = await _pay_out_due(session, gateway)
    await session.commit()
    return {"payouts": sent}


# --------------------------------------------------------------------------- chargebacks


async def _disputed_charge(
    session: AsyncSession, charge_id: str | None
) -> tuple[Payment | None, Tip | None]:
    if not charge_id:
        return None, None
    payment = (
        await session.execute(
            select(Payment).where(Payment.charge_id == charge_id).with_for_update()
        )
    ).scalar_one_or_none()
    if payment is not None:
        return payment, None
    tip = (
        await session.execute(select(Tip).where(Tip.charge_id == charge_id).with_for_update())
    ).scalar_one_or_none()
    return None, tip


async def _alert_admins(
    session: AsyncSession, *, key: str, task_id: uuid.UUID, amount_cents: int | None
) -> None:
    task = await session.get(Task, task_id)
    admins = (
        await session.execute(
            select(Profile.id).where(Profile.role == "admin", Profile.is_active.is_(True))
        )
    ).scalars()
    for admin_id in list(admins):
        await notifications.notify(
            session,
            user_id=admin_id,
            kind="chargeback",
            dedupe_key=f"{key}:{admin_id}",
            params=notifications.params(
                name="A cardholder",
                title=task.title if task else "a session",
                amount=notifications.money(amount_cents or 0),
            ),
            link_path="/admin",
        )


async def _on_dispute_created(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    payment, tip = await _disputed_charge(session, obj.get("charge"))
    if payment is None and tip is None:
        event(log, "webhook.dispute_unmatched", logging.WARNING, dispute_id=obj.get("id"))
        return
    dispute_id = str(obj.get("id"))
    what = "payment" if payment is not None else "tip"
    now = datetime.now(UTC)
    if payment is not None:
        payment.disputed_at = now
        task_id, owner = payment.task_id, Transfer.payment_id == payment.id
        target_id = payment.id
    else:
        assert tip is not None
        tip.disputed_at = now
        task_id, owner = tip.task_id, Transfer.tip_id == tip.id
        target_id = tip.id
    _ledger(
        session,
        f"{what}.disputed",
        payment=payment,
        tip=tip,
        amount_cents=obj.get("amount"),
        provider_event_id=event_id,
        dispute_id=dispute_id,
        reason=obj.get("reason"),
    )
    transfer = (
        await session.execute(
            select(Transfer).where(owner, Transfer.status == "created").with_for_update()
        )
    ).scalar_one_or_none()
    reversal = "none"
    if transfer is not None and transfer.provider_transfer_id:
        try:
            reversal_id = await gateway.reverse_transfer(
                transfer_id=transfer.provider_transfer_id,
                idempotency_key=f"dispute-reversal:{transfer.id}",
            )
        except ProviderError as exc:
            # E.g. the tutor's balance is already paid out: an admin follows up by hand.
            reversal = "failed"
            _ledger(
                session,
                "transfer.reversal_failed",
                payment=payment,
                tip=tip,
                amount_cents=transfer.amount_cents,
                provider_event_id=event_id,
                transfer_id=transfer.provider_transfer_id,
                error=str(exc)[:200],
            )
        else:
            reversal = "reversed"
            transfer.status = "reversed"
            _ledger(
                session,
                "transfer.reversed",
                payment=payment,
                tip=tip,
                amount_cents=transfer.amount_cents,
                provider_event_id=event_id,
                transfer_id=transfer.provider_transfer_id,
                reversal_id=reversal_id,
            )
    audit(
        session,
        actor=None,
        action=f"{what}.disputed",
        entity_type=what,
        entity_id=target_id,
        metadata={"dispute_id": dispute_id, "reversal": reversal},
    )
    await _alert_admins(
        session,
        key=f"chargeback:{dispute_id}:opened",
        task_id=task_id,
        amount_cents=obj.get("amount"),
    )


async def _on_dispute_closed(
    session: AsyncSession, gateway: PaymentGateway, obj: dict[str, Any], event_id: str
) -> None:
    payment, tip = await _disputed_charge(session, obj.get("charge"))
    target = payment if payment is not None else tip
    if target is None:
        return
    outcome = str(obj.get("status"))
    what = "payment" if payment is not None else "tip"
    won = outcome in ("won", "warning_closed")
    if won:
        # Payouts for the task resume on the next cron run. A transfer reversed when the
        # dispute opened is NOT re-sent automatically: the admin alert covers that.
        target.disputed_at = None
    _ledger(
        session,
        f"{what}.dispute_{'won' if won else 'lost'}",
        payment=payment,
        tip=tip,
        amount_cents=obj.get("amount"),
        provider_event_id=event_id,
        dispute_id=obj.get("id"),
        status=outcome,
    )
    audit(
        session,
        actor=None,
        action=f"{what}.dispute_closed",
        entity_type=what,
        entity_id=target.id,
        metadata={"dispute_id": obj.get("id"), "status": outcome},
    )
    await _alert_admins(
        session,
        key=f"chargeback:{obj.get('id')}:closed",
        task_id=target.task_id,
        amount_cents=obj.get("amount"),
    )


_HANDLERS = {
    "checkout.session.completed": _on_checkout_completed,
    "checkout.session.async_payment_succeeded": _on_checkout_completed,
    "checkout.session.expired": _on_checkout_expired,
    "customer.subscription.updated": _on_subscription_changed,
    "customer.subscription.deleted": _on_subscription_changed,
    "charge.refunded": _on_charge_refunded,
    "account.updated": _on_account_updated,
    "charge.dispute.created": _on_dispute_created,
    "charge.dispute.closed": _on_dispute_closed,
}
