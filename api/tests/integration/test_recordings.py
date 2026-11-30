"""Session recording: the notice gates joining, egress starts with the tutor and stops with the
session, only the parties / a linked guardian / admins can watch, and retention deletes it."""

import base64
import hashlib
import json
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import asyncpg
import jwt
import pytest

from app.core.config import get_settings
from app.providers.storage import FakeStorage, get_storage
from app.providers.video import FAKE_API_KEY, FAKE_API_SECRET, FakeVideoProvider, get_video_provider
from app.services import recordings
from tests.conftest import Flow, User, UserFactory, make_token

RECORDING_ENV = {
    "RECORDING_ENABLED": "true",
    "RECORDING_S3_ENDPOINT": "https://proj.storage.supabase.test/storage/v1/s3",
    "RECORDING_S3_REGION": "us-east-1",
    "RECORDING_S3_ACCESS_KEY": "test-access-key",
    "RECORDING_S3_SECRET": "test-s3-secret",
    "RECORDING_S3_BUCKET": "session-recordings",
}


@pytest.fixture(autouse=True)
def fresh_fakes() -> Iterator[None]:
    get_video_provider.cache_clear()
    get_storage.cache_clear()
    yield
    get_video_provider.cache_clear()
    get_storage.cache_clear()


@pytest.fixture
def recording_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in RECORDING_ENV.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    yield
    for k in RECORDING_ENV:
        monkeypatch.delenv(k)
    get_settings.cache_clear()


def fake_video() -> FakeVideoProvider:
    p = get_video_provider()
    assert isinstance(p, FakeVideoProvider)
    return p


def fake_storage() -> FakeStorage:
    s = get_storage()
    assert isinstance(s, FakeStorage)
    return s


async def ack(flow: Flow, who: User) -> None:
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/recording-notice", headers=who.h)
    assert r.status_code == 204, r.text


async def join(flow: Flow, who: User):  # type: ignore[no-untyped-def]
    return await flow.client.post(f"/tasks/{flow.task_id}/video/join", headers=who.h)


async def recorded_call(flow: Flow) -> dict:  # type: ignore[type-arg]
    """Both parties acknowledge and join, then the session ends: one complete recording."""
    await flow.to("paid")
    for who in (flow.student, flow.tutor):
        await ack(flow, who)
        assert (await join(flow, who)).status_code == 200
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/end", headers=flow.student.h)
    assert r.status_code == 200, r.text
    await recordings.reconcile(fake_video(), now=datetime.now(UTC) + timedelta(hours=1))
    rows = (
        await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.student.h)
    ).json()
    assert len(rows) == 1 and rows[0]["status"] == "complete", rows
    return rows[0]  # type: ignore[no-any-return]


# ------------------------------------------------------------------ disabled = no-op
async def test_disabled_recording_is_a_no_op(flow: Flow) -> None:
    await flow.to("paid")
    st = (await flow.client.get(f"/tasks/{flow.task_id}/video", headers=flow.student.h)).json()
    assert st["recording_notice"] is False and st["recording"] is False
    for who in (flow.student, flow.tutor):  # no notice needed, nothing started
        r = await join(flow, who)
        assert r.status_code == 200 and r.json()["recording"] is False
    assert fake_video().egress == {}
    rows = (await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.tutor.h)).json()
    assert rows == []


