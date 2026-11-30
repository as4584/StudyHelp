import uuid
from datetime import date
from pathlib import Path

import asyncpg
import httpx
import pytest

from app.services.policies import RULE_COUNTS, VERSIONS
from tests.conftest import BOT_TOKEN, Flow, User, UserFactory, make_token

TUTOR_RULES = [True] * RULE_COUNTS["tutor_agreement"]
STUDENT_RULES = [True] * RULE_COUNTS["student_policy"]


def _years_ago(n: int) -> str:
    t = date.today()
    return t.replace(year=t.year - n).isoformat()


async def _guardian(make_user: UserFactory, email: str = "lani@example.com") -> User:
    """A guardian account signed in (confirmed email) as `email`."""
    return await make_user("guardian", email=email)


async def _decide(client: httpx.AsyncClient, g: User, student: User, verb: str) -> int:
    r = await client.post(f"/guardian/consents/{student.id}/{verb}", headers=g.h)
    return r.status_code


async def _new_login(db: asyncpg.Connection) -> dict[str, str]:
    uid = uuid.uuid4()
    await db.execute("insert into auth.users(id) values ($1)", uid)
    return {"Authorization": f"Bearer {make_token(str(uid))}"}


async def test_no_account_without_accepting_the_policy(
    client: httpx.AsyncClient, db: asyncpg.Connection
) -> None:
    h = await _new_login(db)
    base = {
        "bot_token": BOT_TOKEN,
        "role": "tutor",
        "display_name": "Ana",
        "preferred_language": "en",
    }
    assert (await client.post("/me/onboard", headers=h, json=base)).status_code == 422
    unchecked = {**base, "policy": {"agree": False, "full_name": "Ana Lopez"}}
    assert (await client.post("/me/onboard", headers=h, json=unchecked)).status_code == 422
    assert (await client.get("/me", headers=h)).status_code == 403  # still no account


async def test_tutor_signature_is_recorded_and_exported(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    h = await _new_login(db)
    r = await client.post(
        "/me/onboard",
        headers=h,
        json={
            "role": "tutor",
            "bot_token": BOT_TOKEN,
            "display_name": "Ana",
            "preferred_language": "en",
            "policy": {"agree": True, "full_name": "  Ana María Lopez ", "rules": TUTOR_RULES},
        },
    )
    assert r.status_code == 201, r.text
    policy = r.json()["policy"]
    assert policy["accepted"] and policy["ready"] and policy["policy"] == "tutor_agreement"
    assert policy["accepted_name"] == "Ana María Lopez"

    admin = await make_user("admin")
    rows = (await client.get("/admin/policy-acceptances", headers=admin.h)).json()
    row = next(x for x in rows if x["full_name"] == "Ana María Lopez")
    assert row["policy"] == "tutor_agreement" and row["accepted_by"] == "user"
    assert row["email"].endswith("@test.local") and row["policy_version"] and row["accepted_at"]
    assert row["account_name"] == "Ana" and row["role"] == "tutor"

    student = await make_user("student")
    r = await client.get("/admin/policy-acceptances", headers=student.h)
    assert r.status_code == 403


async def test_tutor_cannot_send_offers_until_signed(flow: Flow, make_user: UserFactory) -> None:
    await flow.post_task()
    unsigned = await make_user("tutor", policy=False)
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/bids", headers=unsigned.h, json={"amount_cents": 2000}
    )
    assert r.status_code == 403 and "Contractor Agreement" in r.text
    me = (await flow.client.get("/me", headers=unsigned.h)).json()
    assert me["policy"]["accepted"] is False and me["policy"]["ready"] is False

    r = await flow.client.post(
        "/me/policy",
        headers=unsigned.h,
        json={"agree": True, "full_name": "Lee Park", "rules": TUTOR_RULES},
    )
    assert r.status_code == 200 and r.json()["policy"]["ready"]
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/bids", headers=unsigned.h, json={"amount_cents": 2000}
    )
    assert r.status_code == 201, r.text


async def test_student_needs_date_of_birth(
    client: httpx.AsyncClient, db: asyncpg.Connection
) -> None:
    h = await _new_login(db)
    r = await client.post(
        "/me/onboard",
        headers=h,
        json={
            "role": "student",
            "bot_token": BOT_TOKEN,
            "display_name": "Kai",
            "preferred_language": "en",
            "policy": {"agree": True, "full_name": "Kai Moana", "rules": STUDENT_RULES},
        },
    )
    assert r.status_code == 409 and "date of birth" in r.text
    assert (await client.get("/me", headers=h)).status_code == 403  # nothing half-created


