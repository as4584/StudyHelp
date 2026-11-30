"""Session recaps and guardian (parent) read-only access.

- `profiles.role` gains 'guardian': a parent account that can only read its linked children's
  sessions (schedule/status, spending, shared recaps). Never chat messages.
- `session_recaps`: one short recap per task (topics, next steps), drafted by the LLM provider
  when the session ends or work is delivered, edited by the tutor, then shared.
- `guardian_links`: a student invites a guardian by email; the guardian links by signing in
  with that email.

Internal tables: FastAPI reads and writes them; browser roles get no grants (RLS forced).

Revision ID: 0014_recaps_guardians
Revises: 0013_scheduling
Create Date: 2026-11-28
"""

from alembic import op

revision = "0014_recaps_guardians"
down_revision = "0013_scheduling"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table profiles drop constraint if exists profiles_role_check")
    op.execute(
        "alter table profiles add constraint profiles_role_check"
        " check (role in ('student','tutor','admin','guardian'))"
    )
    op.execute(
        """
create table session_recaps (
  task_id uuid primary key references tasks(id) on delete cascade,
  topics text not null default '',
  next_steps text not null default '',
  status text not null default 'draft' check (status in ('draft','shared')),
  generated_by text not null default '',
  generations integer not null default 0 check (generations >= 0),
  updated_by uuid references profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  shared_at timestamptz
)"""
    )
    op.execute(
        """
create table guardian_links (
  id uuid primary key default gen_random_uuid(),
  student_id uuid not null references profiles(id) on delete cascade,
  guardian_email text not null,
  guardian_id uuid references profiles(id) on delete cascade,
  status text not null default 'pending' check (status in ('pending','active','revoked')),
  created_at timestamptz not null default now(),
  accepted_at timestamptz,
  check (status <> 'active' or guardian_id is not null)
)"""
    )
    # One live invite/link per student and email (revoked ones are history).
    op.execute(
        "create unique index guardian_links_live on guardian_links"
        " (student_id, lower(guardian_email)) where status <> 'revoked'"
    )
    op.execute("create index guardian_links_email on guardian_links (lower(guardian_email))")
    op.execute("create index guardian_links_guardian on guardian_links (guardian_id)")
    # A guardian invite goes to an email address that may have no account yet.
    op.execute("alter table notification_outbox alter column user_id drop not null")
    for t in ("session_recaps", "guardian_links"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"alter table {t} force row level security")
        op.execute(f"revoke all on {t} from anon, authenticated")


def downgrade() -> None:
    op.execute("delete from notification_outbox where user_id is null")
    op.execute("alter table notification_outbox alter column user_id set not null")
    op.execute("drop table guardian_links")
    op.execute("drop table session_recaps")
    op.execute("delete from profiles where role = 'guardian'")
    op.execute("alter table profiles drop constraint if exists profiles_role_check")
    op.execute(
        "alter table profiles add constraint profiles_role_check"
        " check (role in ('student','tutor','admin'))"
    )
