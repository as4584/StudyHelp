"""Account self-service: download my data (own records only) and delete my account."""

import time
import uuid

import asyncpg
import pytest

from app.providers.storage import FakeStorage, get_storage
from app.services import account
from tests.conftest import Flow, User, UserFactory, make_token


def fresh(u: User, age: int = 5) -> dict[str, str]:
    """Headers for a token whose last password sign-in was `age` seconds ago."""
    t = make_token(str(u.id), amr=[{"method": "password", "timestamp": int(time.time()) - age}])
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def auth_deletes(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []

    async def fake(user_id: uuid.UUID) -> None:
        calls.append(user_id)

    monkeypatch.setattr(account, "delete_auth_user", fake)
    return calls


async def test_export_contains_own_data_only(flow: Flow, db: asyncpg.Connection) -> None:
    await flow.to("paid")
    await flow.client.post(
        f"/conversations/{flow.conversation_id}/messages",
        headers=flow.student.h,
        json={"body": "student says hi"},
    )
    await flow.client.post(
        f"/conversations/{flow.conversation_id}/messages",
        headers=flow.tutor.h,
        json={"body": "tutor private reply"},
    )
    r = await flow.client.get("/me/export", headers=flow.student.h)
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["profile"]["id"] == str(flow.student.id)
    assert [t["id"] for t in data["tasks"]] == [flow.task_id]
    assert [m["body"] for m in data["messages_sent"]] == ["student says hi"]
    assert len(data["payments"]) == 1 and len(data["policy_acceptances"]) == 1
    text = r.text
    assert "tutor private reply" not in text
    assert str(flow.tutor.id) not in text  # no other user's ids
    for secret in ("checkout_session_id", "payment_intent_id", "charge_id", "stripe"):
        assert secret not in text

    t = (await flow.client.get("/me/export", headers=flow.tutor.h)).json()
    assert [m["body"] for m in t["messages_sent"]] == ["tutor private reply"]
    assert t["tasks"] == [] and len(t["bids"]) == 1
    assert "student says hi" not in str(t) and "Chain rule practice" not in str(t)


async def test_delete_requires_recent_sign_in(flow: Flow, auth_deletes: list) -> None:
    r = await flow.client.delete("/me", headers=flow.student.h)  # no amr at all
    assert r.status_code == 403
    r = await flow.client.delete("/me", headers=fresh(flow.student, age=3600))
    assert r.status_code == 403
    assert auth_deletes == []


@pytest.mark.parametrize("stage", ["hired", "paid", "delivered"])
async def test_delete_refused_while_session_in_progress(
    flow: Flow, auth_deletes: list, db: asyncpg.Connection, stage: str
) -> None:
    await flow.to(stage)
    for who in (flow.student, flow.tutor):
        r = await flow.client.delete("/me", headers=fresh(who))
        assert r.status_code == 409, r.text
        assert "in progress" in r.json()["detail"] or "progress" in r.text
    assert auth_deletes == []
    assert await db.fetchval("select is_active from profiles where id=$1", flow.student.id)


async def test_delete_refused_while_payment_held(
    flow: Flow, auth_deletes: list, db: asyncpg.Connection
) -> None:
    await flow.to("paid")
    # The task is finished, but the money is still held.
    await db.execute("update tasks set status='completed' where id=$1", uuid.UUID(flow.task_id))
    r = await flow.client.delete("/me", headers=fresh(flow.tutor))
    assert r.status_code == 409 and "held" in r.text
    assert auth_deletes == []


async def test_delete_anonymizes_and_keeps_ledgers(
    flow: Flow, auth_deletes: list, db: asyncpg.Connection
) -> None:
    await flow.to("paid")
    await db.execute("update tasks set status='completed' where id=$1", uuid.UUID(flow.task_id))
    await db.execute("update payments set status='released'")
    await db.execute(
        "update profiles set avatar_url='data:image/png;base64,AAAA', guardian_name='Mum',"
        " guardian_email='mum@example.com', time_zone='Europe/London' where id=$1",
        flow.student.id,
    )
    await db.execute(
        "insert into task_files(task_id, uploader_id, kind, storage_path, filename)"
        " values ($1,$2,'rubric','s/path.png','path.png')",
        uuid.UUID(flow.task_id),
        flow.student.id,
    )
    open_task = await flow.post_task()  # still open: cancelled on deletion
    get_storage.cache_clear()
    storage = get_storage()
    assert isinstance(storage, FakeStorage)

    r = await flow.client.delete("/me", headers=fresh(flow.student))
    assert r.status_code == 204, r.text
    assert auth_deletes == [flow.student.id]
    p = await db.fetchrow("select * from profiles where id=$1", flow.student.id)
    assert p["display_name"] == "Deleted user" and p["is_active"] is False
    assert p["avatar_url"] is None and p["date_of_birth"] is None
    assert p["guardian_email"] is None and p["guardian_name"] is None
    assert ("task-files", "s/path.png") in storage.deleted
    assert await db.fetchval("select count(*) from task_files") == 0
    assert await db.fetchval("select status from tasks where id=$1", uuid.UUID(open_task)) == (
        "cancelled"
    )
    assert await db.fetchval("select count(*) from payments") == 1  # ledgers stay
    assert await db.fetchval("select count(*) from payment_events") >= 1
    assert (
        await db.fetchval(
            "select count(*) from audit_logs where action='account.deleted' and actor_user_id=$1",
            flow.student.id,
        )
        == 1
    )
    # The account can no longer use the API.
    assert (await flow.client.get("/me", headers=flow.student.h)).status_code in (401, 403)
    get_storage.cache_clear()


async def test_auth_failure_rolls_back(
    flow: Flow, db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.errors import ProviderError

    async def boom(user_id: uuid.UUID) -> None:
        raise ProviderError("down")

    monkeypatch.setattr(account, "delete_auth_user", boom)
    r = await flow.client.delete("/me", headers=fresh(flow.student))
    assert r.status_code == 502
    assert await db.fetchval("select is_active from profiles where id=$1", flow.student.id)


async def test_last_admin_cannot_self_delete(
    make_user: UserFactory, client, auth_deletes: list, db: asyncpg.Connection
) -> None:
    a = await make_user("admin")
    r = await client.delete("/me", headers=fresh(a))
    assert r.status_code == 403 and "last admin" in r.text
    b = await make_user("admin")
    await db.execute("update profiles set is_active=false where id=$1", b.id)
    assert (await client.delete("/me", headers=fresh(a))).status_code == 403  # b inactive
    await db.execute("update profiles set is_active=true where id=$1", b.id)
    r = await client.delete("/me", headers=fresh(a))
    assert r.status_code == 204, r.text
    assert auth_deletes == [a.id]


def test_recently_signed_in() -> None:
    now = 1_000_000.0
    assert account.recently_signed_in({"amr": [{"timestamp": int(now) - 600}]}, now)
    assert not account.recently_signed_in({"amr": [{"timestamp": int(now) - 601}]}, now)
    assert not account.recently_signed_in({}, now)