async def test_enabled_but_unconfigured_is_a_no_op(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RECORDING_ENABLED", "true")  # but no S3 credentials
    get_settings.cache_clear()
    try:
        await flow.to("paid")
        r = await join(flow, flow.tutor)
        assert r.status_code == 200 and r.json()["recording"] is False
        assert fake_video().egress == {}
    finally:
        monkeypatch.delenv("RECORDING_ENABLED")
        get_settings.cache_clear()


async def test_webhook_is_absent_when_disabled(flow: Flow) -> None:
    r = await flow.client.post("/video/livekit-webhook", content=b"{}")
    assert r.status_code == 404


# ------------------------------------------------------------------ notice / consent
async def test_join_requires_acknowledging_the_notice(
    flow: Flow, recording_on: None, db: asyncpg.Connection
) -> None:
    await flow.to("paid")
    st = (await flow.client.get(f"/tasks/{flow.task_id}/video", headers=flow.student.h)).json()
    assert st["recording_notice"] is True and st["notice_acknowledged"] is False
    r = await join(flow, flow.student)
    assert r.status_code == 409 and r.json()["code"] == "recording_consent_required"
    assert "recorded for safety and dispute resolution" in r.json()["detail"]

    await ack(flow, flow.student)
    await ack(flow, flow.student)  # idempotent
    st = (await flow.client.get(f"/tasks/{flow.task_id}/video", headers=flow.student.h)).json()
    assert st["notice_acknowledged"] is True
    assert (await join(flow, flow.student)).status_code == 200
    # One acknowledgement per user is logged with the time, and audited once.
    rows = await db.fetch(
        "select user_id, acknowledged_at from recording_consents where task_id = $1",
        uuid.UUID(flow.task_id),
    )
    assert [r["user_id"] for r in rows] == [flow.student.id] and rows[0]["acknowledged_at"]
    n = await db.fetchval(
        "select count(*) from audit_logs where action = 'recording.notice_acknowledged'"
    )
    assert n == 1
    # The other party's acknowledgement does not count for the tutor.
    r = await join(flow, flow.tutor)
    assert r.status_code == 409 and r.json()["code"] == "recording_consent_required"


async def test_outsiders_cannot_acknowledge(
    flow: Flow, make_user: UserFactory, recording_on: None
) -> None:
    await flow.to("paid")
    outsider = await make_user("student")
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/recording-notice", headers=outsider.h)
    assert r.status_code == 404


# ------------------------------------------------------------------ egress lifecycle
async def test_tutor_join_starts_one_egress_and_end_stops_it(
    flow: Flow, recording_on: None
) -> None:
    await flow.to("paid")
    for who in (flow.student, flow.tutor):
        await ack(flow, who)
    s = await join(flow, flow.student)
    assert s.json()["recording"] is False  # the student alone does not start recording
    t = await join(flow, flow.tutor)
    assert t.json()["recording"] is True
    again = await join(flow, flow.tutor)  # a rejoin never starts a second egress
    assert again.json()["recording"] is True
    video = fake_video()
    assert len(video.egress) == 1
    ((eid, eg),) = video.egress.items()
    assert eg["room"] == t.json()["room"] and eg["filepath"].startswith(f"{flow.task_id}/")
    assert eg["filepath"].endswith(".mp4")
    st = (await flow.client.get(f"/tasks/{flow.task_id}/video", headers=flow.student.h)).json()
    assert st["recording"] is True
    assert (await join(flow, flow.student)).json()["recording"] is True

    await flow.client.post(f"/tasks/{flow.task_id}/video/end", headers=flow.tutor.h)
    assert video.egress[eid]["status"] == "EGRESS_COMPLETE"
    st = (await flow.client.get(f"/tasks/{flow.task_id}/video", headers=flow.student.h)).json()
    assert st["recording"] is False


async def test_failed_egress_start_never_claims_recording(flow: Flow, recording_on: None) -> None:
    await flow.to("paid")
    fake_video().fail_start = True
    await ack(flow, flow.tutor)
    r = await join(flow, flow.tutor)
    assert r.status_code == 200 and r.json()["recording"] is False
    rows = (await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.tutor.h)).json()
    assert [x["status"] for x in rows] == ["failed"]


def signed(body: bytes, secret: str = FAKE_API_SECRET, key: str = FAKE_API_KEY) -> str:
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    now = int(time.time())
    return jwt.encode({"iss": key, "nbf": now, "exp": now + 60, "sha256": digest}, secret)


async def test_webhook_marks_completion_only_when_signed(flow: Flow, recording_on: None) -> None:
    await flow.to("paid")
    await ack(flow, flow.tutor)
    await join(flow, flow.tutor)
    (eid,) = fake_video().egress
    body = json.dumps(
        {
            "event": "egress_ended",
            "egressInfo": {
                "egressId": eid,
                "status": "EGRESS_COMPLETE",
                "fileResults": [{"duration": "125000000000", "size": "4096"}],
            },
        }
    ).encode()
    url = "/video/livekit-webhook"
    hdr = {"Content-Type": "application/webhook+json"}
    for bad in ("", "Bearer nope", signed(body, secret="x" * 40), signed(b"other body")):
        r = await flow.client.post(url, content=body, headers={**hdr, "Authorization": bad})
        assert r.status_code == 401
    rows = (await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.tutor.h)).json()
    assert rows[0]["status"] == "active"

    r = await flow.client.post(url, content=body, headers={**hdr, "Authorization": signed(body)})
    assert r.status_code == 200 and r.json() == {"matched": True}
    rows = (await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.tutor.h)).json()
    assert rows[0]["status"] == "complete" and rows[0]["duration_s"] == 125


async def test_reconcile_polls_only_stale_recordings(flow: Flow, recording_on: None) -> None:
    await flow.to("paid")
    await ack(flow, flow.tutor)
    await join(flow, flow.tutor)
    await flow.client.post(f"/tasks/{flow.task_id}/video/end", headers=flow.tutor.h)
    assert await recordings.reconcile(fake_video()) == 0  # just stopped: wait for the webhook
    later = datetime.now(UTC) + timedelta(minutes=20)
    assert await recordings.reconcile(fake_video(), now=later) == 1
    rows = (await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=flow.tutor.h)).json()
    assert rows[0]["status"] == "complete" and rows[0]["duration_s"] == 60


# ------------------------------------------------------------------ access control
async def link(flow: Flow, make_user: UserFactory, accept: bool) -> User:
    g = await make_user("guardian")
    g = User(g.id, "guardian", make_token(str(g.id), email="parent@example.com"))
    r = await flow.client.post(
        "/me/guardians", headers=flow.student.h, json={"email": "parent@example.com"}
    )
    assert r.status_code == 201, r.text
    if accept:
        r = await flow.client.post(f"/guardian/invites/{r.json()['id']}/accept", headers=g.h)
        assert r.status_code == 204, r.text
    return g


