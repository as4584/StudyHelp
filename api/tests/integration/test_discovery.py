"""Tutor discovery filters, "book again" invitations and the admin dashboard numbers."""

import uuid

import pytest

from tests.conftest import Flow, UserFactory


def ids(r) -> list[str]:  # type: ignore[no-untyped-def]
    assert r.status_code == 200, r.text
    return [t["user_id"] for t in r.json()]


async def test_directory_filters_by_language_price_name_and_sorts(
    client, make_user: UserFactory, db
) -> None:  # type: ignore[no-untyped-def]
    student = await make_user("student")
    ana = await make_user("tutor", lang="es", name="Ana Lopez")
    bo = await make_user("tutor", lang="en", name="Bo Chen")
    cy = await make_user("tutor", lang="es", name="Cy 100%")
    await make_user("tutor", lang="es", tutor_status="pending")
    for u, rate, years in ((ana, 1500, 3), (bo, 3000, 10), (cy, 4500, None)):
        await db.execute(
            "update tutor_profiles set hourly_rate_cents=$2, years_experience=$3 where user_id=$1",
            u.id,
            rate,
            years,
        )
    h = student.h
    get = client.get

    spanish = await get("/tutors", params={"language": "es"}, headers=h)
    assert set(ids(spanish)) == {str(ana.id), str(cy.id)}
    assert all(t["languages"] == ["es"] for t in spanish.json())
    priced = await get(
        "/tutors", params={"min_rate_cents": 2000, "max_rate_cents": 4000}, headers=h
    )
    assert ids(priced) == [str(bo.id)]
    assert ids(await get("/tutors", params={"sort": "price_low"}, headers=h)) == [
        str(ana.id),
        str(bo.id),
        str(cy.id),
    ]
    assert ids(await get("/tutors", params={"sort": "price_high"}, headers=h))[0] == str(cy.id)
    assert ids(await get("/tutors", params={"sort": "experience"}, headers=h)) == [
        str(bo.id),
        str(ana.id),
        str(cy.id),
    ]
    assert ids(await get("/tutors", params={"q": "lopez"}, headers=h)) == [str(ana.id)]
    # % is matched literally, not as a wildcard.
    assert ids(await get("/tutors", params={"q": "100%"}, headers=h)) == [str(cy.id)]
    assert ids(await get("/tutors", params={"q": "%"}, headers=h)) == [str(cy.id)]
    combined = await get(
        "/tutors",
        params={"language": "es", "subject": "math", "max_rate_cents": 2000},
        headers=h,
    )
    assert ids(combined) == [str(ana.id)]

    # Pages walk the sorted list without repeats or gaps.
    seen: list[str] = []
    for offset in range(3):
        page = await get(
            "/tutors", params={"sort": "price_low", "limit": 1, "offset": offset}, headers=h
        )
        seen += ids(page)
    assert seen == [str(ana.id), str(bo.id), str(cy.id)]

    for bad in ({"language": "xx"}, {"sort": "random"}, {"min_rate_cents": -1}):
        assert (await get("/tutors", params=bad, headers=h)).status_code == 422, bad


async def _complete(flow: Flow) -> None:
    await flow.to("delivered")
    r = await flow.client.post(f"/tasks/{flow.task_id}/release", headers=flow.student.h)
    assert r.status_code == 200, r.text


def _again(tutor_id: object) -> dict[str, object]:
    return {
        "subject": "Math",
        "title": "More derivatives practice",
        "description": "Same as last time",
        "budget_cents": 2000,
        "honor_code_ack": True,
        "invited_tutor_id": str(tutor_id),
    }


async def test_book_again_goes_only_to_the_invited_tutor(
    flow: Flow, make_user: UserFactory
) -> None:  # type: ignore[no-untyped-def]
    await _complete(flow)
    c = flow.client
    rival = await make_user("tutor")
    r = await c.post("/tasks", headers=flow.student.h, json=_again(flow.tutor.id))
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["invited_tutor_id"] == str(flow.tutor.id)

    feed = await c.get("/tasks", params={"scope": "open"}, headers=flow.tutor.h)
    assert task["id"] in {t["id"] for t in feed.json()}
    rival_feed = await c.get("/tasks", params={"scope": "open"}, headers=rival.h)
    assert task["id"] not in {t["id"] for t in rival_feed.json()}
    assert (await c.get(f"/tasks/{task['id']}", headers=rival.h)).status_code == 404
    bid = await c.post(f"/tasks/{task['id']}/bids", headers=rival.h, json={"amount_cents": 2000})
    assert bid.status_code == 404

    # The invited tutor makes an offer and the usual flow continues.
    bid = await c.post(
        f"/tasks/{task['id']}/bids", headers=flow.tutor.h, json={"amount_cents": 2000}
    )
    assert bid.status_code == 201, bid.text
    hired = await c.post(
        f"/tasks/{task['id']}/hire", headers=flow.student.h, json={"bid_id": bid.json()["id"]}
    )
    assert hired.status_code == 200, hired.text


