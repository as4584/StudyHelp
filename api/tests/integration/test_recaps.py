"""Session recaps: drafted on delivery / call end, edited and shared only by the hired tutor,
read by the student only once shared, capped and logged like other AI use."""

import asyncpg

from app.providers.llm import ChatTurn, LLMError, LLMResult, get_llm_provider
from app.services.recaps import MAX_GENERATIONS_PER_TASK
from tests.conftest import Flow, UserFactory


def path(flow: Flow) -> str:
    return f"/tasks/{flow.task_id}/recap"


EDIT = {"topics": "- Chain rule\n- Product rule", "next_steps": "- Practise 5 problems"}


async def test_delivery_drafts_a_recap_only_the_tutor_sees(flow: Flow, db: asyncpg.Connection):
    await flow.to("delivered")
    r = await flow.client.get(path(flow), headers=flow.tutor.h)
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["status"] == "draft" and draft["can_edit"] is True
    assert "Help me understand derivatives" in draft["topics"]
    assert draft["next_steps"]
    # The student doesn't see a draft.
    r = await flow.client.get(path(flow), headers=flow.student.h)
    assert r.status_code == 200 and r.json() is None
    # Logged like other model calls, against the tutor, outside any assistant chat.
    row = await db.fetchrow("select user_id, chat_id, status from ai_usage")
    assert row["user_id"] == flow.tutor.id and row["chat_id"] is None and row["status"] == "ok"


async def test_tutor_edits_then_shares_and_it_locks(flow: Flow) -> None:
    await flow.to("delivered")
    r = await flow.client.put(path(flow), headers=flow.tutor.h, json=EDIT)
    assert r.status_code == 200 and r.json()["topics"] == EDIT["topics"]
    assert r.json()["status"] == "draft"
    assert (await flow.client.get(path(flow), headers=flow.student.h)).json() is None

    r = await flow.client.put(path(flow), headers=flow.tutor.h, json={**EDIT, "share": True})
    assert r.status_code == 200 and r.json()["status"] == "shared"
    assert r.json()["can_edit"] is False and r.json()["shared_at"]
    r = await flow.client.get(path(flow), headers=flow.student.h)
    assert r.json()["topics"] == EDIT["topics"] and r.json()["can_edit"] is False

    # Shared means final: no more edits or redrafts.
    r = await flow.client.put(path(flow), headers=flow.tutor.h, json=EDIT)
    assert r.status_code == 409
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 409


async def test_only_the_hired_tutor_can_write(flow: Flow, make_user: UserFactory) -> None:
    await flow.to("delivered")
    # The student: wrong role for writing.
    for method, url, body in (
        ("PUT", path(flow), EDIT),
        ("POST", f"{path(flow)}/generate", None),
    ):
        r = await flow.client.request(method, url, headers=flow.student.h, json=body)
        assert r.status_code == 403, (url, r.text)
    # Another tutor, an admin, an outsider student: no writes, no reads of the draft.
    other_tutor = await make_user("tutor")
    for who in (other_tutor, await make_user("student"), await make_user("guardian")):
        r = await flow.client.get(path(flow), headers=who.h)
        assert r.status_code in (403, 404), r.text
    r = await flow.client.put(path(flow), headers=other_tutor.h, json=EDIT)
    assert r.status_code == 404
    r = await flow.client.post(f"{path(flow)}/generate", headers=other_tutor.h)
    assert r.status_code == 404
    admin = await make_user("admin")
    assert (await flow.client.put(path(flow), headers=admin.h, json=EDIT)).status_code == 403
    assert (await flow.client.get(path(flow), headers=admin.h)).json() is None  # draft hidden


async def test_a_tutor_who_can_see_an_open_request_cannot_write_its_recap(flow: Flow) -> None:
    await flow.to("posted")  # open requests are visible to every approved tutor
    r = await flow.client.put(path(flow), headers=flow.tutor.h, json=EDIT)
    assert r.status_code == 403
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 403
    assert (await flow.client.get(path(flow), headers=flow.tutor.h)).status_code == 404


