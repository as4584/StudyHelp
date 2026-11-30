"""Guardian (parent) access: invited by email, linked by signing in with that email, then
strictly read-only and strictly limited to their own linked child. Never chat messages."""

import uuid
from datetime import date

import asyncpg
import httpx

from app.providers.email import FakeEmailProvider, get_email_provider
from app.services import notifications
from app.services.policies import RULE_COUNTS
from tests.conftest import BOT_TOKEN, Flow, User, UserFactory, make_token

PARENT = "parent@example.com"


async def guardian(make_user: UserFactory, email: str = PARENT) -> User:
    return await make_user("guardian", email=email)


async def link(flow: Flow, g: User, email: str = PARENT) -> str:
    r = await flow.client.post("/me/guardians", headers=flow.student.h, json={"email": email})
    assert r.status_code == 201, r.text
    link_id = r.json()["id"]
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=g.h)
    assert r.status_code == 204, r.text
    return link_id


def sent_to(addr: str) -> list:  # type: ignore[type-arg]
    """Mail the fake provider sent to `addr`; "" returns the provider's own list."""
    p = get_email_provider()
    assert isinstance(p, FakeEmailProvider)
    return p.sent if not addr else [m for m in p.sent if m.to == addr]


async def test_invite_queues_one_email_and_is_idempotent(
    flow: Flow, db: asyncpg.Connection
) -> None:
    sent_to("").clear()  # the fake provider is shared across tests
    r = await flow.client.post(
        "/me/guardians", headers=flow.student.h, json={"email": " Parent@Example.com "}
    )
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "pending" and r.json()["guardian_email"] == PARENT
    again = await flow.client.post("/me/guardians", headers=flow.student.h, json={"email": PARENT})
    assert again.json()["id"] == r.json()["id"]
    listed = (await flow.client.get("/me/guardians", headers=flow.student.h)).json()
    assert [g["id"] for g in listed] == [r.json()["id"]]
    # Exactly one outbox row, addressed to the email (no account behind it yet).
    rows = await db.fetch(
        "select user_id, to_email from notification_outbox where kind = $1", "guardian_invite"
    )
    assert [(x["user_id"], x["to_email"]) for x in rows] == [(None, PARENT)]
    await notifications.deliver_due()
    await notifications.deliver_due()  # a second run never resends
    [mail] = sent_to(PARENT)
    assert "invited you to follow" in mail.subject and "/guardian" in mail.text
    assert "List-Unsubscribe" not in mail.headers  # no account, no preferences to point at
    assert "private messages" in mail.text


async def test_invite_email_follows_the_students_language(
    flow: Flow, make_user: UserFactory
) -> None:
    sent_to("").clear()
    s = await make_user("student", lang="es")
    r = await flow.client.post("/me/guardians", headers=s.h, json={"email": "mama@example.com"})
    assert r.status_code == 201
    await notifications.deliver_due()
    [mail] = sent_to("mama@example.com")
    assert "te invitó" in mail.subject


async def test_guardians_get_no_account_emails(flow: Flow, make_user: UserFactory) -> None:
    """Guardians have no notification kinds: never chat/message emails."""
    assert notifications.kinds_for("guardian") == []
    g = await guardian(make_user)
    r = await flow.client.get("/me/notifications", headers=g.h)
    assert r.status_code == 200 and r.json()["items"] == []
    # Even if called directly, a chat email to a guardian is refused by kind/role.
    assert "guardian" not in notifications.KINDS["new_message"]


async def test_student_cannot_invite_themselves(flow: Flow) -> None:
    own = f"{str(flow.student.id)[:8]}@test.local"  # the email in the student's token
    r = await flow.client.post("/me/guardians", headers=flow.student.h, json={"email": own})
    assert r.status_code == 409


async def test_only_students_invite(flow: Flow, make_user: UserFactory) -> None:
    g = await guardian(make_user)
    for who in (flow.tutor, g, await make_user("admin")):
        r = await flow.client.post("/me/guardians", headers=who.h, json={"email": "x@example.com"})
        assert r.status_code == 403
        assert (await flow.client.get("/me/guardians", headers=who.h)).status_code == 403


async def test_only_the_invited_email_can_accept(flow: Flow, make_user: UserFactory) -> None:
    r = await flow.client.post("/me/guardians", headers=flow.student.h, json={"email": PARENT})
    link_id = r.json()["id"]
    stranger = await guardian(make_user, "someone@example.com")
    assert (await flow.client.get("/guardian/invites", headers=stranger.h)).json() == []
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=stranger.h)
    assert r.status_code == 404
    # No email in the token: nothing to match.
    g0 = await make_user("guardian")
    no_mail = User(g0.id, "guardian", make_token(str(g0.id), email=None))
    assert (await flow.client.get("/guardian/invites", headers=no_mail.h)).json() == []
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=no_mail.h)
    assert r.status_code == 404
    # A student or tutor with that email is not a guardian account.
    s = await make_user("student")
    as_student = User(s.id, "student", make_token(str(s.id), email=PARENT))
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=as_student.h)
    assert r.status_code == 403

    g = await guardian(make_user, "PARENT@example.com")  # case doesn't matter
    invites = (await flow.client.get("/guardian/invites", headers=g.h)).json()
    assert [i["id"] for i in invites] == [link_id]
    assert invites[0]["student_name"] == (await _name(flow))
    assert (
        await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=g.h)
    ).status_code == 204
    # Accepted once: it can't be taken over by a second account with the same email.
    g2 = await guardian(make_user)
    r = await flow.client.post(f"/guardian/invites/{link_id}/accept", headers=g2.h)
    assert r.status_code == 404