async def test_parties_and_admin_get_a_five_minute_link(
    flow: Flow, make_user: UserFactory, recording_on: None, db: asyncpg.Connection
) -> None:
    rec = await recorded_call(flow)
    admin = await make_user("admin")
    for who in (flow.student, flow.tutor, admin):
        r = await flow.client.post(
            f"/tasks/{flow.task_id}/recordings/{rec['id']}/link", headers=who.h
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert "session-recordings/" in body["url"]
        left = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
        assert timedelta(minutes=4) < left <= timedelta(minutes=5)
    n = await db.fetchval("select count(*) from audit_logs where action = 'recording.viewed'")
    assert n == 3


async def test_non_parties_get_404(flow: Flow, make_user: UserFactory, recording_on: None) -> None:
    rec = await recorded_call(flow)
    for outsider in (await make_user("student"), await make_user("tutor")):
        for r in (
            await flow.client.get(f"/tasks/{flow.task_id}/recordings", headers=outsider.h),
            await flow.client.post(
                f"/tasks/{flow.task_id}/recordings/{rec['id']}/link", headers=outsider.h
            ),
        ):
            assert r.status_code == 404, r.text
    r = await flow.client.post(f"/tasks/{flow.task_id}/recordings/{rec['id']}/link")
    assert r.status_code == 401
    # A recording id from another task is not reachable through this task.
    other = await flow.client.post(
        f"/tasks/{uuid.uuid4()}/recordings/{rec['id']}/link", headers=flow.student.h
    )
    assert other.status_code == 404


async def test_guardian_only_once_the_link_is_verified(
    flow: Flow, make_user: UserFactory, recording_on: None
) -> None:
    rec = await recorded_call(flow)
    pending = await link(flow, make_user, accept=False)
    path = f"/tasks/{flow.task_id}/recordings/{rec['id']}/link"
    assert (await flow.client.post(path, headers=pending.h)).status_code == 404
    accepted = await link(flow, make_user, accept=True)
    r = await flow.client.post(path, headers=accepted.h)
    assert r.status_code == 200, r.text
    # A guardian linked to a different student sees nothing here.
    other = Flow(flow.client, await make_user("student"), flow.tutor)
    stranger = await link(other, make_user, accept=True)
    assert stranger.id != accepted.id
    assert (await flow.client.post(path, headers=stranger.h)).status_code == 404
    # Revoking the link ends access, even though the link still names this guardian.
    for lk in (await flow.client.get("/me/guardians", headers=flow.student.h)).json():
        await flow.client.delete(f"/me/guardians/{lk['id']}", headers=flow.student.h)
    assert (await flow.client.post(path, headers=accepted.h)).status_code == 404


# ------------------------------------------------------------------ retention
async def test_retention_deletes_after_90_days_unless_disputed(
    flow: Flow, recording_on: None, db: asyncpg.Connection
) -> None:
    rec = await recorded_call(flow)
    storage = fake_storage()
    day89 = datetime.now(UTC) + timedelta(days=89)
    assert await recordings.purge_expired(storage, now=day89) == 0

    # An open dispute holds the recording past 90 days...
    await db.execute(
        "insert into disputes(task_id, opened_by, reason, status, prior_task_status)"
        " values ($1, $2, 'not delivered', 'open', 'paid')",
        uuid.UUID(flow.task_id),
        flow.student.id,
    )
    day91 = datetime.now(UTC) + timedelta(days=91)
    assert await recordings.purge_expired(storage, now=day91) == 0
    assert storage.deleted == []

    # ...until it is resolved; then the next run deletes the object and the row's access.
    await db.execute(
        "update disputes set status = 'resolved_refund' where task_id = $1", uuid.UUID(flow.task_id)
    )
    assert await recordings.purge_expired(storage, now=day91) == 1
    assert len(storage.deleted) == 1 and storage.deleted[0][0] == "session-recordings"
    assert storage.deleted[0][1].startswith(f"{flow.task_id}/")
    status = await db.fetchval(
        "select status from session_recordings where id = $1", uuid.UUID(rec["id"])
    )
    assert status == "deleted"
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/recordings/{rec['id']}/link", headers=flow.student.h
    )
    assert r.status_code == 404
    assert await recordings.purge_expired(storage, now=day91) == 0  # idempotent


async def test_cron_route_runs_retention(
    flow: Flow, recording_on: None, monkeypatch: pytest.MonkeyPatch, db: asyncpg.Connection
) -> None:
    await recorded_call(flow)
    await db.execute("update session_recordings set ended_at = now() - interval '91 days'")
    monkeypatch.setenv("CRON_SECRET", "cron-test-secret-value")
    get_settings.cache_clear()
    try:
        r = await flow.client.post(
            "/internal/cron/notifications",
            headers={"Authorization": "Bearer cron-test-secret-value"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["recordings_deleted"] == 1
    finally:
        monkeypatch.delenv("CRON_SECRET")
        get_settings.cache_clear()