async def test_no_recap_before_the_session_is_paid(flow: Flow) -> None:
    await flow.to("hired")
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 409
    r = await flow.client.put(path(flow), headers=flow.tutor.h, json=EDIT)
    assert r.status_code == 409


async def test_redrafts_are_capped_per_task(flow: Flow) -> None:
    await flow.to("delivered")  # the automatic draft is the first
    for _ in range(MAX_GENERATIONS_PER_TASK - 1):
        r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
        assert r.status_code == 200, r.text
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 429


async def test_daily_cap_counts_logged_recaps(flow: Flow, db: asyncpg.Connection) -> None:
    from app.services.recaps import RECAPS_PER_DAY

    await flow.to("paid")
    await db.executemany(
        "insert into ai_usage(user_id, provider, model, status, latency_ms, premium)"
        " values ($1, 'fake', 'm', 'ok', 1, false)",
        [(flow.tutor.id,)] * RECAPS_PER_DAY,
    )
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 429


class Capture:
    name = "capture"

    def __init__(self, fail: bool = False) -> None:
        self.turns: list[ChatTurn] = []
        self.fail = fail

    async def generate(self, *, system: str, turns: list[ChatTurn], max_tokens: int) -> LLMResult:
        if self.fail:
            raise LLMError("down")
        self.turns = turns
        return LLMResult("Topics:\n- Limits\nNext steps:\n- Try two more", "cap-1", 10, 5)


async def test_draft_uses_the_session_chat(flow: Flow) -> None:
    await flow.to("paid")
    r = await flow.client.post(
        f"/conversations/{flow.conversation_id}/messages",
        headers=flow.student.h,
        json={"body": "I get stuck on the inner function"},
    )
    assert r.status_code == 201, r.text
    cap = Capture()
    flow.client._transport.app.dependency_overrides[get_llm_provider] = lambda: cap  # type: ignore[attr-defined]
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 200, r.text
    assert r.json()["topics"] == "- Limits" and r.json()["next_steps"] == "- Try two more"
    prompt = cap.turns[0].content
    assert "Student: I get stuck on the inner function" in prompt
    assert "Help me understand derivatives" in prompt


async def test_provider_failure_is_a_502_and_creates_nothing(flow: Flow) -> None:
    await flow.to("paid")
    flow.client._transport.app.dependency_overrides[get_llm_provider] = lambda: Capture(True)  # type: ignore[attr-defined]
    r = await flow.client.post(f"{path(flow)}/generate", headers=flow.tutor.h)
    assert r.status_code == 502
    assert (await flow.client.get(path(flow), headers=flow.tutor.h)).json() is None
    # Delivery still succeeds when drafting fails; the tutor can write the recap by hand.
    await flow.deliver()
    assert (await flow.client.get(path(flow), headers=flow.tutor.h)).json() is None
    r = await flow.client.put(path(flow), headers=flow.tutor.h, json=EDIT)
    assert r.status_code == 200


async def test_tutor_ending_the_call_drafts_a_recap(flow: Flow) -> None:
    await flow.to("paid")
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/join", headers=flow.tutor.h)
    assert r.status_code == 200, r.text
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/end", headers=flow.tutor.h)
    assert r.status_code == 200, r.text
    assert (await flow.client.get(path(flow), headers=flow.tutor.h)).json()["status"] == "draft"


async def test_student_ending_the_call_drafts_nothing(flow: Flow) -> None:
    await flow.to("paid")
    await flow.client.post(f"/tasks/{flow.task_id}/video/join", headers=flow.student.h)
    r = await flow.client.post(f"/tasks/{flow.task_id}/video/end", headers=flow.student.h)
    assert r.status_code == 200, r.text
    assert (await flow.client.get(path(flow), headers=flow.tutor.h)).json() is None
