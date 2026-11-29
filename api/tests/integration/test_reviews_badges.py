"""Reviews, ratings and verification badges: every permission rule."""

import uuid

import httpx

from tests.conftest import Flow, UserFactory


async def _completed(flow: Flow) -> Flow:
    await flow.to("delivered")
    r = await flow.client.post(f"/tasks/{flow.task_id}/release", headers=flow.student.h)
    assert r.status_code == 200, r.text
    return flow


async def _review(flow: Flow, user_h: dict[str, str], **body: object) -> httpx.Response:
    return await flow.client.post(
        f"/tasks/{flow.task_id}/review", headers=user_h, json={"rating": 4, **body}
    )


async def _card(flow: Flow) -> dict:  # type: ignore[type-arg]
    tutors = (await flow.client.get("/tutors", headers=flow.student.h)).json()
    return next(t for t in tutors if t["user_id"] == str(flow.tutor.id))


async def test_student_reviews_once_and_it_shows_on_the_tutor_card(flow: Flow) -> None:
    await _completed(flow)
    r = await _review(flow, flow.student.h, rating=5, comment="  Clear and patient.  ")
    assert r.status_code == 201, r.text
    assert r.json()["comment"] == "Clear and patient."  # trimmed
    assert r.json()["editable_until"] is not None
    assert (await _review(flow, flow.student.h)).status_code == 409  # one per task
    card = await _card(flow)
    assert card["rating_avg"] == 5.0 and card["rating_count"] == 1
    recent = (
        await flow.client.get(f"/tutors/{flow.tutor.id}/reviews", headers=flow.student.h)
    ).json()
    assert [x["comment"] for x in recent] == ["Clear and patient."]
    assert "student_id" not in recent[0]
    task = (await flow.client.get(f"/tasks/{flow.task_id}", headers=flow.student.h)).json()
    assert task["reviewed"] is True


async def test_comment_length_cap_and_blank_comment(flow: Flow) -> None:
    await _completed(flow)
    assert (await _review(flow, flow.student.h, comment="x" * 1001)).status_code == 422
    assert (await _review(flow, flow.student.h, rating=0)).status_code == 422
    r = await _review(flow, flow.student.h, comment="    ")
    assert r.status_code == 201 and r.json()["comment"] == ""


async def test_not_before_completion(flow: Flow) -> None:
    await flow.to("delivered")
    assert (await _review(flow, flow.student.h)).status_code == 409


async def test_only_the_tasks_student_may_review(flow: Flow, make_user: UserFactory) -> None:
    await _completed(flow)
    other = await make_user("student")
    assert (await _review(flow, other.h)).status_code == 404
    # The hired tutor cannot review (themselves), nor can an admin.
    assert (await _review(flow, flow.tutor.h)).status_code == 403
    admin = await make_user("admin")
    assert (await _review(flow, admin.h)).status_code == 403


async def test_disputed_then_released_task_cannot_be_reviewed(
    flow: Flow, make_user: UserFactory
) -> None:
    await flow.to("delivered")
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/disputes", headers=flow.student.h, json={"reason": "Late"}
    )
    assert r.status_code == 201
    admin = await make_user("admin")
    r = await flow.client.post(
        f"/admin/disputes/{r.json()['id']}/resolve",
        headers=admin.h,
        json={"outcome": "release", "note": "Delivered in full"},
    )
    assert r.status_code == 200, r.text
    task = (await flow.client.get(f"/tasks/{flow.task_id}", headers=flow.student.h)).json()
    assert task["status"] == "completed" and task["had_dispute"] is True
    assert (await _review(flow, flow.student.h)).status_code == 409


async def test_refunded_task_cannot_be_reviewed(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("paid")
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/disputes", headers=flow.student.h, json={"reason": "No show"}
    )
    admin = await make_user("admin")
    r = await flow.client.post(
        f"/admin/disputes/{r.json()['id']}/resolve",
        headers=admin.h,
        json={"outcome": "refund", "note": "Tutor did not attend"},
    )
    assert r.status_code == 200, r.text
    assert (await _review(flow, flow.student.h)).status_code == 409