async def _name(flow: Flow) -> str:
    return (await flow.client.get("/me", headers=flow.student.h)).json()["profile"]["display_name"]


async def test_linked_guardian_reads_schedule_spending_and_shared_recaps(
    flow: Flow, make_user: UserFactory
) -> None:
    g = await guardian(make_user)
    await flow.to("delivered")
    await link(flow, g)

    kids = (await flow.client.get("/guardian/children", headers=g.h)).json()
    assert len(kids) == 1 and kids[0]["student_id"] == str(flow.student.id)
    assert kids[0]["sessions"] == 1 and kids[0]["spent_cents"] == 2000

    r = await flow.client.get(f"/guardian/children/{flow.student.id}/sessions", headers=g.h)
    assert r.status_code == 200, r.text
    [s] = r.json()
    assert s["status"] == "delivered" and s["paid_cents"] == 2000 and s["tip_cents"] == 0
    assert s["tutor_name"] and s["title"] == "Help me understand derivatives"
    assert s["recap"] is None  # the tutor's draft is not shared yet
    # Nothing private: no description, delivery note, chat or files.
    assert not {"description", "delivery_note", "messages", "conversation_id"} & set(s)

    r = await flow.client.put(
        f"/tasks/{flow.task_id}/recap",
        headers=flow.tutor.h,
        json={"topics": "- Chain rule", "next_steps": "- Practise", "share": True},
    )
    assert r.status_code == 200
    [s] = (
        await flow.client.get(f"/guardian/children/{flow.student.id}/sessions", headers=g.h)
    ).json()
    assert s["recap"]["topics"] == "- Chain rule" and s["recap"]["can_edit"] is False


async def test_guardian_sees_only_their_linked_child(flow: Flow, make_user: UserFactory) -> None:
    g = await guardian(make_user)
    await flow.to("paid")
    await link(flow, g)
    # Another student's sessions, and a student who invited someone else.
    other = Flow(flow.client, await make_user("student"), flow.tutor)
    await other.to("paid")
    other_parent = await guardian(make_user, "other@example.com")
    await link(other, other_parent, "other@example.com")

    r = await flow.client.get(f"/guardian/children/{other.student.id}/sessions", headers=g.h)
    assert r.status_code == 404
    r = await flow.client.get(f"/guardian/children/{uuid.uuid4()}/sessions", headers=g.h)
    assert r.status_code == 404
    kids = (await flow.client.get("/guardian/children", headers=g.h)).json()
    assert [k["student_id"] for k in kids] == [str(flow.student.id)]
    # A guardian with no link sees nothing at all.
    lone = await guardian(make_user, "lone@example.com")
    assert (await flow.client.get("/guardian/children", headers=lone.h)).json() == []
    r = await flow.client.get(f"/guardian/children/{flow.student.id}/sessions", headers=lone.h)
    assert r.status_code == 404