async def test_minor_cannot_book_until_guardian_consents(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    student = await make_user("student", policy=False)
    tutor = await make_user("tutor")
    flow = Flow(client, student, tutor)
    minor = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
    }

    r = await client.post("/me/policy", headers=student.h, json=minor)
    assert r.status_code == 409 and "parent or guardian" in r.text

    # The student ticking "consent" for a guardian they typed in is only a request.
    guardian = {"guardian_name": "Lani Moana", "guardian_email": "lani@example.com"}
    r = await client.post(
        "/me/policy", headers=student.h, json={**minor, **guardian, "guardian_consent": True}
    )
    assert r.status_code == 200, r.text
    p = r.json()["policy"]
    assert p["accepted"] and p["minor"] and not p["guardian_consent"] and not p["ready"]
    assert p["guardian_consent_status"] == "pending"

    await flow.post_task()  # a minor may still post a request...
    # ...but no tutor sees it or can offer on it until the guardian approves.
    feed = (await client.get("/tasks?scope=open", headers=tutor.h)).json()
    assert flow.task_id not in [x["id"] for x in feed]
    assert (await client.get(f"/tasks/{flow.task_id}", headers=tutor.h)).status_code == 404
    r = await client.post(
        f"/tasks/{flow.task_id}/bids", headers=tutor.h, json={"amount_cents": 2000, "message": "hi"}
    )
    assert r.status_code == 404

    admin = await make_user("admin")
    rows = (await client.get("/admin/policy-acceptances", headers=admin.h)).json()
    mine = {x["accepted_by"]: x for x in rows if x["user_id"] == str(student.id)}
    assert mine["user"]["full_name"] == "Kai Moana" and mine["user"]["guardian_status"] is None
    assert mine["guardian"]["full_name"] == "Lani Moana"
    assert mine["guardian"]["email"] == "lani@example.com"
    assert mine["guardian"]["guardian_status"] == "pending"
    assert mine["guardian"]["guardian_verified_at"] is None

    # Nobody but the guardian, signed in with the email on record, can approve.
    stranger = await _guardian(make_user, "someone@example.com")
    assert await _decide(client, stranger, student, "approve") == 404
    assert await _decide(client, student, student, "approve") == 403  # not a guardian account
    assert await _decide(client, tutor, student, "approve") == 403
    assert (await client.get("/guardian/consents", headers=stranger.h)).json() == []
    assert not (await client.get("/me", headers=student.h)).json()["policy"]["ready"]

    lani = await _guardian(make_user, "  LANI@Example.com ")
    reqs = (await client.get("/guardian/consents", headers=lani.h)).json()
    assert [(x["student_id"], x["status"]) for x in reqs] == [(str(student.id), "pending")]
    assert await _decide(client, lani, student, "approve") == 204
    assert await _decide(client, lani, student, "approve") == 204  # idempotent
    p = (await client.get("/me", headers=student.h)).json()["policy"]
    assert p["ready"] and p["guardian_consent"] and p["guardian_consent_status"] == "verified"
    assert p["guardian_consent_at"]
    assert (await client.get("/guardian/consents", headers=lani.h)).json() == []
    feed = (await client.get("/tasks?scope=open", headers=tutor.h)).json()
    assert flow.task_id in [x["id"] for x in feed]  # visible once approved
    await flow.bid()
    await flow.hire()

    rows = (await client.get("/admin/policy-acceptances", headers=admin.h)).json()
    g = next(x for x in rows if x["user_id"] == str(student.id) and x["accepted_by"] == "guardian")
    assert g["guardian_status"] == "verified" and g["guardian_verified_by"] == str(lani.id)
    assert g["guardian_verified_at"]
    # Approving also links the guardian to follow the student's sessions.
    links = (await client.get("/me/guardians", headers=student.h)).json()
    assert [(x["guardian_email"], x["status"]) for x in links] == [("lani@example.com", "active")]


