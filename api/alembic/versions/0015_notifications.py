"""Email notifications: an idempotent, retryable outbox and per-user email preferences.

Both tables are internal: FastAPI reads and writes them; browser roles get no grants (RLS
forced). `dedupe_key` makes each event's email unique, so retries never send it twice.

Revision ID: 0015_notifications
Revises: 0011_conversation_reads
Create Date: 2026-11-28
"""

from alembic import op

revision = "0015_notifications"
down_revision = "0011_conversation_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
create table notification_outbox (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references profiles(id) on delete cascade,
  kind text not null,
  dedupe_key text not null unique,
  conversation_id uuid references conversations(id) on delete cascade,
  to_email text not null,
  subject text not null,
  text_body text not null,
  html_body text not null,
  status text not null default 'pending'
    check (status in ('pending', 'sent', 'failed', 'skipped')),
  attempts integer not null default 0,
  last_error text,
  send_after timestamptz not null default now(),
  created_at timestamptz not null default now(),
  sent_at timestamptz
)"""
    )
    op.execute(
        "create index notification_outbox_due on notification_outbox (send_after)"
        " where status = 'pending'"
    )
    op.execute(
        "create index notification_outbox_conv on notification_outbox"
        " (user_id, conversation_id, created_at) where conversation_id is not null"
    )
    op.execute(
        """
create table notification_preferences (
  user_id uuid primary key references profiles(id) on delete cascade,
  disabled text[] not null default '{}',
  updated_at timestamptz not null default now()
)"""
    )
    for t in ("notification_outbox", "notification_preferences"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"alter table {t} force row level security")
        op.execute(f"revoke all on {t} from anon, authenticated")


def downgrade() -> None:
    op.execute("drop table notification_preferences")
    op.execute("drop table notification_outbox")