async def test_guardian_routes_are_for_guardians_only(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("paid")
    for who in (flow.student, flow.tutor, await make_user("admin")):
        for url in (
            "/guardian/invites",
            "/guardian/children",
            f"/guardian/children/{flow.student.id}/sessions",
        ):
            assert (await flow.client.get(url, headers=who.h)).status_code == 403, url


async def test_guardian_has_no_write_actions_and_no_chat(
    flow: Flow, make_user: UserFactory
) -> None:
    g = await guardian(make_user)
    await flow.to("delivered")
    await link(flow, g)
    t = flow.task_id
    c = flow.conversation_id
    writes = [
        (
            "POST",
            "/tasks",
            {
                "subject": "M",
                "title": "x" * 10,
                "description": "y" * 10,
                "budget_cents": 2000,
                "honor_code_ack": True,
            },
        ),
        ("POST", f"/tasks/{t}/cancel", None),
        ("POST", f"/tasks/{t}/bids", {"amount_cents": 2000, "message": "hi"}),
        ("POST", f"/tasks/{t}/hire", {"bid_id": flow.bid_id}),
        ("POST", f"/tasks/{t}/deliver", {"note": "done"}),
        ("POST", f"/tasks/{t}/review", {"rating": 5, "comment": ""}),
        ("POST", f"/tasks/{t}/disputes", {"reason": "not happy with this at all"}),
        ("POST", f"/tasks/{t}/checkout", None),
        ("POST", f"/tasks/{t}/release", None),
        ("POST", f"/tasks/{t}/tips", {"amount_cents": 500}),
        ("PUT", f"/tasks/{t}/recap", {"topics": "a", "next_steps": "b"}),
        ("POST", f"/tasks/{t}/recap/generate", None),
        ("PUT", f"/tasks/{t}/whiteboard", {"scene": {"elements": []}, "base_version": 0}),
        ("POST", f"/conversations/{c}/messages", {"body": "hello"}),
        ("POST", f"/conversations/{c}/read", None),
        ("POST", f"/tasks/{t}/video/join", None),
        ("POST", f"/tasks/{t}/video/end", None),
        ("POST", "/me/guardians", {"email": "x@example.com"}),
        ("POST", "/ai/chats", {"subject": "Math"}),
        ("POST", "/premium/checkout", None),
    ]
    for method, url, body in writes:
        r = await flow.client.request(method, url, headers=g.h, json=body)
        assert r.status_code in (403, 404, 422), (method, url, r.status_code)
        assert r.status_code != 422 or url == "/tasks", (method, url, r.text)
    # Reads that would expose private session content: denied too.
    for url in (
        f"/tasks/{t}",
        f"/tasks/{t}/conversation",
        f"/conversations/{c}/messages",
        f"/tasks/{t}/files",
        f"/tasks/{t}/whiteboard",
        f"/tasks/{t}/recap",
        f"/tasks/{t}/payment",
        f"/tasks/{t}/bids",
    ):
        r = await flow.client.get(url, headers=g.h)
        assert r.status_code in (403, 404), (url, r.status_code)
    # The task lists show a guardian nothing (they use /guardian instead).
    for scope in ("mine", "open"):
        r = await flow.client.get(f"/tasks?scope={scope}", headers=g.h)
        assert r.status_code == 200 and r.json() == []
    # Nothing changed.
    r = await flow.client.get(f"/tasks/{t}", headers=flow.student.h)
    assert r.json()["status"] == "delivered"


async def test_revoking_ends_access(
    flow: Flow, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    g = await guardian(make_user)
    await flow.to("paid")
    link_id = await link(flow, g)
    r = await flow.client.delete(f"/me/guardians/{link_id}", headers=flow.student.h)
    assert r.status_code == 204
    assert (await flow.client.get("/guardian/children", headers=g.h)).json() == []
    r = await flow.client.get(f"/guardian/children/{flow.student.id}/sessions", headers=g.h)
    assert r.status_code == 404
    # Only the student can revoke their own links.
    await db.execute("update notification_outbox set created_at = now() - interval '11 minutes'")
    link2 = (
        await flow.client.post("/me/guardians", headers=flow.student.h, json={"email": PARENT})
    ).json()["id"]
    other = await make_user("student")
    assert (await flow.client.delete(f"/me/guardians/{link2}", headers=other.h)).status_code == 404
    assert (await flow.client.delete(f"/me/guardians/{link2}", headers=g.h)).status_code == 403


async def test_guardian_consent_invites_the_guardian(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    student = await make_user("student", policy=False)
    t = date.today()
    body = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": t.replace(year=t.year - 15).isoformat(),
        "rules": [True] * RULE_COUNTS["student_policy"],
        "guardian_name": "Lani Moana",
        "guardian_email": "lani@example.com",
        "guardian_consent": True,
    }
    r = await client.post("/me/policy", headers=student.h, json=body)
    assert r.status_code == 200, r.text
    links = (await client.get("/me/guardians", headers=student.h)).json()
    assert [(x["guardian_email"], x["status"]) for x in links] == [("lani@example.com", "pending")]


async def test_adult_policy_acceptance_invites_no_one(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    student = await make_user("student", policy=False)
    body = {
        "agree": True,
        "full_name": "Ada Adult",
        "date_of_birth": "1990-01-01",
        "rules": [True] * RULE_COUNTS["student_policy"],
    }
    assert (await client.post("/me/policy", headers=student.h, json=body)).status_code == 200
    assert (await client.get("/me/guardians", headers=student.h)).json() == []


async def test_guardian_onboards_without_a_policy(
    client: httpx.AsyncClient, db: asyncpg.Connection
) -> None:
    uid = uuid.uuid4()
    await db.execute("insert into auth.users(id) values ($1)", uid)
    h = {"Authorization": f"Bearer {make_token(str(uid), email=PARENT)}"}
    r = await client.post(
        "/me/onboard",
        headers=h,
        json={
            "role": "guardian",
            "display_name": "Lani",
            "preferred_language": "en",
            "bot_token": BOT_TOKEN,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["profile"]["role"] == "guardian" and r.json()["policy"]["ready"]
    # Students and tutors still can't skip their policy.
    uid2 = uuid.uuid4()
    await db.execute("insert into auth.users(id) values ($1)", uid2)
    h2 = {"Authorization": f"Bearer {make_token(str(uid2))}"}
    r = await client.post(
        "/me/onboard",
        headers=h2,
        json={
            "role": "student",
            "display_name": "Kai",
            "preferred_language": "en",
            "bot_token": BOT_TOKEN,
        },
    )
    assert r.status_code == 422
    # Admin is still never self-assignable.
    r = await client.post(
        "/me/onboard",
        headers=h2,
        json={
            "role": "admin",
            "display_name": "Kai",
            "preferred_language": "en",
            "bot_token": BOT_TOKEN,
        },
    )
    assert r.status_code == 422
