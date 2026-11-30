"""Email notifications: one email per event via the outbox, sent after the response, with
per-user preferences, signed unsubscribe links and debounced chat emails."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.providers.email import FakeEmailProvider, get_email_provider
from app.services import notifications
from tests.conftest import Flow, UserFactory


def fake() -> FakeEmailProvider:
    p = get_email_provider()
    assert isinstance(p, FakeEmailProvider)
    return p


def to(user) -> str:  # type: ignore[no-untyped-def]
    return f"{user.id}@t"


def mails_to(user, kind_subject: str = "") -> list:  # type: ignore[no-untyped-def]
    return [m for m in fake().sent if m.to == to(user) and kind_subject in m.subject]


LATER = timedelta(minutes=10)


async def later() -> dict[str, int]:
    return await notifications.deliver_due(now=datetime.now(UTC) + LATER)


# ------------------------------------------------------------------------------ events


async def test_offer_emails_the_student_after_the_response(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await flow.to("bid")
    [mail] = mails_to(flow.student)
    tutor_name = await db.fetchval("select display_name from profiles where id=$1", flow.tutor.id)
    assert mail.subject == f"{tutor_name} sent you an offer"
    assert "$20.00" in mail.text and f"/tasks/{flow.task_id}" in mail.text
    assert "/unsubscribe?token=" in mail.text and "/unsubscribe?token=" in mail.html
    assert mail.headers["List-Unsubscribe"].startswith("<http")
    row = await db.fetchrow("select status, kind from notification_outbox")
    assert row["status"] == "sent" and row["kind"] == "offer_received"


async def test_hire_emails_the_tutor_in_their_language(flow: Flow) -> None:
    await flow.to("hired")
    [mail] = mails_to(flow.tutor)  # the flow's tutor prefers Spanish
    assert "te contrató" in mail.subject
    assert "Hola" in mail.text and "Darte de baja" in mail.html
    assert f"/tasks/{flow.task_id}#chat" in mail.text


async def test_payment_emails_the_tutor_with_their_earnings(flow: Flow) -> None:
    await flow.to("paid")
    [mail] = mails_to(flow.tutor, "Pago recibido")
    assert "$15.00" in mail.text  # $20 less the 25% platform fee


async def test_delivery_emails_the_student(flow: Flow) -> None:
    await flow.to("delivered")
    [mail] = mails_to(flow.student, "delivered")
    assert "Help me understand derivatives" in mail.subject


async def test_dispute_opened_and_resolved(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("paid")
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/disputes", headers=flow.student.h, json={"reason": "No show"}
    )
    assert r.status_code == 201
    assert len(mails_to(flow.tutor, "disputa")) == 1  # only the other party
    assert mails_to(flow.student, "dispute") == []
    admin = await make_user("admin")
    r = await flow.client.post(
        f"/admin/disputes/{r.json()['id']}/resolve",
        headers=admin.h,
        json={"outcome": "refund", "note": "ok"},
    )
    assert r.status_code == 200
    [s] = mails_to(flow.student, "was resolved")
    assert "refunded to the student" in s.text
    [t] = mails_to(flow.tutor, "Se resolvió")
    assert "reembolsó" in t.text


async def test_a_failed_request_sends_nothing(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await flow.to("bid")
    fake().sent.clear()
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/bids", headers=flow.tutor.h, json={"amount_cents": 2000}
    )
    assert r.status_code == 409  # duplicate bid rolled back, so did its email
    assert fake().sent == []
    assert await db.fetchval("select count(*) from notification_outbox") == 1


async def test_user_text_is_escaped_in_html(flow: Flow) -> None:
    r = await flow.client.post(
        "/tasks",
        headers=flow.student.h,
        json={
            "subject": "Math",
            "title": "<script>alert(1)</script>",
            "description": "x" * 10,
            "budget_cents": 2000,
            "honor_code_ack": True,
        },
    )
    flow.task_id = r.json()["id"]
    await flow.bid()
    [mail] = mails_to(flow.student)
    assert "<script>" not in mail.html and "&lt;script&gt;" in mail.html


# --------------------------------------------------------------------- outbox / retries


async def test_outage_is_retried_without_duplicates(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    fake().fail_next = 1
    await flow.to("bid")
    assert fake().sent == []
    row = await db.fetchrow("select status, attempts, last_error from notification_outbox")
    assert row["status"] == "pending" and row["attempts"] == 1 and row["last_error"]
    assert (await notifications.deliver_due())["sent"] == 0  # backoff: not due yet
    assert (await later())["sent"] == 1
    assert (await later())["sent"] == 0  # never sent twice
    assert len(fake().sent) == 1


async def test_gives_up_after_max_attempts(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    fake().fail_next = 99
    await flow.to("bid")
    for i in range(notifications.MAX_ATTEMPTS):
        await notifications.deliver_due(now=datetime.now(UTC) + timedelta(hours=i + 1))
    row = await db.fetchrow("select status, attempts from notification_outbox")
    assert row["status"] == "failed" and row["attempts"] == notifications.MAX_ATTEMPTS


async def test_duplicate_payment_webhook_sends_one_email(flow: Flow) -> None:
    await flow.to("hired")
    session_id = await flow.pay()
    r = await flow.client.post(f"/simulated/checkout/{session_id}/complete", headers=flow.student.h)
    assert r.status_code in (200, 409)
    assert len(mails_to(flow.tutor, "Pago recibido")) == 1


# -------------------------------------------------------------------- chat debouncing


async def say(flow: Flow, who, text: str) -> None:  # type: ignore[no-untyped-def]
    r = await flow.client.post(
        f"/conversations/{flow.conversation_id}/messages", headers=who.h, json={"body": text}
    )
    assert r.status_code == 201, r.text


async def chat_emails(db) -> int:  # type: ignore[no-untyped-def]
    return await db.fetchval("select count(*) from notification_outbox where kind='new_message'")


async def test_chat_email_waits_and_batches(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await flow.to("hired")
    fake().sent.clear()
    for n in range(3):
        await say(flow, flow.student, f"message {n}")
    assert fake().sent == []  # delayed: they may still be on the site
    assert await chat_emails(db) == 1
    assert (await later())["sent"] == 1
    [mail] = mails_to(flow.tutor, "Nuevo mensaje")
    assert f"/tasks/{flow.task_id}#chat" in mail.text


async def test_no_chat_email_once_read(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await flow.to("hired")
    fake().sent.clear()
    await say(flow, flow.student, "are you there?")
    r = await flow.client.post(f"/conversations/{flow.conversation_id}/read", headers=flow.tutor.h)
    assert r.status_code == 204
    assert (await later()) == {"sent": 0, "skipped": 1, "retry": 0, "failed": 0}
    assert fake().sent == []
    # A read-and-skipped email doesn't block the next one.
    await say(flow, flow.student, "ping again")
    assert await db.fetchval("select count(*) from notification_outbox where status='pending'") == 1


async def test_one_chat_email_per_window(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await flow.to("hired")
    await say(flow, flow.student, "first")
    await later()
    await say(flow, flow.student, "second, inside the window")
    assert await chat_emails(db) == 1
    window = get_settings().notify_message_window_s + 1
    await db.execute(
        "update notification_outbox set created_at = created_at - make_interval(secs => $1)",
        float(window),
    )
    await say(flow, flow.student, "third, after the window")
    assert await chat_emails(db) == 2
    # Each direction is separate: the tutor's reply queues an email for the student.
    await say(flow, flow.tutor, "hola")
    assert (
        await db.fetchval(
            "select count(*) from notification_outbox where kind='new_message' and user_id=$1",
            flow.student.id,
        )
        == 1
    )


# ---------------------------------------------------------------------- preferences


async def test_preferences_default_on_by_role(flow: Flow, make_user: UserFactory) -> None:
    r = await flow.client.get("/me/notifications", headers=flow.student.h)
    kinds = {i["kind"]: i["enabled"] for i in r.json()["items"]}
    assert kinds == {
        "offer_received": True,
        "new_message": True,
        "task_delivered": True,
        "dispute_opened": True,
        "dispute_resolved": True,
        "session_reminder": True,
    }
    r = await flow.client.get("/me/notifications", headers=flow.tutor.h)
    assert {i["kind"] for i in r.json()["items"]} >= {"hired", "payment_received"}
    assert (await flow.client.get("/me/notifications")).status_code == 401


async def test_turning_a_kind_off_stops_that_email_only(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    r = await flow.client.put(
        "/me/notifications", headers=flow.student.h, json={"enabled": {"offer_received": False}}
    )
    assert r.status_code == 200
    kinds = {i["kind"]: i["enabled"] for i in r.json()["items"]}
    assert kinds["offer_received"] is False and kinds["task_delivered"] is True
    await flow.to("delivered")
    assert mails_to(flow.student, "sent you an offer") == []
    assert len(mails_to(flow.student, "delivered")) == 1
    # The tutor's own settings are untouched.
    assert len(mails_to(flow.tutor)) >= 2
    r = await flow.client.put(
        "/me/notifications", headers=flow.student.h, json={"enabled": {"bogus": False}}
    )
    assert r.status_code == 422


async def test_switching_off_after_queueing_skips_the_send(flow: Flow) -> None:
    await flow.to("hired")
    fake().sent.clear()
    await say(flow, flow.student, "hello")
    await flow.client.put(
        "/me/notifications", headers=flow.tutor.h, json={"enabled": {"new_message": False}}
    )
    assert (await later())["skipped"] == 1 and fake().sent == []


# ---------------------------------------------------------------------- unsubscribe


async def test_unsubscribe_link_turns_off_that_email(flow: Flow) -> None:
    await flow.to("bid")
    [mail] = mails_to(flow.student)
    token = mail.text.split("/unsubscribe?token=")[1].split()[0]
    r = await flow.client.post("/notifications/unsubscribe", json={"token": token})  # no sign-in
    assert r.status_code == 200 and r.json() == {"kind": "offer_received"}
    r = await flow.client.get("/me/notifications", headers=flow.student.h)
    kinds = {i["kind"]: i["enabled"] for i in r.json()["items"]}
    assert kinds["offer_received"] is False and kinds["new_message"] is True


async def test_unsubscribe_all_and_resubscribe(flow: Flow) -> None:
    token = notifications.make_token(flow.student.id, "all")
    r = await flow.client.post("/notifications/unsubscribe", json={"token": token})
    assert r.json() == {"kind": "all"}
    r = await flow.client.get("/me/notifications", headers=flow.student.h)
    assert all(not i["enabled"] for i in r.json()["items"])
    await flow.to("bid")
    assert mails_to(flow.student) == []
    r = await flow.client.put(
        "/me/notifications", headers=flow.student.h, json={"enabled": {"task_delivered": True}}
    )
    kinds = {i["kind"]: i["enabled"] for i in r.json()["items"]}
    assert kinds["task_delivered"] is True and kinds["offer_received"] is False


@pytest.mark.parametrize("mangle", ["sig", "payload", "garbage", "kind"])
async def test_forged_unsubscribe_tokens_are_refused(flow: Flow, mangle: str) -> None:
    good = notifications.make_token(flow.student.id, "offer_received")
    payload, sig = good.split(".")
    other = notifications.make_token(flow.tutor.id, "offer_received").split(".")[0]
    token = {
        "sig": f"{payload}.{sig[:-2]}AA",
        "payload": f"{other}.{sig}",  # someone else's id with this signature
        "garbage": "not-a-token-at-all",
        "kind": f"{notifications._b64(f'{flow.student.id}:x'.encode())}.{sig}",
    }[mangle]
    r = await flow.client.post("/notifications/unsubscribe", json={"token": token})
    assert r.status_code == 409
    for u in (flow.student, flow.tutor):
        r = await flow.client.get("/me/notifications", headers=u.h)
        assert all(i["enabled"] for i in r.json()["items"])


def test_token_round_trip_and_key_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid

    uid = uuid.uuid4()
    t = notifications.make_token(uid, "hired")
    assert notifications.read_token(t) == (uid, "hired")
    monkeypatch.setenv("NOTIFICATIONS_SECRET", "a-different-key")
    get_settings.cache_clear()
    try:
        assert notifications.read_token(t) is None  # signed with the configured key only
    finally:
        monkeypatch.delenv("NOTIFICATIONS_SECRET")
        get_settings.cache_clear()


# --------------------------------------------------------------------------- cron


async def test_cron_endpoint_requires_its_secret(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = flow.client
    assert (await c.get("/internal/cron/notifications")).status_code == 404  # no secret set
    monkeypatch.setenv("CRON_SECRET", "cron-test-secret-value")
    get_settings.cache_clear()
    try:
        r = await c.get("/internal/cron/notifications", headers={"Authorization": "Bearer nope"})
        assert r.status_code == 401
        await flow.to("hired")
        await say(flow, flow.student, "hi")
        fake().sent.clear()
        r = await c.get(
            "/internal/cron/notifications",
            headers={"Authorization": "Bearer cron-test-secret-value"},
        )
        assert r.status_code == 200 and r.json()["sent"] == 0  # chat email not due yet
    finally:
        monkeypatch.delenv("CRON_SECRET")
        get_settings.cache_clear()


def test_smtp_only_when_fully_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings
    from app.providers.email import build_message

    assert not Settings(smtp_host="smtp.example.org", smtp_user="u").smtp_configured
    s = Settings(
        smtp_host="smtp.example.org",
        smtp_user="u",
        smtp_password="p",
        smtp_from="StudyHelp <hi@example.org>",
    )
    assert s.smtp_configured
    msg = build_message(
        s.smtp_from,
        notifications.OutgoingEmail(to="a@b.c", subject="S", text="plain", html="<p>h</p>"),
    )
    assert msg.is_multipart() and msg["Subject"] == "S"
    assert msg["Reply-To"] is None
    replied = build_message(
        s.smtp_from,
        notifications.OutgoingEmail(to="a@b.c", subject="S", text="plain", html="<p>h</p>"),
        "help@example.org",
    )
    assert replied["Reply-To"] == "help@example.org"


async def test_a_failing_email_never_fails_the_offer(flow: Flow, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Production once had no access to auth.users: every offer 500'd because the email
    # lookup raised inside the request. Queueing is a side effect and must stay one.
    async def boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise RuntimeError("email lookup unavailable")

    monkeypatch.setattr(notifications, "_queue", boom)
    await flow.to("hired")  # offer + hire both still succeed
    assert mails_to(flow.student) == [] and mails_to(flow.tutor) == []


async def test_browser_roles_cannot_look_up_emails(db) -> None:  # type: ignore[no-untyped-def]
    for role in ("anon", "authenticated"):
        assert not await db.fetchval(
            "select has_function_privilege($1, 'public.user_email(uuid)', 'execute')", role
        )


def test_app_code_never_reads_the_auth_schema_directly() -> None:
    # Supabase denies app roles the auth schema; use public.user_email() instead.
    from pathlib import Path

    app = Path(__file__).resolve().parents[2] / "app"
    hits = [p.name for p in app.rglob("*.py") if "auth.users" in p.read_text(encoding="utf-8")]
    assert hits == [], hits
