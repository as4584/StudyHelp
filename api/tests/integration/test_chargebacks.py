"""Chargeback protection: payouts wait out a 7-day hold; a card dispute reverses any transfer,
freezes the task's payouts and alerts the admins; a won dispute lifts the freeze."""

from typing import Any

import pytest

from app.core.errors import ProviderError
from app.services import payments
from tests.conftest import Flow, UserFactory
from tests.integration.test_payments import pay_out_now


async def send(evt_id: str, etype: str, obj: dict[str, Any]) -> str:
    from app.core.db import get_sessionmaker
    from app.providers.payments import get_gateway

    evt = {"id": evt_id, "type": etype, "data": {"object": obj}}
    async with get_sessionmaker()() as s:
        return await payments.process_event(s, get_gateway(), evt)


def dispute(charge: str, status: str = "needs_response", did: str = "dp_1") -> dict[str, Any]:
    return {"id": did, "charge": charge, "amount": 2000, "reason": "fraudulent", "status": status}


async def _released(flow: Flow, db) -> str:  # type: ignore[no-untyped-def]
    await flow.to("delivered", amount=2000)
    r = await flow.client.post(f"/tasks/{flow.task_id}/release", headers=flow.student.h)
    assert r.status_code == 200, r.text
    return str(await db.fetchval("select charge_id from payments"))


async def _kinds(db) -> list[str]:  # type: ignore[no-untyped-def]
    return [r["kind"] for r in await db.fetch("select kind from payment_events order by id")]


async def test_release_waits_seven_days_before_the_transfer(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await _released(flow, db)
    held = await db.fetchval("select payout_after - now() from payments")
    assert 6.99 < held.total_seconds() / 86400 <= 7
    from app.core.db import get_sessionmaker
    from app.providers.payments import get_gateway

    async with get_sessionmaker()() as s:  # the cron before the hold is over: nothing
        assert await payments.pay_out_due(s, get_gateway()) == {"payouts": 0}
    assert await db.fetchval("select count(*) from transfers") == 0
    assert await pay_out_now(db) == 1
    amount = await db.fetchval("select amount_cents from payments")
    assert amount == 2000  # amounts are unchanged by the hold


async def test_dispute_during_the_hold_freezes_the_payout_until_won(
    flow: Flow, db, make_user: UserFactory
) -> None:  # type: ignore[no-untyped-def]
    admin = await make_user("admin")
    charge = await _released(flow, db)
    assert await send("evt_d1", "charge.dispute.created", dispute(charge)) == "processed"
    assert await db.fetchval("select disputed_at from payments") is not None
    assert await pay_out_now(db) == 0  # frozen
    assert await db.fetchval("select count(*) from transfers") == 0
    assert "payment.disputed" in await _kinds(db)
    alert = await db.fetchrow("select * from notification_outbox where kind = 'chargeback'")
    assert alert is not None and alert["user_id"] == admin.id
    # Replayed event: nothing twice.
    assert await send("evt_d1", "charge.dispute.created", dispute(charge)) == "duplicate"

    assert await send("evt_d2", "charge.dispute.closed", dispute(charge, "won")) == "processed"
    assert await db.fetchval("select disputed_at from payments") is None
    assert await pay_out_now(db) == 1
    assert "payment.dispute_won" in await _kinds(db)


async def test_dispute_after_payout_reverses_the_transfer_and_stays_frozen_if_lost(
    flow: Flow, db
) -> None:  # type: ignore[no-untyped-def]
    charge = await _released(flow, db)
    assert await pay_out_now(db) == 1
    assert await send("evt_d3", "charge.dispute.created", dispute(charge)) == "processed"
    assert await db.fetchval("select status from transfers") == "reversed"
    assert {"payment.disputed", "transfer.reversed"} <= set(await _kinds(db))
    assert await send("evt_d4", "charge.dispute.closed", dispute(charge, "lost")) == "processed"
    assert await db.fetchval("select disputed_at from payments") is not None
    assert "payment.dispute_lost" in await _kinds(db)
    assert await pay_out_now(db) == 0


async def test_a_disputed_tip_freezes_the_whole_task(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    await _released(flow, db)
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/tips", headers=flow.student.h, json={"amount_cents": 500}
    )
    sid = r.json()["url"].split("?")[0].rsplit("/", 1)[1]
    await flow.client.post(f"/simulated/checkout/{sid}/complete", headers=flow.student.h)
    tip_charge = await db.fetchval("select charge_id from tips")
    assert await send("evt_d5", "charge.dispute.created", dispute(tip_charge)) == "processed"
    assert await db.fetchval("select disputed_at from tips") is not None
    assert await pay_out_now(db) == 0  # neither the tip nor the session payment
    assert "tip.disputed" in await _kinds(db)


async def test_a_failed_reversal_is_recorded_not_retried_forever(
    flow: Flow, db, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    from app.providers.payments.fake_gateway import FakeGateway

    charge = await _released(flow, db)
    assert await pay_out_now(db) == 1

    async def broke(self: object, **_: object) -> str:
        raise ProviderError("stripe: insufficient funds")

    monkeypatch.setattr(FakeGateway, "reverse_transfer", broke)
    assert await send("evt_d6", "charge.dispute.created", dispute(charge)) == "processed"
    assert await db.fetchval("select status from transfers") == "created"
    assert "transfer.reversal_failed" in await _kinds(db)
    assert await db.fetchval("select disputed_at from payments") is not None


async def test_unknown_charge_dispute_is_ignored(db) -> None:  # type: ignore[no-untyped-def]
    assert await send("evt_d7", "charge.dispute.created", dispute("ch_nope")) == "processed"
    assert await _kinds(db) == []


async def test_cron_endpoint_runs_the_payouts(
    flow: Flow, db, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    from app.core.config import get_settings

    await _released(flow, db)
    await db.execute("update payments set payout_after = now() - interval '1 second'")
    monkeypatch.setenv("CRON_SECRET", "cron-test-secret-value")
    get_settings.cache_clear()
    try:
        r = await flow.client.post(
            "/internal/cron/notifications",
            headers={"Authorization": "Bearer cron-test-secret-value"},
        )
        assert r.status_code == 200 and r.json()["payouts"] == 1
    finally:
        monkeypatch.delenv("CRON_SECRET")
        get_settings.cache_clear()
    assert await db.fetchval("select count(*) from transfers") == 1


async def _tip(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    r = await flow.client.post(
        f"/tasks/{flow.task_id}/tips", headers=flow.student.h, json={"amount_cents": 500}
    )
    sid = r.json()["url"].split("?")[0].rsplit("/", 1)[1]
    await flow.client.post(f"/simulated/checkout/{sid}/complete", headers=flow.student.h)


async def test_a_tip_waits_out_its_own_hold(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    from app.core.db import get_sessionmaker
    from app.providers.payments import get_gateway

    await _released(flow, db)
    await _tip(flow, db)
    await db.execute("update payments set payout_after = now() - interval '1 second'")
    async with get_sessionmaker()() as s:
        assert await payments.pay_out_due(s, get_gateway()) == {"payouts": 1}  # payment only
    assert await db.fetchval("select status from tips") == "paid"


async def test_a_disputed_session_payment_freezes_its_tips(flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    charge = await _released(flow, db)
    await _tip(flow, db)
    assert await send("evt_d8", "charge.dispute.created", dispute(charge)) == "processed"
    assert await pay_out_now(db) == 0
    assert await db.fetchval("select status from tips") == "paid"
