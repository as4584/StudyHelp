"""Session recording: LiveKit Egress writes one mixed audio+video MP4 per call to a private
S3-compatible bucket; this module tracks it, gates joining on the recording notice, hands out
5-minute signed links to the people entitled to watch, and deletes recordings after retention.

Everything here is a no-op unless `settings.recording_active` (RECORDING_ENABLED plus every
RECORDING_S3_* value): then no notice is required, nothing is started and the UI shows nothing.

Who may watch: the task's student, its hired tutor, a guardian whose link to the student is
active (accepted from the guardian's own signed-in account with the invited, confirmed email),
and admins. Anyone else gets 404, the same as for a task that does not exist.
"""

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.core.errors import DomainError, NotFound, ProviderError
from app.models.entities import (
    Dispute,
    GuardianLink,
    RecordingConsent,
    SessionRecording,
    Task,
)
from app.observability.logging import event
from app.providers.storage import StorageProvider
from app.providers.video import EgressInfo, S3Target, VideoError, VideoProvider
from app.services.audit import audit

log = logging.getLogger("recordings")

# Bump when the notice wording changes: everyone acknowledges the new text before joining.
NOTICE_VERSION = "2026-11-30"
OPEN = ("starting", "active", "stopping")
LINK_TTL_S = 300  # signed playback links live 5 minutes
STALE_AFTER = timedelta(minutes=15)  # poll egress state when no webhook arrived this long


class RecordingConsentRequired(DomainError):
    status_code = 409
    code = "recording_consent_required"


def active(settings: Settings | None = None) -> bool:
    return (settings or get_settings()).recording_active


def _s3(s: Settings) -> S3Target:
    return S3Target(
        endpoint=s.recording_s3_endpoint,
        region=s.recording_s3_region,
        access_key=s.recording_s3_access_key,
        secret=s.recording_s3_secret,
        bucket=s.recording_s3_bucket,
    )


