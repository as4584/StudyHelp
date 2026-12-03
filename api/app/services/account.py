"""Self-service account data: download everything about yourself, or delete your account.

Export returns only the caller's own records (and the parts of shared records they wrote).
Deletion anonymizes the profile and removes personal files, but keeps the payment/transfer
ledgers and audit logs, which must survive for legal and tax reasons.
"""

import logging
import time
import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import get_settings
from app.core.errors import Forbidden, InvalidState, ProviderError
from app.core.http import http_client
from app.models.entities import (
    Bid,
    GuardianLink,
    Message,
    NotificationPreference,
    Payment,
    PolicyAcceptance,
    Profile,
    Review,
    Task,
    TaskFile,
    Tip,
    TutorDocument,
    TutorProfile,
)
from app.providers.storage import StorageProvider
from app.services.audit import audit
from app.services.demo import DEMO_EMAILS

log = logging.getLogger("account")

TASK_BUCKET = "task-files"
TUTOR_BUCKET = "tutor-documents"
# A task in one of these has money or a tutor committed to it; the account must wait.
BUSY_TASK = ("hired", "paid", "delivered", "disputed")
BUSY_PAYMENT = ("held", "disputed")
# Deleting needs a sign-in (password re-entry) within this many seconds.
REAUTH_SECONDS = 600


def _plain(v: Any) -> Any:
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, datetime | date):
        return v.isoformat()
    return v


def _row(obj: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {f: _plain(getattr(obj, f)) for f in fields}


async def export(session: AsyncSession, user: CurrentUser) -> dict[str, Any]:
    uid = user.id
    p = user.profile

    async def rows(stmt: Any) -> list[Any]:
        return list((await session.execute(stmt)).scalars())

    tutor = await session.get(TutorProfile, uid)
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "profile": {
            **_row(
                p,
                (
                    "id",
                    "role",
                    "display_name",
                    "preferred_language",
                    "time_zone",
                    "date_of_birth",
                    "guardian_name",
                    "guardian_email",
                    "guardian_consent_status",
                    "created_at",
                ),
            ),
            "email": user.email,
            "avatar_url": p.avatar_url,
        },
        "tutor_profile": _row(
            tutor,
            ("bio", "subjects", "levels", "hourly_rate_cents", "years_experience", "status"),
        )
        if tutor
        else None,
        "policy_acceptances": [
            _row(
                a, ("policy", "policy_version", "accepted_by", "full_name", "email", "accepted_at")
            )
            for a in await rows(select(PolicyAcceptance).where(PolicyAcceptance.user_id == uid))
        ],
        "tasks": [
            _row(
                t,
                (
                    "id",
                    "subject",
                    "title",
                    "description",
                    "budget_cents",
                    "language",
                    "level",
                    "status",
                    "delivery_note",
                    "created_at",
                ),
            )
            for t in await rows(
                select(Task).where(Task.student_id == uid).order_by(Task.created_at)
            )
        ],
        "bids": [
            _row(b, ("id", "task_id", "amount_cents", "message", "status", "created_at"))
            for b in await rows(select(Bid).where(Bid.tutor_id == uid).order_by(Bid.created_at))
        ],
        "messages_sent": [
            _row(m, ("id", "conversation_id", "body", "source_language", "created_at"))
            for m in await rows(
                select(Message).where(Message.sender_id == uid).order_by(Message.created_at)
            )
        ],
        "payments": [
            _row(
                x,
                (
                    "id",
                    "task_id",
                    "amount_cents",
                    "platform_fee_cents",
                    "tutor_net_cents",
                    "currency",
                    "status",
                    "created_at",
                ),
            )
            for x in await rows(
                select(Payment)
                .where(or_(Payment.student_id == uid, Payment.tutor_id == uid))
                .order_by(Payment.created_at)
            )
        ],
        "tips": [
            _row(x, ("id", "task_id", "amount_cents", "status", "created_at"))
            for x in await rows(select(Tip).where(or_(Tip.student_id == uid, Tip.tutor_id == uid)))
        ],
        "reviews_written": [
            _row(r, ("task_id", "rating", "comment", "created_at"))
            for r in await rows(select(Review).where(Review.student_id == uid))
        ],
        "reviews_received": [
            _row(r, ("task_id", "rating", "comment", "created_at"))
            for r in await rows(
                select(Review).where(Review.tutor_id == uid, Review.hidden_at.is_(None))
            )
        ],
        "guardians": [
            _row(g, ("guardian_email", "status", "created_at"))
            for g in await rows(select(GuardianLink).where(GuardianLink.student_id == uid))
        ],
        "email_settings_off": (
            pref.disabled if (pref := await session.get(NotificationPreference, uid)) else []
        ),
        "files_uploaded": [
            _row(f, ("task_id", "kind", "filename", "created_at"))
            for f in await rows(select(TaskFile).where(TaskFile.uploader_id == uid))
        ]
        + [
            _row(d, ("kind", "filename", "created_at"))
            for d in await rows(select(TutorDocument).where(TutorDocument.tutor_id == uid))
        ],
    }


