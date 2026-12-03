"""Admin user management: search, admin rights, and account-help emails.

Emails come from public.user_email() (a SECURITY DEFINER read; app roles cannot read the
auth schema). Reset/confirmation emails go through Supabase Auth with the server secret;
links and tokens are never returned to the admin. Every change writes an audit_logs row.
"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import get_settings
from app.core.errors import Forbidden, InvalidState, NotFound, ProviderError, TooMany
from app.core.http import http_client
from app.models.entities import AuditLog, Payment, Profile, Task, Transfer, TutorProfile
from app.services.audit import audit

PAGE_MAX = 50
EMAILS_PER_HOUR = 3
DEMO_DOMAIN = "@demo.gsht"
ACTIVE_TASK = ("open", "hired", "paid", "delivered", "disputed")


@dataclass
class UserRow:
    profile: Profile
    email: str | None
    email_confirmed: bool | None


def _client() -> httpx.AsyncClient:
    return http_client(timeout=10)


def _headers() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


async def email_of(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    email = await session.scalar(text("select public.user_email(:id)"), {"id": user_id})
    return str(email) if email is not None else None


async def _confirmed(c: httpx.AsyncClient, user_id: uuid.UUID) -> bool | None:
    """Whether Supabase Auth has confirmed this address; None when it can't be read."""
    s = get_settings()
    try:
        r = await c.get(
            f"{s.supabase_url.rstrip('/')}/auth/v1/admin/users/{user_id}", headers=_headers()
        )
        if r.status_code != 200:
            return None
        return bool(r.json().get("email_confirmed_at"))
    except (httpx.HTTPError, ValueError):
        return None


async def search_users(session: AsyncSession, q: str, limit: int) -> list[UserRow]:
    stmt = select(Profile).order_by(Profile.created_at.desc()).limit(min(limit, PAGE_MAX))
    term = q.strip()
    if term:
        like = f"%{term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')}%"
        stmt = stmt.where(
            or_(
                Profile.display_name.ilike(like),
                func.public.user_email(Profile.id).ilike(like),
            )
        )
    profiles = list((await session.execute(stmt)).scalars())
    emails = [await email_of(session, p.id) for p in profiles]
    confirmed: list[bool | None] = [None] * len(profiles)
    if get_settings().supabase_secret_key and profiles:
        async with _client() as c:
            confirmed = list(await asyncio.gather(*(_confirmed(c, p.id) for p in profiles)))
    return [UserRow(p, e, ok) for p, e, ok in zip(profiles, emails, confirmed, strict=True)]


async def _target(session: AsyncSession, user_id: uuid.UUID) -> tuple[Profile, str | None]:
    profile = await session.get(Profile, user_id, with_for_update=True)
    if profile is None:
        raise NotFound("user not found")
    email = await email_of(session, user_id)
    if email and email.strip().lower().endswith(DEMO_DOMAIN):
        raise Forbidden("demo accounts can't be changed")
    return profile, email


async def _active_admins(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count()).where(Profile.role == "admin", Profile.is_active.is_(True))
        )
        or 0
    )


async def make_admin(session: AsyncSession, admin: CurrentUser, user_id: uuid.UUID) -> UserRow:
    profile, email = await _target(session, user_id)
    if profile.role == "admin":
        raise InvalidState("this user is already an admin")
    if not profile.is_active:
        raise InvalidState("reactivate this account before making it an admin")
    if profile.role == "tutor":
        open_work = await session.scalar(
            select(func.count()).where(Task.hired_tutor_id == user_id, Task.status.in_(ACTIVE_TASK))
        )
        pending = await session.scalar(
            select(func.count()).where(Payment.tutor_id == user_id, Payment.status == "held")
        ) or await session.scalar(
            select(func.count()).where(Transfer.tutor_id == user_id, Transfer.status == "pending")
        )
        if open_work or pending:
            raise InvalidState(
                "this tutor still has open sessions or pending payouts; "
                "finish those before making them an admin"
            )
    if profile.role == "student":
        active = await session.scalar(
            select(func.count()).where(Task.student_id == user_id, Task.status.in_(ACTIVE_TASK))
        )
        if active:
            raise InvalidState(
                "this student still has active requests; finish or cancel them first"
            )
    before = profile.role
    profile.role = "admin"
    audit(
        session,
        actor=admin.id,
        action="user.made_admin",
        entity_type="profile",
        entity_id=user_id,
        metadata={"before": before, "after": "admin"},
    )
    await session.commit()
    return UserRow(profile, email, None)


async def remove_admin(session: AsyncSession, admin: CurrentUser, user_id: uuid.UUID) -> UserRow:
    profile, email = await _target(session, user_id)
    if profile.role != "admin":
        raise InvalidState("this user is not an admin")
    # Lock every admin row so two removals can't race past the last-admin check.
    await session.execute(select(Profile.id).where(Profile.role == "admin").with_for_update())
    if profile.is_active and await _active_admins(session) <= 1:
        raise Forbidden("you can't remove the last active admin")
    has_tutor = await session.get(TutorProfile, user_id) is not None
    after = "tutor" if has_tutor else "student"
    profile.role = after
    audit(
        session,
        actor=admin.id,
        action="user.removed_admin",
        entity_type="profile",
        entity_id=user_id,
        metadata={"before": "admin", "after": after, "self": user_id == admin.id},
    )
    await session.commit()
    return UserRow(profile, email, None)


async def send_auth_email(
    session: AsyncSession, admin: CurrentUser, user_id: uuid.UUID, kind: str
) -> None:
    """kind: 'password_reset' or 'confirmation'. Rate limited per target user."""
    _, email = await _target(session, user_id)
    if not email:
        raise InvalidState("this account has no email address")
    action = f"user.{kind}_sent"
    since = datetime.now(UTC) - timedelta(hours=1)
    sent = await session.scalar(
        select(func.count()).where(
            AuditLog.action == action,
            AuditLog.entity_id == str(user_id),
            AuditLog.created_at >= since,
        )
    )
    if (sent or 0) >= EMAILS_PER_HOUR:
        raise TooMany("this email was sent 3 times in the last hour; try again later")
    s = get_settings()
    base = f"{s.supabase_url.rstrip('/')}/auth/v1"
    if kind == "password_reset":
        url, body = f"{base}/recover", {"email": email}
        params = {"redirect_to": f"{s.web_base_url.rstrip('/')}/reset-password"}
    else:
        url, body, params = f"{base}/resend", {"type": "signup", "email": email}, {}
    try:
        async with _client() as c:
            r = await c.post(url, headers=_headers(), json=body, params=params)
    except httpx.HTTPError as e:
        raise ProviderError("the email service could not be reached") from e
    if r.status_code >= 400:
        raise ProviderError("the email service refused the request")
    audit(session, actor=admin.id, action=action, entity_type="profile", entity_id=user_id)
    await session.commit()