# ------------------------------------------------------------------ notice / consent
async def has_consent(session: AsyncSession, task_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    stmt = select(
        exists().where(
            RecordingConsent.task_id == task_id,
            RecordingConsent.user_id == user_id,
            RecordingConsent.notice_version == NOTICE_VERSION,
        )
    )
    return bool((await session.execute(stmt)).scalar())


async def require_consent(session: AsyncSession, task_id: uuid.UUID, user_id: uuid.UUID) -> None:
    if active() and not await has_consent(session, task_id, user_id):
        raise RecordingConsentRequired(
            "This session is recorded for safety and dispute resolution. "
            "Acknowledge the recording notice to join."
        )


async def acknowledge(session: AsyncSession, user: CurrentUser, task_id: uuid.UUID) -> None:
    """Log that this participant acknowledged the notice (user id + time), once per version."""
    stmt = (
        insert(RecordingConsent)
        .values(task_id=task_id, user_id=user.id, notice_version=NOTICE_VERSION)
        .on_conflict_do_nothing()
        .returning(RecordingConsent.task_id)
    )
    if (await session.execute(stmt)).scalar_one_or_none() is not None:
        audit(
            session,
            actor=user.id,
            action="recording.notice_acknowledged",
            entity_type="task",
            entity_id=task_id,
            metadata={"notice_version": NOTICE_VERSION},
        )


# ------------------------------------------------------------------ egress lifecycle
async def is_recording(session: AsyncSession, room: str) -> bool:
    stmt = select(
        exists().where(SessionRecording.room_name == room, SessionRecording.status == "active")
    )
    return bool((await session.execute(stmt)).scalar())


async def start_if_needed(
    session: AsyncSession, provider: VideoProvider, task_id: uuid.UUID, room: str
) -> bool:
    """Start one room-composite egress for this room unless one is already running.
    Returns whether the room is being recorded."""
    s = get_settings()
    if not s.recording_active:
        return False
    # The task row lock serializes two joins racing to start the egress.
    await session.execute(select(Task.id).where(Task.id == task_id).with_for_update())
    running = (
        await session.execute(
            select(SessionRecording).where(
                SessionRecording.room_name == room, SessionRecording.status.in_(OPEN)
            )
        )
    ).scalar_one_or_none()
    if running is not None:
        await session.commit()
        return running.status == "active"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    rec = SessionRecording(
        task_id=task_id,
        room_name=room,
        status="starting",
        storage_path=f"{task_id}/{stamp}-{secrets.token_hex(6)}.mp4",
    )
    session.add(rec)
    await session.commit()  # never hold the row lock across the network call
    try:
        info = await provider.start_recording(room, rec.storage_path, _s3(s))
    except VideoError as exc:
        rec.status, rec.error, rec.ended_at = "failed", str(exc)[:500], datetime.now(UTC)
        await session.commit()
        event(log, "recording.start_failed", logging.WARNING, task_id=str(task_id), error=str(exc))
        return False
    rec.egress_id, rec.status = info.egress_id, "active"
    await session.commit()
    event(log, "recording.started", task_id=str(task_id), egress_id=info.egress_id)
    return True


async def stop_for_room(session: AsyncSession, provider: VideoProvider, room: str) -> None:
    rows = (
        (
            await session.execute(
                select(SessionRecording).where(
                    SessionRecording.room_name == room,
                    SessionRecording.status.in_(("starting", "active")),
                )
            )
        )
        .scalars()
        .all()
    )
    for rec in rows:
        rec.status = "stopping"
    await session.commit()
    for rec in rows:
        if rec.egress_id is None:
            continue
        try:
            await provider.stop_recording(rec.egress_id)
        except VideoError as exc:
            # Closing the room ends the egress anyway; the webhook or the cron records the end.
            event(
                log,
                "recording.stop_failed",
                logging.WARNING,
                egress_id=rec.egress_id,
                error=str(exc),
            )


async def apply_egress(session: AsyncSession, info: EgressInfo) -> bool:
    """Mirror LiveKit's egress state onto our row. Returns whether a row matched."""
    rec = (
        await session.execute(
            select(SessionRecording)
            .where(SessionRecording.egress_id == info.egress_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if rec is None or rec.status not in OPEN:
        return False
    if info.finished:
        rec.status = "complete" if info.succeeded else "failed"
        rec.ended_at = datetime.now(UTC)
        rec.duration_s, rec.size_bytes = info.duration_s, info.size_bytes
        rec.error = info.error[:500] or None
    elif info.status == "EGRESS_ACTIVE" and rec.status == "starting":
        rec.status = "active"
    rec.updated_at = datetime.now(UTC)  # touched: the poller waits STALE_AFTER again
    await session.commit()
    return True


# ------------------------------------------------------------------ access
async def task_for_viewer(session: AsyncSession, user: CurrentUser, task_id: uuid.UUID) -> Task:
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFound("task not found")
    if user.role == "admin" or user.id in (task.student_id, task.hired_tutor_id):
        return task
    if user.role == "guardian":
        linked = await session.execute(
            select(
                exists().where(
                    GuardianLink.student_id == task.student_id,
                    GuardianLink.guardian_id == user.id,
                    GuardianLink.status == "active",
                )
            )
        )
        if linked.scalar():
            return task
    raise NotFound("task not found")


async def list_for(
    session: AsyncSession, user: CurrentUser, task_id: uuid.UUID
) -> list[SessionRecording]:
    task = await task_for_viewer(session, user, task_id)
    stmt = (
        select(SessionRecording)
        .where(SessionRecording.task_id == task.id, SessionRecording.status != "deleted")
        .order_by(SessionRecording.started_at.desc())
    )
    return list((await session.execute(stmt)).scalars())


async def signed_url(
    session: AsyncSession,
    storage: StorageProvider,
    user: CurrentUser,
    task_id: uuid.UUID,
    recording_id: uuid.UUID,
) -> tuple[str, datetime]:
    task = await task_for_viewer(session, user, task_id)
    rec = await session.get(SessionRecording, recording_id)
    if rec is None or rec.task_id != task.id or rec.status != "complete":
        raise NotFound("recording not found")
    url = await storage.signed_download(
        get_settings().recording_s3_bucket, rec.storage_path, expires_in=LINK_TTL_S
    )
    audit(
        session,
        actor=user.id,
        action="recording.viewed",
        entity_type="session_recording",
        entity_id=rec.id,
        metadata={"task_id": str(task.id)},
    )
    await session.commit()
    return url, datetime.now(UTC) + timedelta(seconds=LINK_TTL_S)


# ------------------------------------------------------------------ cron
async def reconcile(provider: VideoProvider, now: datetime | None = None) -> int:
    """Poll LiveKit for recordings whose webhook never arrived (missed, or webhooks off)."""
    now = now or datetime.now(UTC)
    done = 0
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(SessionRecording).where(
                        SessionRecording.status.in_(OPEN),
                        SessionRecording.updated_at < now - STALE_AFTER,
                    )
                )
            )
            .scalars()
            .all()
        )
        for rec in rows:
            if rec.egress_id is None:  # the start call never returned: nothing to poll
                rec.status, rec.ended_at, rec.error = "failed", now, "egress never started"
                await session.commit()
                done += 1
                continue
            try:
                info = await provider.get_recording(rec.egress_id)
            except VideoError:
                continue
            if info is None:
                rec.status, rec.ended_at, rec.error = "failed", now, "egress not found"
                await session.commit()
                done += 1
            elif await apply_egress(session, info):
                done += 1
    return done


async def purge_expired(storage: StorageProvider, now: datetime | None = None) -> int:
    """Delete recordings older than the retention period, except while the task has an open
    dispute: those are kept until the dispute is resolved, then go on the next run."""
    s = get_settings()
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=s.recording_retention_days)
    open_dispute = exists().where(
        Dispute.task_id == SessionRecording.task_id, Dispute.status == "open"
    )
    deleted = 0
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(SessionRecording).where(
                        SessionRecording.status.in_(("complete", "failed")),
                        SessionRecording.ended_at < cutoff,
                        ~open_dispute,
                    )
                )
            )
            .scalars()
            .all()
        )
        for rec in rows:
            try:
                await storage.delete(s.recording_s3_bucket, [rec.storage_path])
            except ProviderError as exc:
                event(
                    log, "recording.delete_failed", logging.WARNING, id=str(rec.id), error=str(exc)
                )
                continue  # retried on the next run
            rec.status, rec.deleted_at = "deleted", now
            audit(
                session,
                actor=None,
                action="recording.deleted",
                entity_type="session_recording",
                entity_id=rec.id,
                metadata={"reason": "retention"},
            )
            await session.commit()
            deleted += 1
    return deleted