async def test_book_again_needs_a_finished_session_with_that_tutor(
    flow: Flow, make_user: UserFactory, db
) -> None:  # type: ignore[no-untyped-def]
    c = flow.client
    stranger = await make_user("tutor")
    # No completed session yet.
    await flow.to("delivered")
    r = await c.post("/tasks", headers=flow.student.h, json=_again(flow.tutor.id))
    assert r.status_code == 404
    await c.post(f"/tasks/{flow.task_id}/release", headers=flow.student.h)
    assert (
        await c.post("/tasks", headers=flow.student.h, json=_again(stranger.id))
    ).status_code == 404
    assert (
        await c.post("/tasks", headers=flow.student.h, json=_again(uuid.uuid4()))
    ).status_code == 404
    # Another student can't piggy-back on someone else's history.
    other = await make_user("student")
    assert (await c.post("/tasks", headers=other.h, json=_again(flow.tutor.id))).status_code == 404
    # A suspended tutor isn't taking requests.
    await db.execute("update profiles set is_active = false where id = $1", flow.tutor.id)
    r = await c.post("/tasks", headers=flow.student.h, json=_again(flow.tutor.id))
    assert r.status_code == 409, r.text


async def test_invited_task_hidden_from_other_tutors_by_rls(
    flow: Flow, make_user: UserFactory, db
) -> None:  # type: ignore[no-untyped-def]
    from tests.integration.test_rls import count

    await _complete(flow)
    rival = await make_user("tutor")
    r = await flow.client.post("/tasks", headers=flow.student.h, json=_again(flow.tutor.id))
    tid = uuid.UUID(r.json()["id"])
    q = "select count(*) from tasks where id=$1"
    assert await count(db, flow.tutor.id, q, tid) == 1
    assert await count(db, rival.id, q, tid) == 0


@pytest.mark.parametrize("role", ["student", "tutor"])
async def test_admin_stats_forbidden_to_non_admins(
    client, make_user: UserFactory, role: str
) -> None:  # type: ignore[no-untyped-def]
    user = await make_user(role)
    assert (await client.get("/admin/stats", headers=user.h)).status_code == 403
    assert (await client.get("/admin/stats")).status_code == 401


async def test_admin_stats_counts_the_windows(flow: Flow, make_user: UserFactory, db) -> None:  # type: ignore[no-untyped-def]
    admin = await make_user("admin")
    await _complete(flow)
    done_task = uuid.UUID(flow.task_id)
    await flow.post_task()  # a second, still-open request
    # Something from long ago only shows in neither window.
    old = await make_user("student")
    await db.execute(
        "update profiles set created_at = now() - interval '45 days' where id=$1", old.id
    )
    # A dispute that is still open.
    disputed = Flow(flow.client, await make_user("student"), flow.tutor)
    await disputed.to("paid")
    r = await flow.client.post(
        f"/tasks/{disputed.task_id}/disputes",
        headers=disputed.student.h,
        json={"reason": "no show"},
    )
    assert r.status_code == 201, r.text

    r = await flow.client.get("/admin/stats", headers=admin.h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["disputes_open_now"] == 1
    week, month = body["windows"]
    assert (week["days"], month["days"]) == (7, 30)
    assert week["signups"] == {"student": 2, "tutor": 1, "admin": 1}
    assert week["tasks_posted"] == 3
    assert week["sessions_completed"] == 1
    assert week["gross_paid_cents"] == 4000
    fee = await db.fetchval("select platform_fee_cents from payments where task_id=$1", done_task)
    assert week["platform_fees_cents"] == fee > 0
    assert week["refunded_cents"] == 0
    assert (week["disputes_opened"], week["disputes_resolved"]) == (1, 0)
    assert month["signups"]["student"] == 2  # the 45-day-old signup is outside both