async def test_guardian_decline_blocks_booking(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    student = await make_user("student", policy=False)
    flow = Flow(client, student, await make_user("tutor"))
    body = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
        "guardian_name": "Lani Moana",
        "guardian_email": "lani@example.com",
    }
    assert (await client.post("/me/policy", headers=student.h, json=body)).status_code == 200
    lani = await _guardian(make_user)
    assert await _decide(client, lani, student, "approve") == 204
    await flow.to("bid")  # an offer made while consent stood...
    assert await _decide(client, lani, student, "decline") == 204
    p = (await client.get("/me", headers=student.h)).json()["policy"]
    assert not p["ready"] and p["guardian_consent_status"] == "declined"
    r = await client.post(
        f"/tasks/{flow.task_id}/hire", headers=student.h, json={"bid_id": flow.bid_id}
    )
    assert r.status_code == 403 and "guardian" in r.text
    r = await client.post("/me/policy/guardian/resend", headers=student.h)
    assert r.status_code == 409  # nothing pending to resend
    reqs = (await client.get("/guardian/consents", headers=lani.h)).json()
    assert [x["status"] for x in reqs] == ["declined"]

    # The guardian can change their mind, and can withdraw consent later.
    assert await _decide(client, lani, student, "approve") == 204
    assert (await client.get("/me", headers=student.h)).json()["policy"]["ready"]
    assert await _decide(client, lani, student, "decline") == 204
    p = (await client.get("/me", headers=student.h)).json()["policy"]
    assert not p["ready"] and p["guardian_consent_status"] == "declined"