async def test_edit_within_window_then_final(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await _completed(flow)
    url = f"/tasks/{flow.task_id}/review"
    assert (await flow.client.put(url, headers=flow.student.h, json={"rating": 3})).status_code == (
        404
    )  # nothing to edit yet
    await _review(flow, flow.student.h, rating=2)
    r = await flow.client.put(url, headers=flow.student.h, json={"rating": 4, "comment": "Better"})
    assert r.status_code == 200 and r.json()["rating"] == 4 and r.json()["updated_at"]
    assert (await _card(flow))["rating_avg"] == 4.0
    # The tutor cannot edit it.
    assert (await flow.client.put(url, headers=flow.tutor.h, json={"rating": 5})).status_code == 403
    await db.execute(
        "update reviews set created_at = now() - interval '25 hours' where task_id = $1",
        uuid.UUID(flow.task_id),
    )
    r = await flow.client.put(url, headers=flow.student.h, json={"rating": 5})
    assert r.status_code == 409
    got = (await flow.client.get(url, headers=flow.student.h)).json()
    assert got["rating"] == 4 and got["editable_until"] is None
    # The hired tutor may read the review of their task.
    assert (await flow.client.get(url, headers=flow.tutor.h)).status_code == 200


async def test_admin_hides_abusive_review(flow: Flow, make_user: UserFactory) -> None:
    await _completed(flow)
    rid = (await _review(flow, flow.student.h, rating=1, comment="abusive")).json()["id"]
    admin = await make_user("admin")
    # Non-admins cannot moderate.
    for u in (flow.student, flow.tutor):
        r = await flow.client.post(f"/admin/reviews/{rid}/hide", headers=u.h)
        assert r.status_code == 403
    r = await flow.client.post(f"/admin/reviews/{rid}/hide", headers=admin.h)
    assert r.status_code == 200 and r.json()["hidden_at"]
    card = await _card(flow)
    assert card["rating_count"] == 0 and card["rating_avg"] == 0
    recent = (
        await flow.client.get(f"/tutors/{flow.tutor.id}/reviews", headers=flow.student.h)
    ).json()
    assert recent == []
    # A hidden review can't be edited back into view.
    r = await flow.client.put(
        f"/tasks/{flow.task_id}/review", headers=flow.student.h, json={"rating": 5}
    )
    assert r.status_code == 409
    r = await flow.client.post(f"/admin/reviews/{rid}/unhide", headers=admin.h)
    assert r.status_code == 200 and (await _card(flow))["rating_count"] == 1
    assert len((await flow.client.get("/admin/reviews", headers=admin.h)).json()) == 1
    assert (await flow.client.get("/admin/reviews", headers=flow.student.h)).status_code == 403
    missing = await flow.client.post(f"/admin/reviews/{uuid.uuid4()}/hide", headers=admin.h)
    assert missing.status_code == 404


async def test_badges_are_admin_only_and_show_on_cards_and_offers(
    flow: Flow, make_user: UserFactory
) -> None:
    url = f"/admin/tutors/{flow.tutor.id}/badges"
    body = {"badges": ["background_checked", "id_checked"]}
    for u in (flow.student, flow.tutor):
        assert (await flow.client.put(url, headers=u.h, json=body)).status_code == 403
    admin = await make_user("admin")
    r = await flow.client.put(url, headers=admin.h, json=body)
    assert r.status_code == 200 and r.json() == ["id_checked", "background_checked"]
    bad = await flow.client.put(url, headers=admin.h, json={"badges": ["super_tutor"]})
    assert bad.status_code == 422
    nobody = f"/admin/tutors/{uuid.uuid4()}/badges"
    assert (await flow.client.put(nobody, headers=admin.h, json=body)).status_code == 404
    assert (await _card(flow))["badges"] == ["id_checked", "background_checked"]
    await flow.to("bid")
    [offer] = (await flow.client.get(f"/tasks/{flow.task_id}/bids", headers=flow.student.h)).json()
    assert offer["tutor_badges"] == ["id_checked", "background_checked"]
    # Removing one keeps the rest.
    r = await flow.client.put(url, headers=admin.h, json={"badges": ["id_checked"]})
    assert r.json() == ["id_checked"] and (await _card(flow))["badges"] == ["id_checked"]


async def test_reviews_of_unapproved_tutor_are_not_listed(
    flow: Flow, make_user: UserFactory
) -> None:
    pending = await make_user("tutor", tutor_status="pending")
    r = await flow.client.get(f"/tutors/{pending.id}/reviews", headers=flow.student.h)
    assert r.status_code == 404
    assert (await flow.client.get(f"/tutors/{flow.tutor.id}/reviews")).status_code == 401
