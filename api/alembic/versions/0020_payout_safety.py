"""Chargeback protection: a payout hold and dispute freezes.

- `payments.payout_after` / `tips.payout_after`: the transfer to the tutor is made by the cron
  no earlier than this (release + 7 days; a tip: its payment + 7 days, i.e. at least 7 days
  after the session was completed), so a chargeback in that window costs the tutor nothing.
- `payments.disputed_at` / `tips.disputed_at`: set by `charge.dispute.created`; while set,
  nothing more for that task is paid out.
- Released payments still waiting for the tutor's payout account (status 'held' on a completed
  task, the old "queued" state) become 'released' with an immediate payout_after, so the
  cron pays them like any other.

Additive only. Amounts are unchanged.

Revision ID: 0020_payout_safety
Revises: 0019_security_hardening
Create Date: 2026-11-30
"""

from alembic import op

revision = "0020_payout_safety"
down_revision = "0019_security_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "alter table payments add column payout_after timestamptz,"
        " add column disputed_at timestamptz"
    )
    op.execute(
        "alter table tips add column payout_after timestamptz, add column disputed_at timestamptz"
    )
    op.execute(
        """
update payments p set status = 'released', payout_after = now()
 where p.status = 'held'
   and exists (select 1 from tasks t where t.id = p.task_id and t.status = 'completed')
   and not exists (select 1 from transfers tr where tr.payment_id = p.id)"""
    )
    op.execute(
        "update tips set payout_after = now() where status = 'paid'"
        " and not exists (select 1 from transfers tr where tr.tip_id = tips.id)"
    )
    op.execute(
        "create index payments_payout_due on payments (payout_after)"
        " where status = 'released' and disputed_at is null"
    )
    op.execute(
        "create index tips_payout_due on tips (payout_after)"
        " where status = 'paid' and disputed_at is null"
    )


def downgrade() -> None:
    op.execute("drop index tips_payout_due")
    op.execute("drop index payments_payout_due")
    op.execute("alter table tips drop column payout_after, drop column disputed_at")
    op.execute("alter table payments drop column payout_after, drop column disputed_at")
