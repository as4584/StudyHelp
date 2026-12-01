"""Email preferences, one-click unsubscribe links and the scheduled delivery endpoint."""

import hmac
import uuid

from fastapi import APIRouter, Header, HTTPException, status

from app.api.dependencies import SessionDep, UserDep
from app.core.config import get_settings
from app.core.errors import InvalidState
from app.models.entities import Profile
from app.providers.storage import get_storage
from app.providers.video import get_video_provider
from app.routers.payments import GatewayDep
from app.schemas.api import (
    NotificationPrefOut,
    NotificationPrefsIn,
    NotificationPrefsOut,
    UnsubscribeIn,
    UnsubscribeOut,
)
from app.services import notifications, payments, recordings

router = APIRouter(tags=["notifications"])


async def _prefs(session: SessionDep, user_id: uuid.UUID, role: str) -> NotificationPrefsOut:
    off = await notifications.disabled_kinds(session, user_id)
    every = notifications.ALL in off
    return NotificationPrefsOut(
        items=[
            NotificationPrefOut(kind=k, enabled=not every and k not in off)
            for k in notifications.kinds_for(role)
        ]
    )


@router.get("/me/notifications", response_model=NotificationPrefsOut)
async def get_preferences(user: UserDep, session: SessionDep) -> NotificationPrefsOut:
    return await _prefs(session, user.id, user.role)


@router.put("/me/notifications", response_model=NotificationPrefsOut)
async def set_preferences(
    body: NotificationPrefsIn, user: UserDep, session: SessionDep
) -> NotificationPrefsOut:
    off = await notifications.disabled_kinds(session, user.id)
    if notifications.ALL in off:
        # Coming back after "unsubscribe from everything": start from all-off, per kind.
        off = (off - {notifications.ALL}) | set(notifications.kinds_for(user.role))
    for kind, enabled in body.enabled.items():
        if enabled:
            off.discard(kind)
        else:
            off.add(kind)
    await notifications.set_disabled(session, user.id, off)
    await session.commit()
    return await _prefs(session, user.id, user.role)


@router.post("/notifications/unsubscribe", response_model=UnsubscribeOut)
async def unsubscribe(body: UnsubscribeIn, session: SessionDep) -> UnsubscribeOut:
    """No sign-in needed: the signed token in the email is the proof."""
    parsed = notifications.read_token(body.token)
    if parsed is None or await session.get(Profile, parsed[0]) is None:
        raise InvalidState("This unsubscribe link isn't valid. Sign in to change your emails.")
    user_id, kind = parsed
    off = await notifications.disabled_kinds(session, user_id)
    await notifications.set_disabled(session, user_id, off | {kind})
    await session.commit()
    return UnsubscribeOut(kind=kind)


@router.api_route("/internal/cron/notifications", methods=["GET", "POST"], include_in_schema=False)
async def cron_deliver(
    session: SessionDep, gateway: GatewayDep, authorization: str = Header(default="")
) -> dict[str, int]:
    """Sends delayed chat emails, retries failed sends, and makes the tutor payouts whose
    chargeback hold has passed. The scheduler calls it with `Authorization: Bearer
    <CRON_SECRET>`; without a configured secret it does not exist."""
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    paid = await payments.pay_out_due(session, gateway)
    out = {**await notifications.deliver_due(limit=200), **paid}
    # Same schedule: finish recordings whose webhook was missed, then apply retention.
    out["recordings_reconciled"] = await recordings.reconcile(get_video_provider())
    out["recordings_deleted"] = await recordings.purge_expired(get_storage())
    return out
