"""Security hardening: confirmed guardian emails, guardian-email caps, minors' safety,
open-task visibility, hidden reviews under RLS, task-file types, Turnstile, whiteboard scene."""

import importlib.util
from datetime import date
from pathlib import Path

import asyncpg
import httpx
import pytest

from app.services import contact_filter
from tests.conftest import Flow, User, UserFactory, make_token
from tests.integration.test_rls import count

STUDENT_RULES = [True] * 4


def _years_ago(n: int) -> str:
    t = date.today()
    return t.replace(year=t.year - n).isoformat()


async def _minor(client: httpx.AsyncClient, make_user: UserFactory, mail: str) -> User:
    s = await make_user("student", policy=False)
    body = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
        "guardian_name": "Lani Moana",
        "guardian_email": mail,
    }
    r = await client.post("/me/policy", headers=s.h, json=body)
    assert r.status_code == 200, r.text
    return s


async def _age_outbox(db: asyncpg.Connection, interval: str = "11 minutes") -> None:
    await db.execute(
        f"update notification_outbox set created_at = created_at - interval '{interval}'"
    )


# ---------------------------------------------------------------- 1. confirmed email only


async def test_unconfirmed_guardian_email_cannot_approve_consent(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    student = await _minor(client, make_user, "lani@example.com")
    unconfirmed = await make_user("guardian", email="lani@example.com", confirmed=False)
    assert (await client.get("/guardian/consents", headers=unconfirmed.h)).json() == []
    r = await client.post(f"/guardian/consents/{student.id}/approve", headers=unconfirmed.h)
    assert r.status_code == 404
    assert not (await client.get("/me", headers=student.h)).json()["policy"]["ready"]
    # A token that merely CLAIMS the address (the account's real email is another) is no proof.
    other = await make_user("guardian", email="other@example.com")
    forged = User(other.id, "guardian", make_token(str(other.id), email="lani@example.com"))
    r = await client.post(f"/guardian/consents/{student.id}/approve", headers=forged.h)
    assert r.status_code == 404
    # The confirmed owner can.
    lani = await make_user("guardian", email="lani@example.com")
    r = await client.post(f"/guardian/consents/{student.id}/approve", headers=lani.h)
    assert r.status_code == 204


async def test_unconfirmed_guardian_email_cannot_accept_invite(
    flow: Flow, make_user: UserFactory
) -> None:
    r = await flow.client.post(
        "/me/guardians", headers=flow.student.h, json={"email": "pat@example.com"}
    )
    link_id = r.json()["id"]
    unconfirmed = await make_user("guardian", email="pat@example.com", confirmed=False)
    assert (await flow.client.get("/guardian/invites", headers=unconfirmed.h)).json() == []
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=unconfirmed.h)
    assert r.status_code == 404
    other = await make_user("guardian", email="x@example.com")
    forged = User(other.id, "guardian", make_token(str(other.id), email="pat@example.com"))
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=forged.h)
    assert r.status_code == 404
    pat = await make_user("guardian", email="pat@example.com")
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=pat.h)
    assert r.status_code == 204


# ---------------------------------------------------------------- 2. guardian email caps