async def test_consent_from_before_verification_must_be_reverified(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    """Rows that already had (self-attested) guardian consent are legacy-unverified."""
    student = await make_user("student")
    await db.execute(
        "update profiles set date_of_birth = $2, guardian_name = 'Lani Moana',"
        " guardian_email = 'lani@example.com' where id = $1",
        student.id,
        date.fromisoformat(_years_ago(15)),
    )
    await db.execute(
        "insert into policy_acceptances(user_id, policy, policy_version, accepted_by,"
        " full_name, email) values ($1, 'student_policy', $2, 'guardian', 'Lani Moana',"
        " 'lani@example.com')",
        student.id,
        VERSIONS["student_policy"],
    )
    p = (await client.get("/me", headers=student.h)).json()["policy"]
    assert not p["ready"] and p["guardian_consent_status"] == "pending"
    lani = await _guardian(make_user)
    assert await _decide(client, lani, student, "approve") == 204
    assert (await client.get("/me", headers=student.h)).json()["policy"]["ready"]

    # Approval is for one policy version: a new version needs the guardian again.
    await db.execute(
        "update profiles set guardian_consent_version = 'old' where id = $1", student.id
    )
    p = (await client.get("/me", headers=student.h)).json()["policy"]
    assert not p["ready"] and p["guardian_consent_status"] == "pending"


async def test_guardian_is_emailed_and_resend_is_limited(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    student = await make_user("student", policy=False)
    body = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
        "guardian_name": "Lani Moana",
        "guardian_email": "Lani@Example.com",
    }
    assert (await client.post("/me/policy", headers=student.h, json=body)).status_code == 200

    async def queued() -> list[str]:
        rows = await db.fetch(
            "select to_email from notification_outbox where kind = 'guardian_consent_request'"
            " and dedupe_key like $1",
            f"guardian_consent:{student.id}:%",
        )
        return [r["to_email"] for r in rows]

    assert await queued() == ["lani@example.com"]
    # Not straight away: the same address isn't emailed again within a few minutes.
    r = await client.post("/me/policy/guardian/resend", headers=student.h)
    assert r.status_code == 429 and "few minutes" in r.text
    await db.execute("update notification_outbox set created_at = now() - interval '11 minutes'")
    r = await client.post("/me/policy/guardian/resend", headers=student.h)
    assert r.status_code == 200, r.text
    assert len(await queued()) == 2
    r = await client.post("/me/policy/guardian/resend", headers=student.h)
    assert r.status_code == 409 and "last hour" in r.text
    assert len(await queued()) == 2


async def test_adult_student_books_without_guardian(flow: Flow, make_user: UserFactory) -> None:
    adult = await make_user("student", policy=False)
    r = await flow.client.post(
        "/me/policy",
        headers=adult.h,
        json={
            "agree": True,
            "full_name": "Rae Smith",
            "date_of_birth": _years_ago(19),
            "rules": STUDENT_RULES,
        },
    )
    p = r.json()["policy"]
    assert p["ready"] and not p["minor"]


async def test_unaccepted_student_cannot_book(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    flow = Flow(client, await make_user("student", policy=False), await make_user("tutor"))
    await flow.to("bid")
    r = await client.post(
        f"/tasks/{flow.task_id}/hire", headers=flow.student.h, json={"bid_id": flow.bid_id}
    )
    assert r.status_code == 403 and "Student and Parent Policy" in r.text


async def test_future_birth_date_rejected(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    s = await make_user("student", policy=False)
    t = date.today()
    r = await client.post(
        "/me/policy",
        headers=s.h,
        json={
            "agree": True,
            "full_name": "Rae Smith",
            "rules": STUDENT_RULES,
            "date_of_birth": t.replace(year=t.year + 1).isoformat(),
        },
    )
    assert r.status_code == 409


async def test_acceptances_are_append_only(db: asyncpg.Connection, make_user: UserFactory) -> None:
    await make_user("tutor")
    with pytest.raises(asyncpg.RaiseError, match="append-only"):
        await db.execute("update policy_acceptances set full_name = 'Someone Else'")
    with pytest.raises(asyncpg.RaiseError, match="append-only"):
        await db.execute("delete from policy_acceptances")


async def test_students_must_be_13_or_older(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    s = await make_user("student", policy=False)
    body = {
        "agree": True,
        "full_name": "Kid Tester",
        "rules": STUDENT_RULES,
        "guardian_name": "Pat Tester",
        "guardian_email": "pat@example.com",
        "guardian_consent": True,
    }
    r = await client.post("/me/policy", headers=s.h, json={**body, "date_of_birth": _years_ago(12)})
    assert r.status_code == 409 and "13 or older" in r.text
    # The failed check is remembered: typing an older date afterwards is refused.
    r = await client.post("/me/policy", headers=s.h, json={**body, "date_of_birth": _years_ago(13)})
    assert r.status_code == 403 and "13 or older" in r.text
    assert not (await client.get("/me", headers=s.h)).json()["policy"]["accepted"]
    # A different 13-year-old who gets it right first time is fine.
    s2 = await make_user("student", policy=False)
    r = await client.post(
        "/me/policy", headers=s2.h, json={**body, "date_of_birth": _years_ago(13)}
    )
    assert r.status_code == 200 and r.json()["policy"]["accepted"]


async def test_every_rule_must_be_checked(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    t = await make_user("tutor", policy=False)
    body = {"agree": True, "full_name": "Lee Park"}
    for rules in ([], [True] * (len(TUTOR_RULES) - 1), [*TUTOR_RULES[:-1], False]):
        r = await client.post("/me/policy", headers=t.h, json={**body, "rules": rules})
        assert r.status_code == 409 and "each rule" in r.text
    assert (await client.post("/me/policy", headers=t.h, json=body)).status_code == 422


async def test_blank_or_one_letter_names_are_rejected_cleanly(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    t = await make_user("tutor", policy=False)
    for name in ("   ", " a ", ""):
        body = {"agree": True, "full_name": name, "rules": TUTOR_RULES}
        assert (await client.post("/me/policy", headers=t.h, json=body)).status_code == 422
        h = await _new_login(db)
        onboard = {
            "bot_token": BOT_TOKEN,
            "role": "tutor",
            "display_name": "Ana",
            "preferred_language": "en",
        }
        r = await client.post("/me/onboard", headers=h, json={**onboard, "policy": body})
        assert r.status_code == 422


async def test_guardian_email_cannot_be_the_students_own(
    client: httpx.AsyncClient, db: asyncpg.Connection
) -> None:
    uid = uuid.uuid4()
    await db.execute("insert into auth.users(id) values ($1)", uid)
    h = {"Authorization": f"Bearer {make_token(str(uid), email='kai@example.com')}"}
    body = {
        "role": "student",
        "bot_token": BOT_TOKEN,
        "display_name": "Kai",
        "preferred_language": "en",
        "policy": {
            "agree": True,
            "full_name": "Kai Moana",
            "date_of_birth": _years_ago(15),
            "rules": STUDENT_RULES,
            "guardian_name": "Lani Moana",
            "guardian_email": "  KAI@example.com ",
            "guardian_consent": True,
        },
    }
    r = await client.post("/me/onboard", headers=h, json=body)
    assert r.status_code == 409 and "their own" in r.text
    body["policy"]["guardian_email"] = "lani@example.com"  # type: ignore[index]
    assert (await client.post("/me/onboard", headers=h, json=body)).status_code == 201


async def test_guardian_consent_later_needs_only_the_guardian(
    client: httpx.AsyncClient, make_user: UserFactory
) -> None:
    s = await make_user("student", policy=False)
    other = await make_user("student", policy=False)
    consent = {"consent": True, "guardian_name": "Lani Moana", "guardian_email": "lani@example.com"}
    r = await client.post("/me/policy/guardian", headers=s.h, json=consent)
    assert r.status_code == 409 and "first" in r.text  # nothing accepted yet

    minor = {
        "agree": True,
        "full_name": "Kai Moana",
        "date_of_birth": _years_ago(15),
        "rules": STUDENT_RULES,
        "guardian_name": "Lani Moana",
        "guardian_email": "lani@example.com",
    }
    assert (await client.post("/me/policy", headers=s.h, json=minor)).status_code == 200
    r = await client.post("/me/policy/guardian", headers=s.h, json={**consent, "consent": False})
    assert r.status_code == 422
    # Before the guardian approves, the student may correct who their guardian is.
    typo = {**consent, "guardian_email": "lanni@example.com"}
    r = await client.post("/me/policy/guardian", headers=s.h, json=typo)
    p = r.json()["policy"]
    assert p["guardian_email"] == "lanni@example.com" and not p["ready"]
    r = await client.post("/me/policy/guardian", headers=s.h, json=consent)
    p = r.json()["policy"]
    assert r.status_code == 200 and not p["ready"] and p["guardian_consent_status"] == "pending"
    assert await _decide(client, await _guardian(make_user), s, "approve") == 204

    # Once the guardian has approved, they can't be swapped for someone else.
    swap = {"guardian_name": "Some One", "guardian_email": "someone@example.com"}
    r = await client.post("/me/policy/guardian", headers=s.h, json={**consent, **swap})
    p = r.json()["policy"]
    assert p["guardian_name"] == "Lani Moana" and p["guardian_email"] == "lani@example.com"
    r = await client.post("/me/policy", headers=s.h, json={**minor, **swap})
    p = r.json()["policy"]
    assert p["guardian_name"] == "Lani Moana" and p["guardian_email"] == "lani@example.com"
    assert p["ready"] and p["guardian_consent_status"] == "verified"  # re-accepting keeps it

    adult = {**minor, "date_of_birth": _years_ago(20)}
    assert (await client.post("/me/policy", headers=other.h, json=adult)).status_code == 200
    r = await client.post("/me/policy/guardian", headers=other.h, json=consent)
    assert r.status_code == 409 and "under 18" in r.text


async def test_hire_needs_the_tutor_signed_on_the_current_version(
    flow: Flow, db: asyncpg.Connection
) -> None:
    await flow.to("bid")
    # The agreement is republished: the tutor's signature is on an older version only.
    await db.execute("alter table policy_acceptances disable trigger user")
    await db.execute(
        "update policy_acceptances set policy_version = 'old' where user_id = $1", flow.tutor.id
    )
    await db.execute("alter table policy_acceptances enable trigger user")
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/hire", headers=flow.student.h, json={"bid_id": flow.bid_id}
    )
    assert r.status_code == 409 and "Tutor Agreement" in r.text


def test_api_and_web_agree_on_policy_versions_and_rules() -> None:
    """policies.ts holds the text people actually read; the API must gate on the same version."""
    src = (Path(__file__).parents[3] / "web/src/content/policies.ts").read_text(encoding="utf-8")
    for policy, version in VERSIONS.items():
        assert f'"{version}"' in src, policy
    assert src.count('label: "') == sum(RULE_COUNTS.values())


async def test_a_name_of_only_spaces_is_not_a_name(
    client: httpx.AsyncClient, db: asyncpg.Connection, make_user: UserFactory
) -> None:
    h = await _new_login(db)
    policy = {"agree": True, "full_name": "Ana Lopez", "rules": TUTOR_RULES}
    body = {
        "bot_token": BOT_TOKEN,
        "role": "tutor",
        "display_name": "   ",
        "preferred_language": "en",
        "policy": policy,
    }
    assert (await client.post("/me/onboard", headers=h, json=body)).status_code == 422
    r = await client.post("/me/onboard", headers=h, json={**body, "display_name": "  Ana  "})
    assert r.status_code == 201 and r.json()["profile"]["display_name"] == "Ana"
    s = await make_user("student")
    assert (await client.patch("/me", headers=s.h, json={"display_name": "\t "})).status_code == 422
