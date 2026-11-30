"""Admin user management: search, admin rights guards, and account-help emails."""

import json
from typing import Any

import asyncpg
import httpx
import pytest

from app.core.config import get_settings
from app.services import admin_users
from tests.conftest import Flow, User, UserFactory

SECRET = "sb_secret_test_value"


@pytest.fixture
def supabase(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Every request the API makes to Supabase Auth, answered by a fake."""
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.method == "GET" and "/admin/users/" in req.url.path:
            confirmed = not req.url.path.endswith("0")  # deterministic per id
            return httpx.Response(
                200, json={"email_confirmed_at": "2026-01-01T00:00:00Z" if confirmed else None}
            )
        return httpx.Response(200, json={})

    monkeypatch.setattr(get_settings(), "supabase_secret_key", SECRET)
    monkeypatch.setattr(
        admin_users,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return calls


async def _email(db: asyncpg.Connection, u: User, email: str) -> None:
    await db.execute("update auth.users set email = $2 where id = $1", u.id, email)


async def test_search_by_name_or_email_case_insensitive(
    client: httpx.AsyncClient, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    admin = await make_user("admin")
    ann = await make_user("student", name="Annabel Lee")
    bob = await make_user("tutor", name="Bob")
    await _email(db, bob, "Robert.Smith@Example.com")
    r = await client.get("/admin/users", headers=admin.h, params={"q": "annabel"})
    assert r.status_code == 200, r.text
    assert [u["id"] for u in r.json()] == [str(ann.id)]
    r = await client.get("/admin/users", headers=admin.h, params={"q": "robert.SMITH"})
    rows = r.json()
    assert [u["id"] for u in rows] == [str(bob.id)]
    assert rows[0]["email"] == "Robert.Smith@Example.com"
    assert rows[0]["role"] == "tutor" and rows[0]["is_active"] is True
    assert "created_at" in rows[0]
    # LIKE wildcards are literal.
    assert (await client.get("/admin/users", headers=admin.h, params={"q": "%"})).json() == []
    everyone = (await client.get("/admin/users", headers=admin.h)).json()
    assert len(everyone) == 3
    assert (
        await client.get("/admin/users", headers=admin.h, params={"limit": 51})
    ).status_code == 422


async def test_confirmed_status_comes_from_supabase_with_secret(
    client: httpx.AsyncClient, make_user: UserFactory, supabase: list[httpx.Request]
) -> None:
    admin = await make_user("admin")
    r = await client.get("/admin/users", headers=admin.h)
    assert r.status_code == 200
    for u in r.json():
        assert u["email_confirmed"] is (not u["id"].endswith("0"))
    assert supabase and all(c.headers["apikey"] == SECRET for c in supabase)


async def test_emails_and_admin_actions_are_admin_only(
    client: httpx.AsyncClient, flow: Flow, supabase: list[httpx.Request]
) -> None:
    target = flow.tutor.id
    for who in (flow.student, flow.tutor):
        assert (await client.get("/admin/users", headers=who.h)).status_code == 403
        for action in ("make-admin", "remove-admin", "send-password-reset", "resend-confirmation"):
            r = await client.post(f"/admin/users/{target}/{action}", headers=who.h)
            assert r.status_code == 403, action
    assert supabase == []
    # Non-admin views of a profile never carry an email.
    me = (await client.get("/me", headers=flow.student.h)).json()
    assert "email" not in me["profile"]


async def test_make_and_remove_admin(
    client: httpx.AsyncClient, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    admin = await make_user("admin")
    s = await make_user("student")
    r = await client.post(f"/admin/users/{s.id}/make-admin", headers=admin.h)
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "admin"
    assert await db.fetchval(
        "select count(*) from audit_logs where action = 'user.made_admin' and entity_id = $1",
        str(s.id),
    )
    r = await client.post(f"/admin/users/{s.id}/make-admin", headers=admin.h)
    assert r.status_code == 409
    r = await client.post(f"/admin/users/{s.id}/remove-admin", headers=admin.h)
    assert r.status_code == 200 and r.json()["role"] == "student"
    assert await db.fetchval(
        "select count(*) from audit_logs where action = 'user.removed_admin' and entity_id = $1",
        str(s.id),
    )
    t = await make_user("tutor")
    await client.post(f"/admin/users/{t.id}/make-admin", headers=admin.h)
    r = await client.post(f"/admin/users/{t.id}/remove-admin", headers=admin.h)
    assert r.json()["role"] == "tutor"  # a tutor application keeps them a tutor


async def test_last_active_admin_cannot_be_removed(
    client: httpx.AsyncClient, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    a = await make_user("admin")
    r = await client.post(f"/admin/users/{a.id}/remove-admin", headers=a.h)
    assert r.status_code == 403
    assert "last" in r.json()["detail"]
    # A suspended second admin doesn't count.
    b = await make_user("admin")
    await db.execute("update profiles set is_active = false where id = $1", b.id)
    assert (await client.post(f"/admin/users/{a.id}/remove-admin", headers=a.h)).status_code == 403
    await db.execute("update profiles set is_active = true where id = $1", b.id)
    r = await client.post(f"/admin/users/{a.id}/remove-admin", headers=a.h)
    assert r.status_code == 200, r.text
    assert await db.fetchval("select role from profiles where id = $1", a.id) == "student"


async def test_busy_students_and_tutors_cannot_be_promoted(
    flow: Flow, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    admin = await make_user("admin")
    await flow.to("hired")
    for who in (flow.student, flow.tutor):
        r = await flow.client.post(f"/admin/users/{who.id}/make-admin", headers=admin.h)
        assert r.status_code == 409, r.text
        assert await db.fetchval("select role from profiles where id = $1", who.id) == who.role


async def test_tutor_with_held_payment_cannot_be_promoted(
    flow: Flow, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    admin = await make_user("admin")
    await flow.to("paid")
    # Work finished, money still held for the tutor.
    await db.execute("update tasks set status = 'completed' where id = $1", flow.task_id)
    r = await flow.client.post(f"/admin/users/{flow.tutor.id}/make-admin", headers=admin.h)
    assert r.status_code == 409, r.text
    await db.execute("update payments set status = 'released'")
    await db.execute(
        "insert into transfers(payment_id, tutor_id, amount_cents, idempotency_key, status)"
        " select id, $1, 100, 'k1', 'pending' from payments",
        flow.tutor.id,
    )
    r = await flow.client.post(f"/admin/users/{flow.tutor.id}/make-admin", headers=admin.h)
    assert r.status_code == 409, r.text
    await db.execute("update transfers set status = 'created'")
    r = await flow.client.post(f"/admin/users/{flow.tutor.id}/make-admin", headers=admin.h)
    assert r.status_code == 200, r.text


async def test_suspended_user_cannot_be_promoted(
    client: httpx.AsyncClient, make_user: UserFactory, db: asyncpg.Connection
) -> None:
    admin = await make_user("admin")
    s = await make_user("student")
    await db.execute("update profiles set is_active = false where id = $1", s.id)
    r = await client.post(f"/admin/users/{s.id}/make-admin", headers=admin.h)
    assert r.status_code == 409


async def test_demo_accounts_cannot_be_changed(
    client: httpx.AsyncClient,
    make_user: UserFactory,
    db: asyncpg.Connection,
    supabase: list[httpx.Request],
) -> None:
    admin = await make_user("admin")
    s = await make_user("student")
    other = await make_user("admin")
    await _email(db, s, "student@demo.gsht")
    await _email(db, other, "Admin@Demo.GSHT")
    for target, action in (
        (s, "make-admin"),
        (other, "remove-admin"),
        (s, "send-password-reset"),
        (s, "resend-confirmation"),
    ):
        r = await client.post(f"/admin/users/{target.id}/{action}", headers=admin.h)
        assert r.status_code == 403, action
    assert supabase == []


def _body(req: httpx.Request) -> dict[str, Any]:
    return dict(json.loads(req.content))


async def test_password_reset_and_confirmation_call_supabase(
    client: httpx.AsyncClient,
    make_user: UserFactory,
    db: asyncpg.Connection,
    supabase: list[httpx.Request],
) -> None:
    admin = await make_user("admin")
    s = await make_user("student")
    await _email(db, s, "kid@example.com")
    r = await client.post(f"/admin/users/{s.id}/send-password-reset", headers=admin.h)
    assert r.status_code == 204 and r.content == b""
    req = supabase[-1]
    assert req.method == "POST" and req.url.path == "/auth/v1/recover"
    assert req.headers["apikey"] == SECRET and req.headers["authorization"] == f"Bearer {SECRET}"
    assert _body(req) == {"email": "kid@example.com"}
    web = get_settings().web_base_url.rstrip("/")
    assert req.url.params["redirect_to"] == f"{web}/reset-password"

    r = await client.post(f"/admin/users/{s.id}/resend-confirmation", headers=admin.h)
    assert r.status_code == 204
    req = supabase[-1]
    assert req.url.path == "/auth/v1/resend" and req.headers["apikey"] == SECRET
    assert _body(req) == {"type": "signup", "email": "kid@example.com"}
    actions = await db.fetch(
        "select action from audit_logs where entity_id = $1 order by id", str(s.id)
    )
    assert [a["action"] for a in actions] == [
        "user.password_reset_sent",
        "user.confirmation_sent",
    ]


async def test_auth_emails_are_rate_limited_per_user(
    client: httpx.AsyncClient,
    make_user: UserFactory,
    supabase: list[httpx.Request],
) -> None:
    admin = await make_user("admin")
    s = await make_user("student")
    other = await make_user("student")
    for _ in range(3):
        r = await client.post(f"/admin/users/{s.id}/send-password-reset", headers=admin.h)
        assert r.status_code == 204
    r = await client.post(f"/admin/users/{s.id}/send-password-reset", headers=admin.h)
    assert r.status_code == 429
    assert len(supabase) == 3
    # Per user and per kind.
    assert (
        await client.post(f"/admin/users/{other.id}/send-password-reset", headers=admin.h)
    ).status_code == 204
    assert (
        await client.post(f"/admin/users/{s.id}/resend-confirmation", headers=admin.h)
    ).status_code == 204


async def test_supabase_refusal_is_reported_and_not_logged(
    client: httpx.AsyncClient,
    make_user: UserFactory,
    db: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "supabase_secret_key", SECRET)
    monkeypatch.setattr(
        admin_users,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))
        ),
    )
    admin = await make_user("admin")
    s = await make_user("student")
    r = await client.post(f"/admin/users/{s.id}/send-password-reset", headers=admin.h)
    assert r.status_code == 502
    assert not await db.fetchval("select count(*) from audit_logs")