async def test_consent_requests_are_capped_per_day(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    student = await _minor(client, make_user, "g0@example.com")  # email 1
    for i in range(1, 5):  # emails 2..5, each to a new address
        r = await client.post(
            "/me/policy/guardian",
            headers=student.h,
            json={"guardian_name": "Gee", "consent": True, "guardian_email": f"g{i}@example.com"},
        )
        assert r.status_code == 200, r.text
    r = await client.post(
        "/me/policy/guardian",
        headers=student.h,
        json={"guardian_name": "Gee", "consent": True, "guardian_email": "g5@example.com"},
    )
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"
    n = await db.fetchval("select count(*) from notification_outbox where user_id is null")
    assert n == 5
    # A day later the student may send more...
    await _age_outbox(db, "25 hours")
    r = await client.post(
        "/me/policy/guardian",
        headers=student.h,
        json={"guardian_name": "Gee", "consent": True, "guardian_email": "g5@example.com"},
    )
    assert r.status_code == 200, r.text


async def test_guardian_emails_have_a_lifetime_cap(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    student = await _minor(client, make_user, "g0@example.com")
    await db.execute(
        "insert into notification_outbox(kind, dedupe_key, to_email, subject, text_body,"
        " html_body, created_at) select 'guardian_consent_request',"
        " 'guardian_consent:' || $1::text || ':old' || i, 'old@example.com', 's', 't', 'h',"
        " now() - interval '30 days' from generate_series(1, 19) i",
        str(student.id),
    )
    r = await client.post(
        "/me/policy/guardian",
        headers=student.h,
        json={"guardian_name": "Gee", "consent": True, "guardian_email": "new@example.com"},
    )
    assert r.status_code == 429


async def test_one_recipient_is_not_emailed_twice_in_minutes_by_anyone(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    await _minor(client, make_user, "victim@example.com")
    s2 = await make_user("student", policy=False)
    body = {
        "agree": True,
        "full_name": "Ana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
        "guardian_name": "Vee",
        "guardian_email": "victim@example.com",
    }
    r = await client.post("/me/policy", headers=s2.h, json=body)
    assert r.status_code == 429 and "few minutes" in r.text
    await _age_outbox(db)
    assert (await client.post("/me/policy", headers=s2.h, json=body)).status_code == 200


async def test_a_student_can_resend_their_own_guardian_request_right_away(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    # The stranger cooldown only stops OTHER students; your own first resend still goes out.
    s = await _minor(client, make_user, "mom@example.com")
    r = await client.post("/me/policy/guardian/resend", headers=s.h)
    assert r.status_code == 200, r.text


async def test_revoked_invites_count_toward_the_cap(flow: Flow, db: asyncpg.Connection) -> None:
    for i in range(5):
        r = await flow.client.post(
            "/me/guardians", headers=flow.student.h, json={"email": f"p{i}@example.com"}
        )
        assert r.status_code == 201, r.text
        r = await flow.client.delete(f"/me/guardians/{r.json()['id']}", headers=flow.student.h)
        assert r.status_code == 204
    # Five emails today, all to links since revoked: the sixth is refused, not a fresh start.
    r = await flow.client.post(
        "/me/guardians", headers=flow.student.h, json={"email": "p9@example.com"}
    )
    assert r.status_code == 429
    assert await db.fetchval("select count(*) from guardian_links") == 5
    # Even with the emails long past, revoked links count toward the total.
    await db.execute(
        "insert into guardian_links(student_id, guardian_email, status)"
        " select $1, 'r' || i || '@example.com', 'revoked' from generate_series(1, 5) i",
        flow.student.id,
    )
    await _age_outbox(db, "40 days")
    r = await flow.client.post(
        "/me/guardians", headers=flow.student.h, json={"email": "p9@example.com"}
    )
    assert r.status_code == 429 and "invites" in r.text


# ---------------------------------------------------------------- 3. minors


async def test_contact_info_is_removed_from_bids_and_chat_with_a_minor(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    student = await _minor(client, make_user, "lani@example.com")
    lani = await make_user("guardian", email="lani@example.com")
    r = await client.post(f"/guardian/consents/{student.id}/approve", headers=lani.h)
    assert r.status_code == 204
    flow = Flow(client, student, await make_user("tutor"))
    await flow.post_task()
    r = await client.post(
        f"/tasks/{flow.task_id}/bids",
        headers=flow.tutor.h,
        json={"amount_cents": 2000, "message": "Text me at 555-123-4567 or snap: tutorbob"},
    )
    assert r.status_code == 201, r.text
    msg = await db.fetchval("select message from bids")
    assert "4567" not in msg and "tutorbob" not in msg and contact_filter.REDACTED in msg
    flow.bid_id = r.json()["id"]
    await flow.hire()
    for sender in (flow.tutor, flow.student):
        r = await client.post(
            f"/conversations/{flow.conversation_id}/messages",
            headers=sender.h,
            json={"body": "email me: kai.moana@gmail.com"},
        )
        assert r.status_code == 201, r.text
    bodies = [r["body"] for r in await db.fetch("select body from messages")]
    assert len(bodies) == 2 and all("gmail" not in b for b in bodies)


async def test_adults_messages_are_left_alone(flow: Flow, db: asyncpg.Connection) -> None:
    await flow.post_task()
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/bids",
        headers=flow.tutor.h,
        json={"amount_cents": 2000, "message": "Call 555-123-4567"},
    )
    assert r.status_code == 201
    flow.bid_id = r.json()["id"]
    await flow.hire()
    r = await flow.client.post(
        f"/conversations/{flow.conversation_id}/messages",
        headers=flow.student.h,
        json={"body": "mail me kai@example.com"},
    )
    assert r.status_code == 201
    assert await db.fetchval("select message from bids") == "Call 555-123-4567"
    assert await db.fetchval("select body from messages") == "mail me kai@example.com"


# ---------------------------------------------------------------- 4. open task by id


async def test_tutor_cannot_open_a_task_at_a_level_they_do_not_teach(
    flow: Flow, db: asyncpg.Connection
) -> None:
    await flow.post_task()
    assert (
        await flow.client.get(f"/tasks/{flow.task_id}", headers=flow.tutor.h)
    ).status_code == 200
    await db.execute("update tutor_profiles set levels = '{high_school}'")
    r = await flow.client.get(f"/tasks/{flow.task_id}", headers=flow.tutor.h)
    assert r.status_code == 404
    r = await flow.client.get(f"/tasks/{flow.task_id}/bids", headers=flow.tutor.h)
    assert r.status_code == 404


# ---------------------------------------------------------------- 5. hidden reviews (RLS)


async def test_hidden_reviews_are_invisible_through_rls(
    flow: Flow, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    await flow.post_task()
    await db.execute(
        "insert into reviews(task_id, student_id, tutor_id, rating, comment)"
        " values ($1, $2, $3, 1, 'x')",
        flow.task_id,
        flow.student.id,
        flow.tutor.id,
    )
    viewer = await make_user("student")
    assert await count(db, viewer.id, "select count(*) from reviews") == 1
    await db.execute("update reviews set hidden_at = now()")
    assert await count(db, viewer.id, "select count(*) from reviews") == 0
    policy = await db.fetchval(
        "select qual from pg_policies where tablename = 'reviews' and policyname = 'reviews_public'"
    )
    assert "hidden_at IS NULL" in policy


# ---------------------------------------------------------------- 6. task-file types


async def test_task_files_bucket_lists_raster_images_only(db: asyncpg.Connection) -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "0019_security_hardening.py"
    spec = importlib.util.spec_from_file_location("m0019", path)
    assert spec and spec.loader
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    await db.execute(
        "create schema storage; create table storage.buckets"
        " (id text primary key, allowed_mime_types text[]);"
        " insert into storage.buckets values ('task-files', array['image/*'])"
    )
    try:
        await db.execute(mig.BUCKET_UP)
        types = await db.fetchval("select allowed_mime_types from storage.buckets")
        assert "image/*" not in types and "image/svg+xml" not in types
        assert {"image/jpeg", "image/png", "image/webp", "image/gif"} <= set(types)
    finally:
        await db.execute("drop schema storage cascade")


# ---------------------------------------------------------------- 7. Turnstile remoteip


async def test_onboarding_does_not_forward_a_client_supplied_ip(
    client: httpx.AsyncClient, db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    from app.services import bot_check

    seen: list[tuple[object, ...]] = []

    async def fake_verify(*args: object, **kwargs: object) -> None:
        seen.append(args + tuple(kwargs.values()))

    monkeypatch.setattr(bot_check, "verify", fake_verify)
    uid = uuid.uuid4()
    await db.execute("insert into auth.users(id) values ($1)", uid)
    r = await client.post(
        "/me/onboard",
        headers={
            "Authorization": f"Bearer {make_token(str(uid))}",
            "X-Forwarded-For": "6.6.6.6, 1.1.1.1",
        },
        json={
            "role": "guardian",
            "display_name": "Lani",
            "preferred_language": "en",
            "bot_token": "tok",
        },
    )
    assert r.status_code == 201, r.text
    assert seen == [("tok",)]


# ---------------------------------------------------------------- 9. whiteboard scene


async def test_whiteboard_drops_embeds_and_links(flow: Flow) -> None:
    await flow.to("paid")
    scene = {
        "elements": [
            {"id": "a", "type": "rectangle", "link": "https://evil.example"},
            {"id": "b", "type": "embeddable", "link": "https://evil.example"},
            {"id": "c", "type": "iframe"},
        ],
        "files": {},
    }
    r = await flow.client.put(
        f"/tasks/{flow.task_id}/whiteboard",
        headers=flow.student.h,
        json={"scene": scene, "base_version": 0},
    )
    assert r.status_code == 200, r.text
    r = await flow.client.get(f"/tasks/{flow.task_id}/whiteboard", headers=flow.tutor.h)
    assert r.json()["scene"]["elements"] == [{"id": "a", "type": "rectangle"}]