def recently_signed_in(raw_claims: dict[str, Any], now: float | None = None) -> bool:
    """Supabase records each sign-in in the token's `amr`; a refresh keeps the old time."""
    now = time.time() if now is None else now
    stamps = [
        int(a.get("timestamp", 0))
        for a in raw_claims.get("amr") or []
        if isinstance(a, dict) and isinstance(a.get("timestamp"), int | float)
    ]
    return bool(stamps) and now - max(stamps) <= REAUTH_SECONDS


async def delete_auth_user(user_id: uuid.UUID) -> None:
    """Soft-delete the Supabase sign-in: it can no longer sign in and its email is freed,
    while the auth row (which the profile references) stays, so ledgers keep their links."""
    s = get_settings()
    headers = {"apikey": s.supabase_secret_key, "Authorization": f"Bearer {s.supabase_secret_key}"}
    try:
        async with http_client(timeout=15) as c:
            r = await c.request(
                "DELETE",
                f"{s.supabase_url.rstrip('/')}/auth/v1/admin/users/{user_id}",
                headers=headers,
                json={"should_soft_delete": True},
            )
    except httpx.HTTPError as exc:
        raise ProviderError("Couldn't reach sign-in service. Please try again.") from exc
    if r.status_code >= 400 and r.status_code != 404:
        raise ProviderError(f"Couldn't delete the sign-in ({r.status_code}). Please try again.")


async def delete_account(
    session: AsyncSession,
    storage: StorageProvider,
    user: CurrentUser,
    raw_claims: dict[str, Any],
) -> None:
    uid = user.id
    if not recently_signed_in(raw_claims):
        raise Forbidden("Please enter your password again before deleting your account.")
    if get_settings().environment == "demo" and (user.email or "").lower() in DEMO_EMAILS:
        raise Forbidden("Demo accounts can't be deleted, so the demo stays usable for everyone.")
    profile = await session.get(Profile, uid, with_for_update=True)
    assert profile is not None
    if profile.role == "admin":
        others = await session.scalar(
            select(Profile.id)
            .where(Profile.role == "admin", Profile.is_active, Profile.id != uid)
            .limit(1)
        )
        if others is None:
            raise Forbidden("You're the last admin. Make someone else an admin first.")
    busy = await session.scalar(
        select(Task.id)
        .where(
            or_(Task.student_id == uid, Task.hired_tutor_id == uid),
            Task.status.in_(BUSY_TASK),
        )
        .limit(1)
    )
    if busy is not None:
        raise InvalidState(
            "You have a session in progress. Finish it, or cancel it, before deleting your account."
        )
    held = await session.scalar(
        select(Payment.id)
        .where(
            or_(Payment.student_id == uid, Payment.tutor_id == uid),
            Payment.status.in_(BUSY_PAYMENT),
        )
        .limit(1)
    )
    if held is not None:
        raise InvalidState(
            "A payment of yours is still being held or disputed. Wait until it is settled."
        )

    files = [
        (TASK_BUCKET, p)
        for p in (
            await session.scalars(select(TaskFile.storage_path).where(TaskFile.uploader_id == uid))
        )
    ] + [
        (TUTOR_BUCKET, p)
        for p in (
            await session.scalars(
                select(TutorDocument.storage_path).where(TutorDocument.tutor_id == uid)
            )
        )
    ]
    await session.execute(delete(TaskFile).where(TaskFile.uploader_id == uid))
    await session.execute(delete(TutorDocument).where(TutorDocument.tutor_id == uid))
    await session.execute(
        delete(GuardianLink).where(
            or_(GuardianLink.student_id == uid, GuardianLink.guardian_id == uid)
        )
    )
    # Nothing of theirs stays open for others to act on.
    await session.execute(
        update(Task).where(Task.student_id == uid, Task.status == "open").values(status="cancelled")
    )
    await session.execute(
        update(Bid).where(Bid.tutor_id == uid, Bid.status == "pending").values(status="rejected")
    )
    profile.display_name = "Deleted user"
    profile.avatar_url = None
    profile.date_of_birth = None
    profile.guardian_name = None
    profile.guardian_email = None
    profile.guardian_consent_status = None
    profile.time_zone = None
    profile.is_active = False
    audit(
        session,
        actor=uid,
        action="account.deleted",
        entity_type="profile",
        entity_id=uid,
        metadata={"role": profile.role, "files_removed": len(files)},
    )
    await session.flush()
    await delete_auth_user(uid)  # fails -> nothing above is committed
    await session.commit()
    for bucket in (TASK_BUCKET, TUTOR_BUCKET):
        paths = [p for b, p in files if b == bucket]
        try:
            await storage.delete(bucket, paths)
        except ProviderError:  # the rows are gone; orphans are unreachable and logged
            log.warning("account %s: %d %s files not removed", uid, len(paths), bucket)
